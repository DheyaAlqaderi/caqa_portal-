"""
Stage 5: Higher Education Licenses Vault (شهادات تراخيص التعليم العالي الأولية والنهائية)
=======================================================================================
Dedicated independent section scoped to:
  - University Quality Officers (COLLEGE_QUALITY_OFFICER, INSTITUTION_OFFICER)
  - College Deans (COLLEGE_DEAN)
  - University Presidents (UNIVERSITY_PRESIDENT)
  - Ministry of Higher Education & Supreme Council Stakeholders (MINISTER, MOHE_EDUCATIONAL_SECTOR,
    SUPREME_COUNCIL_HE, MOHE_ADMISSIONS_DIRECTOR, PRIME_MINISTER)
  - CAQA Leadership & Secretariat (COUNCIL_CHAIRMAN, COUNCIL_VICE_CHAIRMAN, BOARD_MEMBER,
    COUNCIL_SECRETARY_GENERAL, COUNCIL_SECRETARY, DG_ACCREDITATION, DG_EVALUATION, DG_QUALITY,
    DG_FINANCE_ADMIN, LEGAL_DIRECTOR, ADMIN)

Provides:
  1. Automatic generation of verifiable Initial (Provisional — NO Admissions) and Final
     Higher Education License Certificates with QR codes directly from the Opening Cycle.
  2. Archiving of legacy paper Ministerial licenses (with security-validated document uploads).
  3. Strict multi-tenant isolation (University / College scope) and RBAC enforcement.
  4. Centralized reusable picker & validation helpers for linking Initial/Final licenses
     to any system operation (Colleges, Departments, Programs, Accreditation Applications, etc.),
     with statutory blocking of Initial Licenses wherever a Final License is legally required.
"""
import os
from datetime import date
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden, Http404, FileResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from .models import (
    Institution,
    College,
    Department,
    AcademicProgram,
    OpeningRequest,
    HigherEducationLicense,
)

ALLOWED_VAULT_DOC_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx'}
FORBIDDEN_VAULT_DOC_EXTENSIONS = {
    'exe', 'bat', 'sh', 'cmd', 'js', 'php', 'py', 'vbs', 'msi', 'scr', 'html', 'htm', 'svg'
}

UNIVERSITY_VAULT_ROLES = {
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_DEAN,
    User.Roles.COLLEGE_QUALITY_OFFICER,
}

OVERSIGHT_VAULT_ROLES = {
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
}

LICENSE_VERIFIER_ROLES = {
    User.Roles.ADMIN,
    User.Roles.MINISTER,
    User.Roles.MOHE_EDUCATIONAL_SECTOR,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.DG_ACCREDITATION,
}


def can_access_licenses_vault(user):
    """True iff user is authorized to enter the Higher Education Licenses Vault section."""
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    if user.role in OVERSIGHT_VAULT_ROLES:
        return True
    if user.role in UNIVERSITY_VAULT_ROLES and user.institution_id:
        return True
    return False


def can_archive_legacy_license(user):
    """University leadership (President, Quality Officers, College Deans) and Ministry/CAQA licensing officers."""
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    if user.role in LICENSE_VERIFIER_ROLES:
        return True
    if user.role in UNIVERSITY_VAULT_ROLES and user.institution_id:
        return True
    return False


def can_verify_legacy_license(user):
    if not (user and user.is_authenticated):
        return False
    return user.is_superuser or user.role in LICENSE_VERIFIER_ROLES


def get_scoped_licenses_queryset(user, institution=None, college=None, only_usable_final=False):
    """
    Returns strictly tenant-isolated HigherEducationLicense queryset for the given user.
    - University President & Institution Quality Officer: all licenses of their institution.
    - College Dean & College Quality Officer: licenses linked to their college OR institution-wide
      licenses (college is None) within their own institution ONLY.
    - Ministry / CAQA / Admin: all licenses (optionally filtered by institution/college).
    - Unauthorized roles: empty queryset.
    """
    qs = HigherEducationLicense.objects.select_related(
        'institution', 'college', 'department', 'program', 'opening_request', 'issued_by', 'archived_by'
    )

    if not (user and user.is_authenticated):
        return qs.none()

    if user.is_superuser or user.role in OVERSIGHT_VAULT_ROLES:
        if institution is not None:
            qs = qs.filter(institution=institution)
        if college is not None:
            qs = qs.filter(Q(college=college) | Q(college__isnull=True))
    elif user.role in UNIVERSITY_VAULT_ROLES:
        if not user.institution_id:
            return qs.none()
        qs = qs.filter(institution_id=user.institution_id)
        if institution is not None and institution.id != user.institution_id:
            return qs.none()
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            # Scoped to user's college (or institution-wide establishment/university licenses)
            user_col_ids = set()
            if user.college_id:
                user_col_ids.add(user.college_id)
            if user.role == User.Roles.COLLEGE_DEAN:
                user_col_ids.update(College.objects.filter(dean_user=user).values_list('id', flat=True))
            elif user.role == User.Roles.COLLEGE_QUALITY_OFFICER:
                user_col_ids.update(College.objects.filter(quality_officer_user=user).values_list('id', flat=True))

            if user_col_ids:
                qs = qs.filter(Q(college_id__in=user_col_ids) | Q(college__isnull=True))
            else:
                qs = qs.filter(college__isnull=True)

            if college is not None:
                if college.id not in user_col_ids:
                    return qs.none()
                qs = qs.filter(Q(college=college) | Q(college__isnull=True))
        elif college is not None:
            qs = qs.filter(Q(college=college) | Q(college__isnull=True))
    else:
        return qs.none()

    if only_usable_final:
        qs = qs.filter(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )

    return qs.distinct()


def _can_view_single_license(user, lic):
    return get_scoped_licenses_queryset(user).filter(pk=lic.pk).exists()


def _parse_date_safe(val, fallback=None):
    if isinstance(val, date):
        return val
    if not val:
        return fallback
    try:
        return date.fromisoformat(str(val).strip()[:10])
    except (ValueError, TypeError):
        return fallback


def _save_license_to_my_library(lic, actor=None):
    """
    Auto-saves a clickable, printable reference of the Initial or Final Higher Education License
    inside «مكتبتي» (UserDocument) for the issuing Minister and the scoped University leadership
    (President, University Quality Officer, and College Dean / Quality Officer if linked to a college).
    """
    from apps.accounts.models import UserDocument

    print_url = reverse('institutions:license_certificate_print', args=[lic.pk])
    kind_label = 'شهادة ترخيص أولي (مبدئي — محظور القبول)' if lic.is_initial else 'شهادة ترخيص نهائي معتمد'
    title = f"{kind_label}: {lic.entity_name} — رقم ({lic.license_number})"
    desc = (
        f"المؤسسة: {lic.institution.name} | الكيان: {lic.get_entity_type_display()} ({lic.entity_name}) | "
        f"تاريخ الصدور: {lic.issue_date} | الحالة: {lic.get_status_display()}"
    )

    owners = []
    if actor and getattr(actor, 'pk', None):
        owners.append(actor)

    uni_qs = User.objects.filter(
        institution_id=lic.institution_id,
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
        role__in=[User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER],
    )
    owners.extend(list(uni_qs))

    if lic.college_id:
        col_qs = User.objects.filter(
            institution_id=lic.institution_id,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
            role__in=[User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER],
        ).filter(
            Q(college_id=lic.college_id)
            | Q(chaired_colleges__id=lic.college_id)
            | Q(quality_managed_colleges__id=lic.college_id)
        ).distinct()
        owners.extend(list(col_qs))

    seen_ids = set()
    for owner in owners:
        if not owner or owner.pk in seen_ids:
            continue
        seen_ids.add(owner.pk)
        UserDocument.objects.update_or_create(
            owner=owner,
            system_source_url=print_url,
            defaults={
                'title': title[:255],
                'description': desc,
                'doc_type': UserDocument.DocumentType.CERTIFICATE,
            },
        )


def sync_opening_request_license(opening_req, license_type, actor=None, request=None, uploaded_doc=None):
    """
    Auto-creates or updates an official electronic HigherEducationLicense in the Vault
    when H.E. Minister issues an Initial (Stage 2B) or Final (Stage 6B) Opening License.
    - Keyed strictly by (opening_request, license_type) so INITIAL and FINAL certificates
      are ALWAYS stored as separate immutable records and NEVER overwrite each other even
      if the Minister reuses the same decree number!
    - Generates QR code pointing to /institutions/verify-license/<uuid>/.
    - Auto-saves printable certificate link in «مكتبتي» (UserDocument) for University & Minister.
    - When issuing FINAL, marks any prior INITIAL license for the same opening_req as
      SUPERSEDED_BY_FINAL and links the FINAL license onto auto-registered College/Dept/Program.
    """
    is_initial = (license_type == HigherEducationLicense.LicenseType.INITIAL)
    today = timezone.localdate()

    if is_initial:
        lic_number = opening_req.initial_license_number or f"ترخيص-أولي-{today.year}-{opening_req.pk:04d}"
        issue_dt = _parse_date_safe(opening_req.initial_license_date, today)
        expiry_dt = _parse_date_safe(opening_req.initial_license_expiry_date, None)
        notes = opening_req.initial_license_notes
        capacity = None
        portal_code = ''
        # Preserve SUPERSEDED_BY_FINAL if a final license already exists for this opening request
        has_final = HigherEducationLicense.objects.filter(
            opening_request=opening_req,
            license_type=HigherEducationLicense.LicenseType.FINAL,
        ).exists()
        status = (
            HigherEducationLicense.LicenseStatus.SUPERSEDED_BY_FINAL
            if has_final
            else HigherEducationLicense.LicenseStatus.ACTIVE
        )
    else:
        lic_number = opening_req.ministerial_license_number or f"قرار-وزاري-افتتاح-{today.year}-{opening_req.pk:04d}"
        issue_dt = _parse_date_safe(opening_req.ministerial_license_date, today)
        expiry_dt = None
        notes = opening_req.ministerial_license_notes
        capacity = opening_req.approved_seat_capacity
        portal_code = opening_req.admissions_portal_code or ''
        status_map = {
            OpeningRequest.LicenseStatus.ACTIVE: HigherEducationLicense.LicenseStatus.ACTIVE,
            OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED: HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
            OpeningRequest.LicenseStatus.REVOKED: HigherEducationLicense.LicenseStatus.REVOKED,
        }
        status = status_map.get(opening_req.license_status, HigherEducationLicense.LicenseStatus.ACTIVE)

    # Ensure uniqueness of (license_number, license_type) across DIFFERENT opening requests
    existing_same_num = HigherEducationLicense.objects.filter(
        license_number=lic_number,
        license_type=license_type,
    ).exclude(opening_request=opening_req).exists()
    if existing_same_num:
        lic_number = f"{lic_number}-{opening_req.pk:04d}"

    target_college = opening_req.registered_college or opening_req.target_college

    defaults = {
        'license_number': lic_number,
        'institution': opening_req.institution,
        'college': target_college,
        'department': opening_req.registered_department,
        'program': opening_req.registered_program,
        'entity_type': opening_req.entity_type,
        'entity_name': opening_req.proposed_name,
        'accreditation_scope': opening_req.accreditation_scope,
        'issue_date': issue_dt,
        'expiry_date': expiry_dt,
        'approved_seat_capacity': capacity,
        'admissions_portal_code': portal_code,
        'supreme_council_decree_ref': opening_req.supreme_council_decree_ref or '',
        'board_decree_ref': opening_req.board_decree_ref or '',
        'status': status,
        'status_notes': opening_req.license_status_reason or '',
        'is_verified_electronic': True,
        'issued_by': actor or (opening_req.initial_licensed_by if is_initial else opening_req.licensed_by),
        'notes': notes,
    }
    if uploaded_doc:
        defaults['license_document_file'] = uploaded_doc

    lic, _ = HigherEducationLicense.objects.update_or_create(
        opening_request=opening_req,
        license_type=license_type,
        defaults=defaults,
    )

    # Generate QR code if missing
    if not lic.qr_code_image:
        verify_path = reverse('institutions:license_public_verify', args=[lic.verification_uuid])
        verify_url = request.build_absolute_uri(verify_path) if request is not None else verify_path
        lic.generate_qr_code(verify_url)
        if lic.qr_code_image:
            lic.save(update_fields=['qr_code_image'])

    if not is_initial:
        # Ensure any prior INITIAL license on this opening request is preserved & marked SUPERSEDED_BY_FINAL
        if opening_req.initial_license_number and not HigherEducationLicense.objects.filter(
            opening_request=opening_req,
            license_type=HigherEducationLicense.LicenseType.INITIAL,
        ).exists():
            sync_opening_request_license(
                opening_req,
                HigherEducationLicense.LicenseType.INITIAL,
                actor=opening_req.initial_licensed_by or actor,
                request=request,
            )

        HigherEducationLicense.objects.filter(
            opening_request=opening_req,
            license_type=HigherEducationLicense.LicenseType.INITIAL,
        ).exclude(pk=lic.pk).update(
            status=HigherEducationLicense.LicenseStatus.SUPERSEDED_BY_FINAL,
            status_notes=f"تم استبداله تلقائياً بصدور الترخيص النهائي رقم ({lic.license_number}).",
        )
        # Link the Final License onto auto-registered College / Department / Program
        if opening_req.registered_college_id:
            College.objects.filter(pk=opening_req.registered_college_id).update(linked_license=lic)
        if opening_req.registered_department_id:
            Department.objects.filter(pk=opening_req.registered_department_id).update(linked_license=lic)
        if opening_req.registered_program_id:
            AcademicProgram.objects.filter(pk=opening_req.registered_program_id).update(linked_license=lic)

    # Auto-save printable certificate into «مكتبتي» (UserDocument)
    _save_license_to_my_library(lic, actor=actor)

    return lic


def sync_opening_license_post_updates(opening_req):
    """Syncs Admissions Portal Code, Approved Capacity, and Regulatory Status onto the Final HigherEducationLicense."""
    final_lic = HigherEducationLicense.objects.filter(
        opening_request=opening_req,
        license_type=HigherEducationLicense.LicenseType.FINAL,
    ).first()
    if not final_lic:
        return None
    status_map = {
        OpeningRequest.LicenseStatus.ACTIVE: HigherEducationLicense.LicenseStatus.ACTIVE,
        OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED: HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
        OpeningRequest.LicenseStatus.REVOKED: HigherEducationLicense.LicenseStatus.REVOKED,
    }
    final_lic.status = status_map.get(opening_req.license_status, HigherEducationLicense.LicenseStatus.ACTIVE)
    final_lic.approved_seat_capacity = opening_req.approved_seat_capacity
    final_lic.admissions_portal_code = opening_req.admissions_portal_code or ''
    final_lic.status_notes = opening_req.license_status_reason or ''
    final_lic.save(update_fields=['status', 'approved_seat_capacity', 'admissions_portal_code', 'status_notes', 'updated_at'])
    return final_lic


@login_required
def licenses_vault_dashboard(request):
    """
    Dedicated Independent Section:
    «شهادات تراخيص التعليم العالي الأولية والنهائية»
    Accessible to University President, College Dean, Quality Officers (Institution & College),
    Ministry Stakeholders, and CAQA Leadership/Secretariat — strictly scoped per tenant/college.
    """
    if not can_access_licenses_vault(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك بالدخول إلى خزنة شهادات تراخيص التعليم العالي الأولية والنهائية."
        )

    base_qs = get_scoped_licenses_queryset(request.user)

    # Filters
    f_type = request.GET.get('type', '').strip()
    f_status = request.GET.get('status', '').strip()
    f_entity = request.GET.get('entity_type', '').strip()
    f_inst = request.GET.get('institution', '').strip()
    f_q = request.GET.get('q', '').strip()

    licenses_qs = base_qs
    if f_type in dict(HigherEducationLicense.LicenseType.choices):
        licenses_qs = licenses_qs.filter(license_type=f_type)
    if f_status in dict(HigherEducationLicense.LicenseStatus.choices):
        licenses_qs = licenses_qs.filter(status=f_status)
    if f_entity in dict(HigherEducationLicense.EntityScope.choices):
        licenses_qs = licenses_qs.filter(entity_type=f_entity)
    if f_inst.isdigit() and (request.user.is_superuser or request.user.role in OVERSIGHT_VAULT_ROLES):
        licenses_qs = licenses_qs.filter(institution_id=int(f_inst))
    if f_q:
        licenses_qs = licenses_qs.filter(
            Q(license_number__icontains=f_q)
            | Q(entity_name__icontains=f_q)
            | Q(institution__name__icontains=f_q)
            | Q(admissions_portal_code__icontains=f_q)
        )

    # KPI Metrics (always scoped to user's base_qs!)
    stats = {
        'total': base_qs.count(),
        'final_active': base_qs.filter(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).count(),
        'initial_active': base_qs.filter(
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).count(),
        'suspended_or_revoked': base_qs.filter(
            status__in=[
                HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
                HigherEducationLicense.LicenseStatus.REVOKED,
                HigherEducationLicense.LicenseStatus.EXPIRED,
            ]
        ).count(),
    }

    is_oversight = request.user.is_superuser or request.user.role in OVERSIGHT_VAULT_ROLES
    institutions_list = Institution.objects.all().order_by('name') if is_oversight else Institution.objects.filter(pk=request.user.institution_id)

    # Scoped colleges for the legacy archive modal
    if is_oversight:
        colleges_for_archive = College.objects.select_related('institution').order_by('institution__name', 'name')
    elif request.user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER] and request.user.college_id:
        colleges_for_archive = College.objects.filter(pk=request.user.college_id)
    elif request.user.institution_id:
        colleges_for_archive = College.objects.filter(institution_id=request.user.institution_id).order_by('name')
    else:
        colleges_for_archive = College.objects.none()

    context = {
        'licenses': licenses_qs,
        'stats': stats,
        'is_oversight': is_oversight,
        'can_archive': can_archive_legacy_license(request.user),
        'can_verify': can_verify_legacy_license(request.user),
        'institutions_list': institutions_list,
        'colleges_for_archive': colleges_for_archive,
        'license_types': HigherEducationLicense.LicenseType.choices,
        'license_statuses': HigherEducationLicense.LicenseStatus.choices,
        'entity_scopes': HigherEducationLicense.EntityScope.choices,
        'filters': {
            'type': f_type,
            'status': f_status,
            'entity_type': f_entity,
            'institution': f_inst,
            'q': f_q,
        },
    }
    return render(request, 'institutions/licenses/vault_dashboard.html', context)


@login_required
def license_archive_create(request):
    """
    Allows University President, Quality Officers, College Deans (within their scope),
    or Ministry/CAQA Licensing Officers to archive a legacy paper Ministry License
    (Initial or Final) into the centralized HigherEducationLicense vault so it can be
    reused across system operations.
    """
    if not can_archive_legacy_license(request.user):
        return HttpResponseForbidden("غير مصرح لك بأرشفة شهادات التراخيص الوزارية في الخزنة.")

    if request.method != 'POST':
        return redirect('institutions:licenses_vault')

    is_oversight = request.user.is_superuser or request.user.role in LICENSE_VERIFIER_ROLES
    if is_oversight:
        inst_id = request.POST.get('institution_id', '').strip()
        if not inst_id.isdigit():
            messages.error(request, "يرجى اختيار المؤسسة التعليمية الصادر لها الترخيص.")
            return redirect('institutions:licenses_vault')
        institution = get_object_or_404(Institution, pk=int(inst_id))
    else:
        institution = request.user.institution
        if not institution:
            return HttpResponseForbidden("حسابك غير مرتبط بمؤسسة تعليمية.")

    license_type = request.POST.get('license_type', HigherEducationLicense.LicenseType.FINAL).strip()
    license_number = request.POST.get('license_number', '').strip()
    entity_type = request.POST.get('entity_type', HigherEducationLicense.EntityScope.BACHELOR_PROGRAM).strip()
    entity_name = request.POST.get('entity_name', '').strip()
    issue_date_str = request.POST.get('issue_date', '').strip()
    expiry_date_str = request.POST.get('expiry_date', '').strip()
    capacity_str = request.POST.get('approved_seat_capacity', '').strip()
    college_id = request.POST.get('college_id', '').strip()
    notes = request.POST.get('notes', '').strip()
    doc_file = request.FILES.get('license_document_file')

    if license_type not in dict(HigherEducationLicense.LicenseType.choices):
        messages.error(request, "نوع الترخيص غير صالح.")
        return redirect('institutions:licenses_vault')
    if entity_type not in dict(HigherEducationLicense.EntityScope.choices):
        messages.error(request, "نوع الكيان المرخص غير صالح.")
        return redirect('institutions:licenses_vault')
    if not license_number or not entity_name:
        messages.error(request, "رقم القرار/الترخيص الوزاري واسم الكيان المرخص حقول إلزامية.")
        return redirect('institutions:licenses_vault')
    if HigherEducationLicense.objects.filter(license_number=license_number, license_type=license_type).exists():
        messages.error(request, f"رقم الترخيص ({license_number}) من نفس النوع مسجل ومؤرشف مسبقاً في خزنة التراخيص.")
        return redirect('institutions:licenses_vault')

    # Security validation for uploaded file
    if not doc_file and not is_oversight:
        messages.error(request, "شرط إلزامي لأرشفة التراخيص الورقية: يرجى إرفاق نسخة ضوئية معتمدة من قرار الترخيص (PDF/صورة).")
        return redirect('institutions:licenses_vault')
    if doc_file:
        ext = doc_file.name.rsplit('.', 1)[-1].lower() if '.' in doc_file.name else ''
        if ext in FORBIDDEN_VAULT_DOC_EXTENSIONS or ext not in ALLOWED_VAULT_DOC_EXTENSIONS:
            messages.error(request, f"ملف الوثيقة بصيغة غير مسموحة أمنياً (.{ext}). الصيغ المسموحة: PDF أو صور أو Word.")
            return redirect('institutions:licenses_vault')

    college = None
    if request.user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER] and request.user.college_id:
        college = request.user.college
    elif college_id.isdigit():
        college = College.objects.filter(pk=int(college_id), institution=institution).first()

    issue_dt = _parse_date_safe(issue_date_str, timezone.localdate())
    expiry_dt = _parse_date_safe(expiry_date_str, None)
    capacity = int(capacity_str) if capacity_str.isdigit() and int(capacity_str) > 0 else None
    if license_type == HigherEducationLicense.LicenseType.INITIAL:
        capacity = None  # Initial license never grants student admission capacity

    with transaction.atomic():
        lic = HigherEducationLicense.objects.create(
            license_type=license_type,
            license_number=license_number,
            institution=institution,
            college=college,
            entity_type=entity_type,
            entity_name=entity_name,
            issue_date=issue_dt,
            expiry_date=expiry_dt,
            approved_seat_capacity=capacity,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            license_document_file=doc_file,
            is_verified_electronic=is_oversight,
            issued_by=request.user if is_oversight else None,
            archived_by=request.user,
            notes=notes,
        )
        verify_path = reverse('institutions:license_public_verify', args=[lic.verification_uuid])
        lic.generate_qr_code(request.build_absolute_uri(verify_path))
        if lic.qr_code_image:
            lic.save(update_fields=['qr_code_image'])
        _save_license_to_my_library(lic, actor=request.user)

        record_audit_log(
            user=request.user,
            action='HIGHER_ED_LICENSE_ARCHIVED',
            target_model='HigherEducationLicense',
            target_id=lic.pk,
            details=(
                f"أرشفة شهادة ترخيص ({lic.get_license_type_display()}) برقم ({lic.license_number}) "
                f"لـ «{lic.entity_name}» — جامعة ({institution.name})."
            ),
            request=request,
        )

    messages.success(
        request,
        f"تم حفظ شهادة الترخيص ({lic.license_number}) في خزنة شهادات تراخيص التعليم العالي بنجاح."
    )
    return redirect('institutions:licenses_vault')


@login_required
def license_verify_electronic(request, pk):
    """
    Allows Ministry of Higher Education / CAQA Licensing Officers to verify a manually
    archived paper license and mark it electronically verified.
    """
    if not can_verify_legacy_license(request.user):
        return HttpResponseForbidden("غير مصرح لك: توثيق التراخيص الورقية المؤرشفة مخصص لوزارة التعليم العالي وأمانة مجلس الاعتماد فقط.")

    lic = get_object_or_404(HigherEducationLicense.objects.select_related('institution'), pk=pk)
    if request.method == 'POST':
        lic.is_verified_electronic = True
        lic.issued_by = request.user
        lic.save(update_fields=['is_verified_electronic', 'issued_by', 'updated_at'])

        record_audit_log(
            user=request.user,
            action='HIGHER_ED_LICENSE_VERIFIED',
            target_model='HigherEducationLicense',
            target_id=lic.pk,
            details=f"توثيق ومطابقة شهادة الترخيص المؤرشفة رقم ({lic.license_number}) إلكترونياً.",
            request=request,
        )
        if lic.archived_by_id:
            send_notification(
                user=lic.archived_by,
                title=f"تم توثيق ومطابقة شهادة الترخيص رقم ({lic.license_number})",
                message=f"تمت مطابقة وتوثيق شهادة الترخيص ({lic.entity_name}) إلكترونياً في خزنة التراخيص المعتمدة.",
                url=reverse('institutions:licenses_vault'),
            )
        messages.success(request, f"تم توثيق شهادة الترخيص ({lic.license_number}) إلكترونياً بنجاح.")
    return redirect('institutions:licenses_vault')


@login_required
def license_certificate_print(request, pk):
    """Official Printable Higher Education License Certificate (Initial vs Final) with QR code."""
    lic = get_object_or_404(
        HigherEducationLicense.objects.select_related(
            'institution', 'college', 'department', 'program', 'opening_request', 'issued_by'
        ),
        pk=pk,
    )
    if not _can_view_single_license(request.user, lic):
        return HttpResponseForbidden("غير مصرح لك بعرض أو طباعة شهادة الترخيص الخاصة بمؤسسة أو كلية أخرى.")

    if not lic.qr_code_image:
        verify_path = reverse('institutions:license_public_verify', args=[lic.verification_uuid])
        lic.generate_qr_code(request.build_absolute_uri(verify_path))
        if lic.qr_code_image:
            lic.save(update_fields=['qr_code_image'])

    verify_url = request.build_absolute_uri(reverse('institutions:license_public_verify', args=[lic.verification_uuid]))
    minister_user = (
        lic.issued_by
        if (lic.issued_by and lic.issued_by.role == User.Roles.MINISTER)
        else User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
    )
    return render(request, 'institutions/licenses/certificate_print.html', {
        'lic': lic,
        'verify_url': verify_url,
        'minister_user': minister_user,
    })


@login_required
def license_document_download(request, pk):
    """Secure RBAC & tenant-isolated file viewer/downloader for archived license document files."""
    lic = get_object_or_404(HigherEducationLicense, pk=pk)
    if not _can_view_single_license(request.user, lic):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على مرفق شهادة الترخيص هذه.")
    if not lic.license_document_file or not os.path.exists(lic.license_document_file.path):
        raise Http404("لا يوجد ملف مرفق لهذه الشهادة (شهادة إلكترونية قابلة للطباعة مباشرة).")
    return FileResponse(
        open(lic.license_document_file.path, 'rb'),
        as_attachment=(request.GET.get('download') == '1'),
        filename=os.path.basename(lic.license_document_file.path),
    )


def license_public_verify(request, verification_uuid):
    """
    Public QR Verification Endpoint (No Login Required):
    Confirms authenticity, type (Initial vs Final), status, seat capacity, and
    admissions legality of a Ministry of Higher Education License Certificate.
    """
    lic = get_object_or_404(
        HigherEducationLicense.objects.select_related('institution', 'college', 'opening_request'),
        verification_uuid=verification_uuid,
    )
    return render(request, 'institutions/licenses/verify_public.html', {
        'lic': lic,
    })


@login_required
def api_usable_licenses(request):
    """
    Centralized JSON Picker API for linking Initial/Final licenses in any portal workflow.
    Query params:
      - require_final=1 (default 1): returns ONLY ACTIVE FINAL licenses.
      - require_final=0: returns both INITIAL and FINAL active licenses.
      - entity_type=...: optional EntityScope filter.
    """
    if not can_access_licenses_vault(request.user):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    req_final = request.GET.get('require_final', '1') != '0'
    entity_type = request.GET.get('entity_type', '').strip()

    qs = get_scoped_licenses_queryset(request.user, only_usable_final=req_final)
    if not req_final:
        qs = qs.filter(status=HigherEducationLicense.LicenseStatus.ACTIVE)
    if entity_type in dict(HigherEducationLicense.EntityScope.choices):
        qs = qs.filter(entity_type=entity_type)

    data = [
        {
            'id': lic.id,
            'license_number': lic.license_number,
            'license_type': lic.license_type,
            'license_type_display': lic.get_license_type_display(),
            'entity_type': lic.entity_type,
            'entity_type_display': lic.get_entity_type_display(),
            'entity_name': lic.entity_name,
            'institution_id': lic.institution_id,
            'institution_name': lic.institution.name,
            'issue_date': lic.issue_date.isoformat() if lic.issue_date else '',
            'approved_seat_capacity': lic.approved_seat_capacity,
            'admissions_portal_code': lic.admissions_portal_code,
            'status': lic.status,
            'is_verified_electronic': lic.is_verified_electronic,
            'is_usable_for_academic_operations': lic.is_usable_for_academic_operations,
        }
        for lic in qs[:200]
    ]
    return JsonResponse({'licenses': data})
