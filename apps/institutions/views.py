import os
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse, Http404, HttpResponseForbidden, FileResponse
from django.views.decorators.http import require_GET
from .models import Institution, College, Department, AcademicProgram
from apps.accounts.models import User, record_audit_log, send_notification


SOVEREIGN_NON_ASSIGNABLE_ROLES = {
    User.Roles.ADMIN,
    User.Roles.PRIME_MINISTER,
    User.Roles.MINISTER,
    User.Roles.MOHE_EDUCATIONAL_SECTOR,
    User.Roles.SUPREME_COUNCIL_HE,
    User.Roles.MOHE_ADMISSIONS_DIRECTOR,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_QUALITY,
    User.Roles.DG_FINANCE_ADMIN,
    User.Roles.LEGAL_DIRECTOR,
    User.Roles.IT_DIRECTOR,
    User.Roles.MEDIA_DIRECTOR,
    User.Roles.EXTERNAL_REVIEWER,
    User.Roles.SURVEILLANCE_AUDITOR,
    User.Roles.UNIVERSITY_PRESIDENT,
}


def _get_assignable_users_for_institution(institution, target_role=None, exclude_user_id=None):
    """
    Returns active system users eligible for University President (or College Dean for QO) to appoint
    as College Dean or College Quality Officer:
      1. Users with NO assigned role yet (UNASSIGNED) — belonging to this institution OR unassigned institution
         (whether APPROVED or PENDING_APPROVAL, NEVER from another institution!).
      2. Users registered/assigned as COLLEGE_DEAN or COLLEGE_QUALITY_OFFICER — belonging to this institution
         OR unassigned institution (whether APPROVED or PENDING_APPROVAL).
    Strictly EXCLUDES:
      - Superusers & all sovereign/Ministry/CAQA/Reviewer/President roles
      - Users belonging to any OTHER institution (strict multi-tenant boundary!)
      - INSTITUTION_OFFICER when selecting college-level roles unless explicitly allowed
    """
    eligible_roles = [User.Roles.UNASSIGNED, User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]
    if target_role == User.Roles.COLLEGE_QUALITY_OFFICER:
        # College Dean appointing QO cannot demote an existing College Dean!
        eligible_roles = [User.Roles.UNASSIGNED, User.Roles.COLLEGE_QUALITY_OFFICER]

    qs = User.objects.filter(
        is_active=True,
        is_superuser=False,
        is_locked=False,
        approval_status__in=[User.ApprovalStatus.APPROVED, User.ApprovalStatus.PENDING_APPROVAL],
    ).filter(
        Q(institution=institution) | Q(institution__isnull=True)
    ).filter(
        Q(role__in=eligible_roles) | Q(role_requested__in=eligible_roles, approval_status=User.ApprovalStatus.PENDING_APPROVAL)
    ).exclude(
        role__in=SOVEREIGN_NON_ASSIGNABLE_ROLES
    ).exclude(
        role=User.Roles.INSTITUTION_OFFICER
    )
    if exclude_user_id:
        qs = qs.exclude(pk=exclude_user_id)
    return qs.select_related('college').order_by('first_name', 'username').distinct()


ALLOWED_LICENSE_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx'}
FORBIDDEN_LICENSE_EXTENSIONS = {'exe', 'bat', 'sh', 'cmd', 'js', 'php', 'py', 'vbs', 'msi', 'scr', 'html', 'htm', 'svg'}


def _validate_ministry_license(
    request,
    institution=None,
    num_field='ministry_license_number',
    date_field='ministry_license_date',
    file_field='ministry_license_file',
    require_final=True,
):
    """
    Strict Mandatory Ministry of Higher Education Opening License Gate (Stage 5 Upgraded):
    Satisfied by ANY of:
      1) selected_license_id referencing a verified/archived HigherEducationLicense from the
         institution's Licenses Vault (strictly blocking INITIAL or REVOKED/SUSPENDED/EXPIRED
         licenses whenever require_final=True per Yemeni Law No. 13/2005), OR
      2) VERIFIED electronic_license_ref matching an ACTIVE FINAL HigherEducationLicense
         OR an approved OpeningRequest (stage == STAGE_6_LICENSED, license_status == ACTIVE)
         for this institution (explicitly blocking INITIAL license references when require_final=True), OR
      3) BOTH official Ministry opening license number AND uploaded safe license document file (PDF/image/Word).
    Returns: (is_ok, lic_num, lic_date, lic_file, elec_ref, linked_license, error_message)
    """
    from .models import OpeningRequest, HigherEducationLicense

    selected_lic_id = request.POST.get('selected_license_id', '').strip()
    elec_ref = request.POST.get('electronic_license_ref', '').strip()
    lic_num = request.POST.get(num_field, '').strip()
    lic_date = request.POST.get(date_field, '').strip() or None
    lic_file = request.FILES.get(file_field)

    if lic_file:
        ext = lic_file.name.rsplit('.', 1)[-1].lower() if '.' in lic_file.name else ''
        if ext in FORBIDDEN_LICENSE_EXTENSIONS or ext not in ALLOWED_LICENSE_EXTENSIONS:
            return (
                False,
                lic_num,
                lic_date,
                None,
                elec_ref,
                None,
                f"ملف الترخيص الوزاري بصيغة غير مسموحة أمنياً (.{ext}). الصيغ المسموحة: PDF أو صور (PNG/JPG) أو Word.",
            )

    # Path 1: Selected directly from Higher Education Licenses Vault
    if selected_lic_id:
        if not selected_lic_id.isdigit():
            return False, lic_num, lic_date, lic_file, elec_ref, None, "معرّف شهادة الترخيص المختارة من الخزنة غير صالح."
        lic_qs = HigherEducationLicense.objects.filter(pk=int(selected_lic_id))
        if institution is not None:
            lic_qs = lic_qs.filter(institution=institution)
        matched_lic = lic_qs.first()
        if not matched_lic:
            return (
                False,
                lic_num,
                lic_date,
                lic_file,
                elec_ref,
                None,
                "شهادة الترخيص المختارة غير موجودة أو لا تتبع هذه المؤسسة التعليمية.",
            )
        if require_final and matched_lic.license_type == HigherEducationLicense.LicenseType.INITIAL:
            return (
                False,
                lic_num,
                lic_date,
                lic_file,
                elec_ref,
                None,
                f"حظر نظامي (قانون 13/2005): الترخيص ({matched_lic.license_number}) هو «ترخيص أولي (مبدئي) للتجهيز فقط»، "
                "ولا يجوز استخدامه لإنشاء كيان أكاديمي فعلي أو بدء القبول؛ يُشترط ربط «ترخيص نهائي ساري».",
            )
        if matched_lic.status != HigherEducationLicense.LicenseStatus.ACTIVE:
            return (
                False,
                lic_num,
                lic_date,
                lic_file,
                elec_ref,
                None,
                f"لا يمكن ربط الترخيص ({matched_lic.license_number}) لأن حالته الحالية هي ({matched_lic.get_status_display()}) وليس سارياً.",
            )
        resolved_date = lic_date or matched_lic.issue_date
        resolved_file = lic_file or (matched_lic.license_document_file if matched_lic.license_document_file else None)
        return True, matched_lic.license_number, resolved_date, resolved_file, matched_lic.license_number, matched_lic, None

    # Path 2: Electronic license reference number
    if elec_ref:
        # First check HigherEducationLicense Vault (catches INITIAL licenses explicitly!)
        vault_qs = HigherEducationLicense.objects.filter(license_number=elec_ref)
        if institution is not None:
            vault_qs = vault_qs.filter(institution=institution)
        vault_lic = vault_qs.first()
        if vault_lic:
            if require_final and vault_lic.license_type == HigherEducationLicense.LicenseType.INITIAL:
                return (
                    False,
                    lic_num,
                    lic_date,
                    lic_file,
                    elec_ref,
                    None,
                    f"حظر نظامي (قانون 13/2005): رقم الترخيص ({elec_ref}) يعود لـ «ترخيص أولي (مبدئي)» محظور القبول، "
                    "ويُشترط إدخال أو اختيار «ترخيص نهائي ساري».",
                )
            if vault_lic.status != HigherEducationLicense.LicenseStatus.ACTIVE:
                return (
                    False,
                    lic_num,
                    lic_date,
                    lic_file,
                    elec_ref,
                    None,
                    f"الترخيص ({elec_ref}) غير سارٍ حالياً ({vault_lic.get_status_display()}).",
                )
            resolved_date = lic_date or vault_lic.issue_date
            resolved_file = lic_file or (vault_lic.license_document_file if vault_lic.license_document_file else None)
            return True, (lic_num or vault_lic.license_number), resolved_date, resolved_file, vault_lic.license_number, vault_lic, None

        # Fallback: direct OpeningRequest check (backward compatibility)
        if require_final:
            init_req_qs = OpeningRequest.objects.filter(initial_license_number=elec_ref)
            if institution is not None:
                init_req_qs = init_req_qs.filter(institution=institution)
            if init_req_qs.exists():
                return (
                    False,
                    lic_num,
                    lic_date,
                    lic_file,
                    elec_ref,
                    None,
                    f"حظر نظامي: الرقم ({elec_ref}) هو ترخيص أولي (مبدئي) للتجهيز فقط ولا يكفي لإنشاء كيان أكاديمي فعلي.",
                )

        qs = OpeningRequest.objects.filter(
            stage=OpeningRequest.Stage.STAGE_6_LICENSED,
            ministerial_license_number=elec_ref,
        )
        if institution is not None:
            qs = qs.filter(institution=institution)
        matched_req = qs.first()
        if not matched_req:
            return (
                False,
                lic_num,
                lic_date,
                lic_file,
                elec_ref,
                None,
                f"رقم الترخيص الإلكتروني ({elec_ref}) غير معتمد أو غير صادر رسمياً لهذه المؤسسة من معالي وزير التعليم العالي في دورة طلبات الافتتاح.",
            )
        if matched_req.license_status != OpeningRequest.LicenseStatus.ACTIVE:
            return (
                False,
                lic_num,
                lic_date,
                lic_file,
                elec_ref,
                None,
                f"الترخيص ({elec_ref}) موقوف أو مسحوب حالياً ({matched_req.get_license_status_display()}).",
            )
        resolved_date = lic_date or matched_req.ministerial_license_date or (matched_req.licensed_at.date() if matched_req.licensed_at else None)
        linked_lic = matched_req.issued_licenses.filter(license_type=HigherEducationLicense.LicenseType.FINAL).first()
        return True, (lic_num or matched_req.ministerial_license_number), resolved_date, lic_file, matched_req.ministerial_license_number, linked_lic, None

    # Path 3: Manual license number + uploaded official document file
    if not lic_num or not lic_file:
        return (
            False,
            lic_num,
            lic_date,
            lic_file,
            elec_ref,
            None,
            "شرط إلزامي: لا يمكن الإنشاء قبل اختيار «شهادة ترخيص نهائي سارية» من خزنة تراخيص الجامعة، "
            "أو إدخال رقم الترخيص الرسمي بالافتتاح من معالي وزير التعليم العالي وإرفاق وثيقة الترخيص الوزاري (PDF/صورة).",
        )
    return True, lic_num, lic_date, lic_file, elec_ref, None, None


def _detach_previous_college_slot_occupant(college, target_role, incoming_user_id):
    """
    Cleanly detaches the previous occupant of a College Dean or Quality Officer slot so they do not
    retain stale college privileges after being replaced, and detaches incoming_user from any old college.
    """
    if target_role == User.Roles.COLLEGE_DEAN:
        old_id = college.dean_user_id
        if old_id and old_id != incoming_user_id:
            old_u = User.objects.filter(pk=old_id).first()
            if old_u and old_u.role == User.Roles.COLLEGE_DEAN and old_u.college_id == college.id:
                other_col = College.objects.filter(dean_user=old_u).exclude(pk=college.pk).first()
                if other_col:
                    old_u.college = other_col
                else:
                    old_u.college = None
                    old_u.role = User.Roles.UNASSIGNED
                old_u.save(update_fields=['college', 'role'])
        # Detach incoming user from any previous college they chaired
        if incoming_user_id:
            College.objects.filter(dean_user_id=incoming_user_id).exclude(pk=college.pk).update(dean_user=None)
    elif target_role == User.Roles.COLLEGE_QUALITY_OFFICER:
        old_id = college.quality_officer_user_id
        if old_id and old_id != incoming_user_id:
            old_u = User.objects.filter(pk=old_id).first()
            if old_u and old_u.role == User.Roles.COLLEGE_QUALITY_OFFICER and old_u.college_id == college.id:
                other_col = College.objects.filter(quality_officer_user=old_u).exclude(pk=college.pk).first()
                if other_col:
                    old_u.college = other_col
                else:
                    old_u.college = None
                    old_u.role = User.Roles.UNASSIGNED
                old_u.save(update_fields=['college', 'role'])
        if incoming_user_id:
            College.objects.filter(quality_officer_user_id=incoming_user_id).exclude(pk=college.pk).update(quality_officer_user=None)


def _resolve_or_create_college_leader(request, institution, college, prefix, target_role, role_label):
    """
    Dual-mode College Leader assignment (A1 — Hardened):
      - mode == 'EXISTING': links selected eligible system user (UNASSIGNED or registered Dean/QO
        with no conflicting institution, APPROVED or PENDING_APPROVAL) to institution & college,
        cleanly detaching any previous occupant, activating/approving if pending, and logging audit.
      - mode == 'CREATE_NEW': creates a new User account (validating unique username/email & min 8-char password),
        immediately APPROVED & active, links to institution & college, logs audit, and notifies System Admins.
    """
    from django.utils import timezone

    mode = request.POST.get(f'{prefix}_mode', 'EXISTING').strip()
    if mode == 'CREATE_NEW':
        username = request.POST.get(f'{prefix}_new_username', '').strip()
        full_name = request.POST.get(f'{prefix}_new_full_name', '').strip()
        email = request.POST.get(f'{prefix}_new_email', '').strip()
        password = request.POST.get(f'{prefix}_new_password', '').strip() or 'password123'
        phone = request.POST.get(f'{prefix}_new_phone', '').strip()

        if not username or not full_name:
            return None, f"لإنشاء حساب جديد لـ ({role_label}) يجب إدخال اسم المستخدم والاسم الكامل."
        if len(password) < 8:
            return None, f"كلمة المرور لحساب ({role_label}) يجب أن لا تقل عن 8 خانات."
        if User.objects.filter(username=username).exists():
            return None, f"اسم المستخدم ({username}) مسجل مسبقاً في النظام."
        resolved_email = email or f"{username}@caqa.local"
        if User.objects.filter(email__iexact=resolved_email).exists():
            return None, f"البريد الإلكتروني ({resolved_email}) مسجل مسبقاً لمستخدم آخر."

        parts = full_name.split(' ', 1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ''

        new_user = User.objects.create_user(
            username=username,
            email=resolved_email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            role=target_role,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
            institution=institution,
            college=college,
            approved_by=request.user,
            approved_at=timezone.now(),
        )
        _detach_previous_college_slot_occupant(college, target_role, new_user.pk)

        record_audit_log(
            user=request.user,
            action='COLLEGE_LEADER_ACCOUNT_CREATED_BY_UNI_LEADER',
            target_model='User',
            target_id=new_user.pk,
            details=(
                f"إنشاء وتفعيل فوري لحساب ({new_user.username}) بدور ({role_label}) "
                f"وربطه بكلية ({college.name}) — جامعة ({institution.name}) بواسطة ({request.user.get_role_display()})."
            ),
            request=request,
        )
        admins = User.objects.filter(Q(is_superuser=True) | Q(role=User.Roles.ADMIN), is_active=True).distinct()
        for adm in admins:
            send_notification(
                user=adm,
                title=f"إشعار تدقيق: إنشاء وتفعيل حساب ({role_label}) بواسطة قيادة الجامعة",
                message=(
                    f"أنشأ وفعّل ({request.user.get_full_name() or request.user.username} — {request.user.get_role_display()}) "
                    f"حساباً جديداً باسم ({new_user.get_full_name()} / {new_user.username}) بدور ({role_label}) "
                    f"لكلية ({college.name}) بجامعة ({institution.name})."
                ),
                url="/accounts/admin/users/",
            )
        return new_user, None

    # Default: EXISTING user selection
    user_id_field = 'dean_user_id' if prefix == 'dean' else 'quality_officer_user_id'
    uid = request.POST.get(user_id_field, '').strip()
    if not uid:
        return None, None
    cand = _get_assignable_users_for_institution(
        institution,
        target_role=target_role if request.user.role == User.Roles.COLLEGE_DEAN else None,
        exclude_user_id=request.user.pk,
    ).filter(pk=uid).first()
    if not cand:
        return None, f"المستخدم المختار لـ ({role_label}) غير مؤهل أو يتبع مؤسسة أخرى أو يحمل دوراً غير قابل للتعيين."

    _detach_previous_college_slot_occupant(college, target_role, cand.pk)

    cand.role = target_role
    cand.institution = institution
    cand.college = college
    if cand.approval_status != User.ApprovalStatus.APPROVED:
        cand.approval_status = User.ApprovalStatus.APPROVED
        cand.approved_by = request.user
        cand.approved_at = timezone.now()
    cand.save(update_fields=['role', 'institution', 'college', 'approval_status', 'approved_by', 'approved_at'])

    send_notification(
        user=cand,
        title=f"تعيينك رسمياً بصفة ({role_label}) — {college.name}",
        message=(
            f"تم تعيينك وتفعيل صلاحياتك بصفة ({role_label}) لكلية ({college.name}) "
            f"في جامعة ({institution.name}) بواسطة ({request.user.get_full_name() or request.user.username})."
        ),
        url="/portal/college/",
    )
    return cand, None

def is_licensing_authorized(user):
    """
    Checks if user is legally authorized by CAQA regulations to license institutions
    and manage national academic registry structures.
    """
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    return user.role in [
        User.Roles.ADMIN,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.DG_ACCREDITATION,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
    ]

def institutions_list_view(request):
    """
    Interactive National Universities & Higher Education Institutions Directory (/institutions/).
    Provides live KPIs, search, multi-filters (governorate, institution_type, structure_type,
    accreditation status), university logos, live published accreditation validity, and structural stats.
    STRICT SECURITY: Only displays AccreditationCertificates with is_published_in_registry=True.
    """
    from django.utils import timezone
    from apps.accreditation.models import AccreditationTrackType
    from apps.decisions.models import AccreditationCertificate
    from apps.decisions.public_transparency_helpers import compute_certificate_validity
    from .models import HigherEducationLicense

    today = timezone.localdate()
    q = request.GET.get('q', '').strip()
    governorate = request.GET.get('governorate', '').strip()
    inst_type = request.GET.get('inst_type', '').strip()
    structure_type = request.GET.get('structure_type', '').strip()
    acc_status = request.GET.get('acc_status', '').strip()

    all_institutions_qs = Institution.objects.prefetch_related(
        'colleges__departments',
        'colleges__programs__program_applications__council_decision__certificate',
        'accreditation_applications__council_decision__certificate',
        'higher_ed_licenses',
    ).order_by('name')

    # National KPI counters across full database
    all_inst_list = list(all_institutions_qs)
    kpi = {
        'total_institutions': len(all_inst_list),
        'public_count': 0,
        'private_count': 0,
        'total_colleges': 0,
        'total_departments': 0,
        'total_programs': 0,
        'accredited_institutions': 0,
        'accredited_programs': 0,
        'active_final_licenses': 0,
    }

    governorates_list = sorted({inst.governorate for inst in all_inst_list if inst.governorate})

    enriched_all = []
    for inst in all_inst_list:
        if inst.institution_type == Institution.InstitutionType.PUBLIC_UNIVERSITY:
            kpi['public_count'] += 1
        elif inst.institution_type == Institution.InstitutionType.PRIVATE_UNIVERSITY:
            kpi['private_count'] += 1

        # Resolve institutional accreditation certificate (ONLY published in registry!)
        inst_cert = None
        for app in inst.accreditation_applications.all():
            if app.track == AccreditationTrackType.INSTITUTIONAL and hasattr(app, 'council_decision'):
                if hasattr(app.council_decision, 'certificate'):
                    c = app.council_decision.certificate
                    if not c.is_published_in_registry:
                        continue
                    if c.status == AccreditationCertificate.CertificateStatus.ACTIVE and not c.is_revoked:
                        inst_cert = c
                        break
                    elif not inst_cert:
                        inst_cert = c

        inst_validity = compute_certificate_validity(inst_cert, today=today) if inst_cert else None
        if inst_validity and inst_validity['is_valid']:
            kpi['accredited_institutions'] += 1

        colleges_all = list(inst.colleges.all())
        colleges_count = len(colleges_all)
        depts_count = 0
        progs_count = 0
        acc_progs_count = 0

        for col in colleges_all:
            depts_count += len(list(col.departments.all()))
            for prog in col.programs.all():
                progs_count += 1
                for p_app in prog.program_applications.all():
                    if hasattr(p_app, 'council_decision') and hasattr(p_app.council_decision, 'certificate'):
                        pc = p_app.council_decision.certificate
                        if pc.is_published_in_registry:
                            pval = compute_certificate_validity(pc, today=today)
                            if pval['is_valid']:
                                acc_progs_count += 1
                                break

        active_final_lics = sum(
            1 for lic in inst.higher_ed_licenses.all()
            if lic.license_type == HigherEducationLicense.LicenseType.FINAL
            and lic.status == HigherEducationLicense.LicenseStatus.ACTIVE
        )

        kpi['total_colleges'] += colleges_count
        kpi['total_departments'] += depts_count
        kpi['total_programs'] += progs_count
        kpi['accredited_programs'] += acc_progs_count
        kpi['active_final_licenses'] += active_final_lics

        enriched_all.append({
            'obj': inst,
            'certificate': inst_cert,
            'validity': inst_validity,
            'colleges_count': colleges_count,
            'departments_count': depts_count,
            'programs_count': progs_count,
            'accredited_programs_count': acc_progs_count,
            'active_final_licenses_count': active_final_lics,
        })

    # Apply interactive filters
    filtered_items = []
    q_lower = q.lower()
    for item in enriched_all:
        inst = item['obj']
        if q_lower:
            haystack = " ".join([
                inst.name or '',
                inst.name_en or '',
                inst.code or '',
                inst.decree_number or '',
                inst.governorate or '',
                inst.president_name or '',
            ]).lower()
            if q_lower not in haystack:
                continue
        if governorate and inst.governorate != governorate:
            continue
        if inst_type and inst.institution_type != inst_type:
            continue
        if structure_type and inst.structure_type != structure_type:
            continue
        if acc_status == 'accredited':
            if not item['validity'] or not item['validity']['is_valid']:
                continue
        elif acc_status == 'has_accredited_programs':
            if item['accredited_programs_count'] == 0:
                continue
        elif acc_status == 'licensed':
            if item['active_final_licenses_count'] == 0:
                continue
        filtered_items.append(item)

    can_create = is_licensing_authorized(request.user)
    return render(request, 'institutions/list.html', {
        'institutions': [item['obj'] for item in filtered_items],  # backward compatibility
        'institution_items': filtered_items,
        'kpi': kpi,
        'can_create': can_create,
        'filters': {
            'q': q,
            'governorate': governorate,
            'inst_type': inst_type,
            'structure_type': structure_type,
            'acc_status': acc_status,
        },
        'governorates_list': governorates_list,
        'institution_types': Institution.InstitutionType.choices,
        'structure_types': Institution.StructureType.choices,
    })

@login_required
def institution_create(request):
    """
    Allows Directorate General of Accreditation, Council Secretariat, and Admins to officially register
    a new higher education institution with its ministerial / republican decree number.
    """
    if request.user.role in [User.Roles.BOARD_MEMBER, User.Roles.EXTERNAL_REVIEWER, User.Roles.INSTITUTION_OFFICER]:
        messages.error(request, "غير مصرح لك: قيد وترخيص المؤسسات التعليمية بالسجل الوطني مخصص للإدارة العامة للاعتماد والتراخيص والأمانة الفنية فقط.")
        return redirect('institutions:list')

    if not is_licensing_authorized(request.user):
        messages.error(request, "غير مصرح لك: قيد وترخيص المؤسسات التعليمية بالسجل الوطني مخصص للإدارة العامة للاعتماد والتراخيص والأمانة الفنية فقط.")
        return redirect('institutions:list')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        name_en = request.POST.get('name_en', '').strip()
        code = request.POST.get('code', '').strip().upper()
        inst_type = request.POST.get('institution_type', Institution.InstitutionType.PUBLIC_UNIVERSITY)
        decree = request.POST.get('decree_number', '').strip()
        year_str = request.POST.get('establishment_year', '').strip()
        governorate = request.POST.get('governorate', '').strip()
        city = request.POST.get('city', '').strip()
        address = request.POST.get('address', '').strip()
        website = request.POST.get('website', '').strip()
        official_email = request.POST.get('official_email', '').strip()
        official_phone = request.POST.get('official_phone', '').strip()
        president = request.POST.get('president_name', '').strip()
        quality_dean = request.POST.get('quality_center_dean', '').strip()

        if not name or not code or not governorate:
            messages.error(request, "يرجى ملء الحقول الأساسية: اسم المؤسسة، الرمز التعريفي، والمحافظة.")
            return render(request, 'institutions/institution_form.html', {'types': Institution.InstitutionType.choices})

        if Institution.objects.filter(code=code).exists():
            messages.error(request, f"الرمز التعريفي ({code}) مسجل مسبقاً لمؤسسة أخرى.")
            return render(request, 'institutions/institution_form.html', {'types': Institution.InstitutionType.choices})

        year = int(year_str) if year_str.isdigit() else None

        inst = Institution.objects.create(
            name=name,
            name_en=name_en,
            code=code,
            institution_type=inst_type,
            decree_number=decree,
            establishment_year=year,
            governorate=governorate,
            city=city,
            address=address,
            website=website,
            official_email=official_email,
            official_phone=official_phone,
            president_name=president,
            quality_center_dean=quality_dean,
        )

        record_audit_log(
            user=request.user,
            action='INSTITUTION_REGISTERED',
            target_model='Institution',
            target_id=inst.pk,
            details=f"قيد وترخيص مؤسسة تعليمية جديدة ({inst.name}) بالرمز ({inst.code}) بموجب قرار ({inst.decree_number})",
            request=request
        )

        messages.success(request, f"تم بنجاح قيد وترخيص المؤسسة التعليمية ({inst.name}) في السجل الوطني.")
        return redirect('institutions:detail', pk=inst.pk)

    return render(request, 'institutions/institution_form.html', {
        'types': Institution.InstitutionType.choices
    })

def institution_detail_view(request, pk):
    institution = get_object_or_404(
        Institution.objects.prefetch_related(
            'colleges__programs',
            'colleges__departments__programs',
            'colleges__dean_user',
            'colleges__quality_officer_user',
        ),
        pk=pk
    )
    can_add_college = (
        is_licensing_authorized(request.user) or
        (request.user.is_authenticated and request.user.role == User.Roles.UNIVERSITY_PRESIDENT and request.user.institution_id == institution.id)
    )
    can_add_dept_or_prog = (
        can_add_college or
        (
            request.user.is_authenticated
            and request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.COLLEGE_DEAN]
            and request.user.institution_id == institution.id
        )
    )
    is_owner_or_authorized = can_add_dept_or_prog
    institution_users = (
        _get_assignable_users_for_institution(institution)
        if request.user.is_authenticated else User.objects.none()
    )
    from .license_vault_views import get_scoped_licenses_queryset
    usable_final_licenses = (
        get_scoped_licenses_queryset(request.user, institution=institution, only_usable_final=True)
        if request.user.is_authenticated else []
    )
    return render(request, 'institutions/detail.html', {
        'institution': institution,
        'can_manage': is_owner_or_authorized,
        'can_add_college': can_add_college,
        'can_add_dept_or_prog': can_add_dept_or_prog,
        'can_assign_leaders': can_add_college,
        'institution_users': institution_users,
        'usable_final_licenses': usable_final_licenses,
        'structure_types': Institution.StructureType.choices,
    })


@login_required
def license_document_view(request, entity_type, pk):
    """Displays or downloads the official Ministry of Higher Education Opening License document (RBAC/Tenant guarded)."""
    model_map = {
        'college': College,
        'department': Department,
        'program': AcademicProgram,
    }
    model_cls = model_map.get(entity_type)
    if not model_cls:
        raise Http404("نوع الكيان غير صحيح.")
    obj = get_object_or_404(model_cls, pk=pk)

    # Determine owning institution and college
    if entity_type == 'college':
        inst_id = obj.institution_id
        col_id = obj.pk
    elif entity_type == 'department':
        inst_id = obj.college.institution_id
        col_id = obj.college_id
    else:
        inst_id = obj.college.institution_id
        col_id = obj.college_id

    user = request.user
    authorized = False
    if user.is_superuser or is_licensing_authorized(user) or user.is_general_secretariat or user.is_board or user.role in [User.Roles.MINISTER, User.Roles.PRIME_MINISTER]:
        authorized = True
    elif user.is_institution_rep and user.institution_id == inst_id:
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            authorized = (user.college_id == col_id)
        else:
            authorized = True
    if not authorized:
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على وثيقة الترخيص الوزاري لهذا الكيان.")

    if not obj.ministry_license_file or not os.path.exists(obj.ministry_license_file.path):
        if getattr(obj, 'linked_license_id', None):
            return redirect('institutions:license_certificate_print', pk=obj.linked_license_id)
        raise Http404("ملف الترخيص الوزاري غير متوفر.")
    return FileResponse(
        open(obj.ministry_license_file.path, 'rb'),
        as_attachment=(request.GET.get('download') == '1'),
        filename=os.path.basename(obj.ministry_license_file.path),
    )


@login_required
def college_create(request, inst_pk):
    """
    ONLY University President (for own institution) or Licensing Authorized Council/Admin
    may create a College.
    - STRICTLY BLOCKED (403) for Quality Officers (their scope is Department & Program ONLY).
    - STRICTLY GATED by official Ministry of Higher Education Opening License (number + file OR electronic_license_ref).
    - Supports linking existing system users (including UNASSIGNED) OR creating & immediately activating
      College Dean & College Quality Officer accounts (notifying Admin per A1).
    """
    institution = get_object_or_404(Institution, pk=inst_pk)

    if request.user.role in [
        User.Roles.INSTITUTION_OFFICER,
        User.Roles.COLLEGE_QUALITY_OFFICER,
        User.Roles.COLLEGE_DEAN,
        User.Roles.BOARD_MEMBER,
        User.Roles.EXTERNAL_REVIEWER,
    ]:
        return HttpResponseForbidden(
            "غير مصرح لك: صلاحية إضافة الكليات مخصصة حصراً لرئيس الجامعة والجهات المرخصة؛ "
            "صلاحية مسؤول الجودة تقتصر على إضافة الأقسام والبرامج فقط."
        )

    is_sec_or_admin = is_licensing_authorized(request.user)
    is_owner_president = (
        request.user.role == User.Roles.UNIVERSITY_PRESIDENT and
        request.user.institution_id == institution.id
    )
    if not (is_sec_or_admin or is_owner_president):
        return HttpResponseForbidden("غير مصرح لك بإضافة كليات لهذه المؤسسة.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        dean_name = request.POST.get('dean_name', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()
        year_str = request.POST.get('establishment_year', '').strip()
        year = int(year_str) if year_str.isdigit() else None

        if not name:
            messages.error(request, "اسم الكلية حقل إلزامي.")
            return redirect('institutions:detail', pk=institution.pk)

        if College.objects.filter(institution=institution, name=name).exists():
            messages.error(request, f"الكلية ({name}) مسجلة مسبقاً في هذه المؤسسة.")
            return redirect('institutions:detail', pk=institution.pk)

        ok_lic, lic_num, lic_date, lic_file, elec_ref, linked_lic, err_lic = _validate_ministry_license(request, institution=institution)
        if not ok_lic:
            messages.error(request, err_lic)
            return redirect('institutions:detail', pk=institution.pk)

        with transaction.atomic():
            college = College.objects.create(
                institution=institution,
                name=name,
                dean_name=dean_name,
                email=email,
                phone=phone,
                establishment_year=year,
                ministry_license_number=lic_num,
                ministry_license_date=lic_date,
                ministry_license_file=lic_file,
                electronic_license_ref=elec_ref,
                linked_license=linked_lic,
            )

            dean_user, dean_err = _resolve_or_create_college_leader(
                request, institution, college, 'dean', User.Roles.COLLEGE_DEAN, 'عميد الكلية'
            )
            if dean_err:
                transaction.set_rollback(True)
                messages.error(request, dean_err)
                return redirect('institutions:detail', pk=institution.pk)

            qo_user, qo_err = _resolve_or_create_college_leader(
                request, institution, college, 'qo', User.Roles.COLLEGE_QUALITY_OFFICER, 'مسؤول جودة الكلية'
            )
            if qo_err:
                transaction.set_rollback(True)
                messages.error(request, qo_err)
                return redirect('institutions:detail', pk=institution.pk)

            if dean_user:
                college.dean_user = dean_user
                college.dean_name = dean_user.get_full_name() or dean_user.username
            if qo_user:
                college.quality_officer_user = qo_user
            college.save(update_fields=['dean_user', 'dean_name', 'quality_officer_user'])

            record_audit_log(
                user=request.user,
                action='COLLEGE_CREATED',
                target_model='College',
                target_id=college.pk,
                details=(
                    f"إضافة كلية جديدة ({college.name}) لمؤسسة ({institution.name}) "
                    f"بموجب الترخيص الوزاري ({lic_num})"
                ),
                request=request
            )
        messages.success(request, f"تمت إضافة الكلية ({college.name}) وتوثيق الترخيص الوزاري ({lic_num}) بنجاح.")
    nxt = request.POST.get('next', '').strip()
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect('institutions:detail', pk=institution.pk)

@login_required
def department_create(request, college_pk):
    college = get_object_or_404(College.objects.select_related('institution'), pk=college_pk)
    institution = college.institution

    # Board members and external reviewers cannot manage academic structures
    if request.user.role in [User.Roles.BOARD_MEMBER, User.Roles.EXTERNAL_REVIEWER]:
        return HttpResponseForbidden("غير مصرح لأعضاء مجلس الإدارة أو المحكمين بإدارة الهيكل الأكاديمي للمؤسسات التعليمية.")

    is_sec_or_admin = is_licensing_authorized(request.user)
    is_owner_officer = (
        (request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT] and request.user.institution_id and request.user.institution_id == institution.id) or
        (
            request.user.role == User.Roles.COLLEGE_DEAN
            and request.user.institution_id == institution.id
            and (request.user.college_id == college.id or college.dean_user_id == request.user.id)
        ) or
        (
            request.user.role == User.Roles.COLLEGE_QUALITY_OFFICER
            and request.user.institution_id == institution.id
            and (request.user.college_id == college.id or college.quality_officer_user_id == request.user.id)
        )
    )
    if not (is_sec_or_admin or is_owner_officer):
        return HttpResponseForbidden("غير مصرح لك بإدارة أقسام هذه الكلية؛ صلاحية مسؤول جودة وعميد الكلية محصورة بكليته فقط.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        head_name = request.POST.get('head_name', '').strip()
        year_str = request.POST.get('establishment_year', '').strip()
        year = int(year_str) if year_str.isdigit() else None

        if not name:
            messages.error(request, "اسم القسم حقل إلزامي.")
            return redirect('institutions:detail', pk=institution.pk)

        if Department.objects.filter(college=college, name=name).exists():
            messages.error(request, f"القسم ({name}) مسجل مسبقاً في هذه الكلية.")
            return redirect('institutions:detail', pk=institution.pk)

        ok_lic, lic_num, lic_date, lic_file, elec_ref, linked_lic, err_lic = _validate_ministry_license(request, institution=institution)
        if not ok_lic:
            messages.error(request, err_lic)
            return redirect('institutions:detail', pk=institution.pk)

        dept = Department.objects.create(
            college=college,
            name=name,
            head_name=head_name,
            establishment_year=year,
            ministry_license_number=lic_num,
            ministry_license_date=lic_date,
            ministry_license_file=lic_file,
            electronic_license_ref=elec_ref,
            linked_license=linked_lic,
        )
        record_audit_log(
            user=request.user,
            action='DEPARTMENT_CREATED',
            target_model='Department',
            target_id=dept.pk,
            details=f"إضافة قسم أكاديمي جديد ({dept.name}) لكلية ({college.name}) بموجب الترخيص الوزاري ({lic_num})",
            request=request
        )
        messages.success(request, f"تمت إضافة القسم الأكاديمي ({dept.name}) وتوثيق الترخيص الوزاري ({lic_num}) بنجاح.")
    nxt = request.POST.get('next', '').strip()
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect('institutions:detail', pk=institution.pk)

@login_required
def program_create(request, college_pk):
    college = get_object_or_404(College.objects.select_related('institution'), pk=college_pk)
    institution = college.institution

    # Board members and external reviewers cannot manage academic structures
    if request.user.role in [User.Roles.BOARD_MEMBER, User.Roles.EXTERNAL_REVIEWER]:
        return HttpResponseForbidden("غير مصرح لأعضاء مجلس الإدارة أو المحكمين بإدارة الهيكل الأكاديمي للمؤسسات التعليمية.")

    is_sec_or_admin = is_licensing_authorized(request.user)
    is_owner_officer = (
        (request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT] and request.user.institution_id and request.user.institution_id == institution.id) or
        (
            request.user.role == User.Roles.COLLEGE_DEAN
            and request.user.institution_id == institution.id
            and (request.user.college_id == college.id or college.dean_user_id == request.user.id)
        ) or
        (
            request.user.role == User.Roles.COLLEGE_QUALITY_OFFICER
            and request.user.institution_id == institution.id
            and (request.user.college_id == college.id or college.quality_officer_user_id == request.user.id)
        )
    )
    if not (is_sec_or_admin or is_owner_officer):
        return HttpResponseForbidden("غير مصرح لك بإضافة برامج لهذه الكلية؛ صلاحية مسؤول جودة وعميد الكلية محصورة بكليته فقط.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        code = request.POST.get('code', '').strip()
        degree_level = request.POST.get('degree_level', AcademicProgram.DegreeLevel.BACHELOR)
        study_system = request.POST.get('study_system', AcademicProgram.StudySystem.CREDIT_HOURS)
        duration_str = request.POST.get('study_duration_years', '4.0').strip()
        credit_hours_str = request.POST.get('total_credit_hours', '130').strip()
        head_name = request.POST.get('department_head', '').strip()
        dept_id = request.POST.get('department_id')

        department = None
        if dept_id:
            department = Department.objects.filter(pk=dept_id, college=college).first()

        if not name:
            messages.error(request, "اسم البرنامج الأكاديمي إلزامي.")
            return redirect('institutions:detail', pk=institution.pk)

        if AcademicProgram.objects.filter(college=college, name=name).exists():
            messages.error(request, f"البرنامج الأكاديمي ({name}) مسجل مسبقاً في هذه الكلية.")
            return redirect('institutions:detail', pk=institution.pk)

        ok_lic, lic_num, lic_date, lic_file, elec_ref, linked_lic, err_lic = _validate_ministry_license(
            request, institution=institution, num_field='ministry_approval_decree'
        )
        if not ok_lic:
            messages.error(request, err_lic)
            return redirect('institutions:detail', pk=institution.pk)

        try:
            duration = float(duration_str)
        except ValueError:
            duration = 4.0

        try:
            credit_hours = int(credit_hours_str)
        except ValueError:
            credit_hours = 130

        from apps.standards.models import AcademicSector
        academic_sector = request.POST.get('academic_sector', AcademicSector.GENERAL).strip()
        if academic_sector not in dict(AcademicSector.choices):
            academic_sector = AcademicSector.GENERAL

        program = AcademicProgram.objects.create(
            college=college,
            department=department,
            name=name,
            code=code,
            academic_sector=academic_sector,
            degree_level=degree_level,
            study_system=study_system,
            study_duration_years=duration,
            total_credit_hours=credit_hours,
            department_head=head_name,
            ministry_approval_decree=lic_num,
            ministry_license_date=lic_date,
            ministry_license_file=lic_file,
            electronic_license_ref=elec_ref,
            linked_license=linked_lic,
        )
        record_audit_log(
            user=request.user,
            action='PROGRAM_CREATED',
            target_model='AcademicProgram',
            target_id=program.pk,
            details=f"إضافة برنامج أكاديمي ({program.name}) بكلية ({college.name}) بموجب الترخيص الوزاري ({lic_num})",
            request=request
        )
        messages.success(request, f"تمت إضافة البرنامج الأكاديمي ({program.name}) وتوثيق الترخيص الوزاري ({lic_num}) بنجاح.")
    nxt = request.POST.get('next', '').strip()
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect('institutions:detail', pk=institution.pk)

@require_GET
def api_dependent_structure(request):
    """
    Returns dependent cascade:
    ?institution_id=X -> colleges
    ?college_id=Y -> departments & programs
    """
    inst_id = request.GET.get('institution_id')
    college_id = request.GET.get('college_id')

    if inst_id:
        colleges = College.objects.filter(institution_id=inst_id).values('id', 'name')
        return JsonResponse({'colleges': list(colleges)})
    elif college_id:
        departments = Department.objects.filter(college_id=college_id).values('id', 'name')
        programs = AcademicProgram.objects.filter(college_id=college_id).values('id', 'name', 'department_id')
        return JsonResponse({
            'departments': list(departments),
            'programs': list(programs),
        })
    return JsonResponse({'error': 'Missing parameters'}, status=400)


@login_required
def college_assign_leaders(request, college_pk):
    """
    Allows University President (or Licensing Authorized Council/Admin) to appoint and link
    the College Dean (عميد الكلية) and College Quality Officer (مسؤول الجودة بالكلية)
    by EITHER selecting an existing approved user (including UNASSIGNED) OR creating &
    immediately activating a new account (notifying System Admin per A1).
    """
    college = get_object_or_404(College.objects.select_related('institution'), pk=college_pk)
    institution = college.institution

    is_authorized = (
        is_licensing_authorized(request.user) or
        (request.user.role == User.Roles.UNIVERSITY_PRESIDENT and request.user.institution_id == institution.id)
    )
    if not is_authorized:
        return HttpResponseForbidden("غير مصرح لك: تعيين وربط عميد الكلية ومسؤول جودتها مخصص حصراً لرئيس الجامعة.")

    if request.method == 'POST':
        dean_name = request.POST.get('dean_name', '').strip()

        with transaction.atomic():
            dean_user, dean_err = _resolve_or_create_college_leader(
                request, institution, college, 'dean', User.Roles.COLLEGE_DEAN, 'عميد الكلية'
            )
            if dean_err:
                transaction.set_rollback(True)
                messages.error(request, dean_err)
                return redirect('institutions:detail', pk=institution.pk)

            qo_user, qo_err = _resolve_or_create_college_leader(
                request, institution, college, 'qo', User.Roles.COLLEGE_QUALITY_OFFICER, 'مسؤول جودة الكلية'
            )
            if qo_err:
                transaction.set_rollback(True)
                messages.error(request, qo_err)
                return redirect('institutions:detail', pk=institution.pk)

            if dean_user:
                college.dean_user = dean_user
                college.dean_name = dean_user.get_full_name() or dean_user.username
            elif dean_name:
                college.dean_name = dean_name

            if qo_user:
                college.quality_officer_user = qo_user

            college.save()

            record_audit_log(
                user=request.user,
                action='COLLEGE_LEADERS_ASSIGNED',
                target_model='College',
                target_id=college.pk,
                details=f"تعيين قيادات كلية ({college.name}): العميد ({college.effective_dean_name})، مسؤول الجودة ({college.effective_quality_officer_name})",
                request=request
            )
        messages.success(request, f"تم بنجاح تحديث وتعيين قيادات كلية ({college.name}).")

    nxt = request.POST.get('next', '').strip()
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect('institutions:detail', pk=institution.pk)


@login_required
def institution_structure_toggle(request, pk):
    """
    Toggles institution structure between MULTI_COLLEGE (full university)
    and SINGLE_COLLEGE (specialized single-faculty college).
    """
    institution = get_object_or_404(Institution, pk=pk)

    is_authorized = (
        is_licensing_authorized(request.user) or
        (request.user.role in [User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER] and request.user.institution_id == institution.id)
    )
    if not is_authorized:
        return HttpResponseForbidden("غير مصرح لك بتغيير الهيكل التنظيمي للمؤسسة.")

    if request.method == 'POST':
        new_structure = request.POST.get('structure_type')
        if new_structure in [c[0] for c in Institution.StructureType.choices]:
            institution.structure_type = new_structure
            
            # If switched to single college and no colleges exist, create default primary college
            if new_structure == Institution.StructureType.SINGLE_COLLEGE and institution.colleges.count() == 0:
                col = College.objects.create(
                    institution=institution,
                    name=f"الكلية التخصصية - {institution.name}",
                    dean_name=institution.president_name,
                    establishment_year=institution.establishment_year
                )
                messages.info(request, f"تم إنشاء الكلية التخصصية المدمجة ({col.name}) تلقائياً لتوافق نموذج الكلية الواحدة.")

            institution.save(update_fields=['structure_type'])

            record_audit_log(
                user=request.user,
                action='INSTITUTION_STRUCTURE_CHANGED',
                target_model='Institution',
                target_id=institution.pk,
                details=f"تغيير الهيكل التنظيمي للمؤسسة ({institution.name}) إلى ({institution.get_structure_type_display()})",
                request=request
            )
            messages.success(request, f"تم تغيير الهيكل التنظيمي إلى ({institution.get_structure_type_display()}) بنجاح.")

    return redirect('institutions:detail', pk=institution.pk)
