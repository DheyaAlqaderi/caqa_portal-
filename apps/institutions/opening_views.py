"""
Phase 2: Independent 6-Stage Opening & Licensing Readiness Cycle Views
(دورة طلب افتتاح كلية / قسم علمي / برنامج بكالوريوس / برنامج دراسات عليا).

Stakeholders & Strict RBAC:
  - Stage 1: University (UNIVERSITY_PRESIDENT, INSTITUTION_OFFICER, COLLEGE_DEAN, COLLEGE_QUALITY_OFFICER)
  - Stage 2: H.E. Minister of Higher Education (MINISTER) — Preliminary Screening (Reject / Refer to CAQA)
  - Stage 3: CAQA Secretariat (COUNCIL_SECRETARY_GENERAL, COUNCIL_SECRETARY, DG_ACCREDITATION, DG_FINANCE_ADMIN) — Fees & Desk Review
  - Stage 4: Technical Committee (Assigned EXTERNAL_REVIEWER / SURVEILLANCE_AUDITOR) — Field Readiness Site Visit
  - Stage 5: CAQA Secretariat Memo -> Council Chairman / Board (COUNCIL_CHAIRMAN) — Technical Recommendation
  - Stage 6: H.E. Minister of Higher Education (MINISTER) — Ministerial Opening License Decree + Seat Capacity + Licensed Registry
"""
import os
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from apps.decisions.models import (
    CouncilAgendaItem,
    CouncilBallot,
    CouncilMeeting,
    CouncilMeetingAttendance,
    SovereignTransaction,
)
from apps.decisions.phase3_views import _dedupe_users, get_chairman_users
from apps.institutions.models import (
    AcademicProgram,
    College,
    Department,
    Institution,
    OpeningIndicatorResponse,
    OpeningRequest,
)
from apps.institutions.opening_seed import (
    ensure_opening_standards_seeded,
    get_indicators_for_entity_type,
)


UNIVERSITY_OPENING_ROLES = (
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_DEAN,
    User.Roles.COLLEGE_QUALITY_OFFICER,
)

SECRETARIAT_OPENING_ROLES = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_FINANCE_ADMIN,
    User.Roles.ADMIN,
)

TECHNICAL_SECRETARIAT_OPENING_ROLES = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.ADMIN,
)

FINANCE_OPENING_ROLES = (
    User.Roles.DG_FINANCE_ADMIN,
)

DESK_REVIEW_OPENING_ROLES = (
    User.Roles.DG_ACCREDITATION,
)

COMMITTEE_ASSIGN_OPENING_ROLES = (
    User.Roles.DG_EVALUATION,
)

CENTRAL_SECRETARIAT_HUB_ROLES = (
    User.Roles.COUNCIL_SECRETARY,
)

SECGEN_OPENING_ROLES = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
)

CONDITION_VERIFY_ROLES = (
    User.Roles.DG_ACCREDITATION,
)


ALLOWED_OPENING_UPLOAD_EXTENSIONS = {
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'png', 'jpg', 'jpeg', 'zip'
}
FORBIDDEN_OPENING_UPLOAD_EXTENSIONS = {
    'exe', 'bat', 'sh', 'cmd', 'js', 'php', 'py', 'vbs', 'msi', 'scr', 'html', 'htm', 'svg'
}


def _validate_opening_upload(uploaded_file):
    """Strict file extension security guard for all Opening Cycle uploads."""
    if not uploaded_file:
        return True, None
    ext = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
    if ext in FORBIDDEN_OPENING_UPLOAD_EXTENSIONS or ext not in ALLOWED_OPENING_UPLOAD_EXTENSIONS:
        return (
            False,
            f"الملف ({uploaded_file.name}) بصيغة غير مسموحة أمنياً (.{ext or 'بدون امتداد'}). "
            "الصيغ المسموحة: PDF, Word, Excel, PowerPoint, صور (PNG/JPG), ZIP.",
        )
    return True, None


def _get_user_college_ids(user):
    """Returns set of college IDs assigned to a COLLEGE_DEAN or COLLEGE_QUALITY_OFFICER."""
    col_ids = set()
    if not (user and user.is_authenticated):
        return col_ids
    if user.college_id:
        col_ids.add(user.college_id)
    if user.role == User.Roles.COLLEGE_DEAN:
        col_ids.update(College.objects.filter(dean_user=user).values_list('id', flat=True))
    elif user.role == User.Roles.COLLEGE_QUALITY_OFFICER:
        col_ids.update(College.objects.filter(quality_officer_user=user).values_list('id', flat=True))
    return col_ids


def _is_university_actor(user):
    return bool(user and user.is_authenticated and user.role in UNIVERSITY_OPENING_ROLES and user.institution_id)


def _can_university_user_access_opening(user, opening_req):
    """
    Strict University & College Multi-Tenant Isolation:
      - UNIVERSITY_PRESIDENT / INSTITUTION_OFFICER: any opening request of their institution.
      - COLLEGE_DEAN / COLLEGE_QUALITY_OFFICER: ONLY opening requests of their own college
        (or requests they themselves submitted) within their own institution.
    """
    if not _is_university_actor(user) or user.institution_id != opening_req.institution_id:
        return False
    if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
        col_ids = _get_user_college_ids(user)
        if opening_req.target_college_id:
            return opening_req.target_college_id in col_ids
        return opening_req.submitted_by_id == user.id
    return True


def _is_desk_review_actor(user):
    """Strict Separation of Powers: Academic desk review exclusively by DG Accreditation."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in DESK_REVIEW_OPENING_ROLES))


def _is_committee_assigner_actor(user):
    """Strict Separation of Powers: Site visit technical committee formed exclusively by DG Evaluation."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in COMMITTEE_ASSIGN_OPENING_ROLES))


def _is_central_secretariat_hub(user):
    """Central Secretariat Hub (COUNCIL_SECRETARY) acts exclusively as the central intermediary & dossier compiler."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in CENTRAL_SECRETARIAT_HUB_ROLES))


def _is_secgen_actor(user):
    """Secretary-General exclusively reviews Secretariat dossier before elevating to Council Board."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in SECGEN_OPENING_ROLES))


def _is_condition_verifier_actor(user):
    """Technical verification of Conditional Readiness fulfillment exclusively by DG Accreditation."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in CONDITION_VERIFY_ROLES))


def _is_supreme_council_actor(user):
    """Strictly SUPREME_COUNCIL_HE (no ADMIN override on sovereign decisions)."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.SUPREME_COUNCIL_HE))


def _is_admissions_director_actor(user):
    """Strictly MOHE_ADMISSIONS_DIRECTOR."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.MOHE_ADMISSIONS_DIRECTOR))


def _is_minister_actor(user):
    """Strictly H.E. Minister of Higher Education (MINISTER)."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.MINISTER))


def _is_mohe_screener_actor(user):
    """Stage 2 (A): Strictly Ministry Educational Sector / Private Higher Ed Directorate (MOHE_EDUCATIONAL_SECTOR)."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.MOHE_EDUCATIONAL_SECTOR))


def _is_dean_for_opening(user, opening_req):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user.role == User.Roles.COLLEGE_DEAN and user.institution_id == opening_req.institution_id:
        if user.college_id and opening_req.target_college_id:
            return user.college_id == opening_req.target_college_id
        return True
    return False


def _is_president_for_opening(user, opening_req):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id == opening_req.institution_id


def _get_college_deans_for_opening(opening_req):
    deans = []
    if opening_req.target_college_id and opening_req.target_college.dean_user_id:
        deans.append(opening_req.target_college.dean_user)
    qs = User.objects.filter(
        institution=opening_req.institution,
        role=User.Roles.COLLEGE_DEAN,
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    )
    if opening_req.target_college_id:
        qs = qs.filter(Q(college=opening_req.target_college) | Q(college__isnull=True))
    deans.extend(list(qs))
    return _dedupe_users(deans)


def _get_university_presidents(institution):
    return list(
        User.objects.filter(
            institution=institution,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _is_secretariat_actor(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in SECRETARIAT_OPENING_ROLES))


def _is_technical_secretariat_actor(user):
    """XC-3: Separation of powers — excludes DG_FINANCE_ADMIN from academic desk review, committees, and technical memos."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in TECHNICAL_SECRETARIAT_OPENING_ROLES))


def _is_finance_opening_actor(user):
    """XC-3: Financial fee notices in Stage 3."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in FINANCE_OPENING_ROLES))


def _is_chairman_actor(user):
    """Strictly COUNCIL_CHAIRMAN (matching Council Chairman Hub)."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.COUNCIL_CHAIRMAN))


def _is_assigned_committee_member(user, opening_req):
    if not user or not user.is_authenticated:
        return False
    return opening_req.technical_committee.filter(pk=user.pk).exists()


def _can_view_opening_request(user, opening_req):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.role in [
        User.Roles.ADMIN,
        User.Roles.MINISTER,
        User.Roles.MOHE_EDUCATIONAL_SECTOR,
        User.Roles.SUPREME_COUNCIL_HE,
        User.Roles.MOHE_ADMISSIONS_DIRECTOR,
        User.Roles.PRIME_MINISTER,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.BOARD_MEMBER,
    ]:
        return True
    if _is_secretariat_actor(user):
        return True
    if _can_university_user_access_opening(user, opening_req):
        return True
    if _is_assigned_committee_member(user, opening_req):
        return True
    return False


def _get_active_users(roles):
    return list(
        User.objects.filter(
            role__in=roles,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _get_university_users(institution):
    return list(
        User.objects.filter(
            institution=institution,
            role__in=UNIVERSITY_OPENING_ROLES,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


# ==============================================================================
# DASHBOARD & LICENSED REGISTRY
# ==============================================================================

@login_required
def opening_requests_dashboard(request):
    """
    Independent Opening & Licensing Readiness Portal Dashboard.
    Role-scoped listing + Licensed Entities Registry (سجل البرامج والأقسام والكليات المرخصة).
    """
    ensure_opening_standards_seeded()
    user = request.user

    qs = OpeningRequest.objects.select_related(
        'institution', 'target_college', 'submitted_by', 'licensed_by'
    ).order_by('-created_at')

    if _is_university_actor(user) and not user.is_superuser:
        qs = qs.filter(institution_id=user.institution_id)
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            col_ids = _get_user_college_ids(user)
            if col_ids:
                qs = qs.filter(Q(target_college_id__in=col_ids) | Q(submitted_by=user)).distinct()
            else:
                qs = qs.filter(submitted_by=user)
    elif user.role in [User.Roles.EXTERNAL_REVIEWER, User.Roles.SURVEILLANCE_AUDITOR] and not user.is_superuser:
        qs = qs.filter(technical_committee=user)
    elif not (
        user.is_superuser
        or _is_minister_actor(user)
        or _is_secretariat_actor(user)
        or user.role in [
            User.Roles.MOHE_EDUCATIONAL_SECTOR,
            User.Roles.SUPREME_COUNCIL_HE,
            User.Roles.MOHE_ADMISSIONS_DIRECTOR,
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.BOARD_MEMBER,
            User.Roles.PRIME_MINISTER,
        ]
    ):
        return HttpResponseForbidden("غير مصرح لك بالوصول إلى بوابة طلبات افتتاح الكليات والأقسام والبرامج.")

    stage_filter = request.GET.get('stage', '').strip()
    entity_filter = request.GET.get('entity_type', '').strip()
    if stage_filter:
        qs = qs.filter(stage=stage_filter)
    if entity_filter:
        qs = qs.filter(entity_type=entity_filter)

    licensed_qs = OpeningRequest.objects.select_related('institution', 'target_college').filter(
        stage=OpeningRequest.Stage.STAGE_6_LICENSED
    ).order_by('-licensed_at')
    if _is_university_actor(user) and not user.is_superuser:
        licensed_qs = licensed_qs.filter(institution_id=user.institution_id)
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            col_ids = _get_user_college_ids(user)
            if col_ids:
                licensed_qs = licensed_qs.filter(Q(target_college_id__in=col_ids) | Q(submitted_by=user)).distinct()
            else:
                licensed_qs = licensed_qs.filter(submitted_by=user)

    can_create = _is_university_actor(user) or user.is_superuser or user.role == User.Roles.ADMIN
    can_open_new_college = (
        user.is_superuser
        or user.role in [User.Roles.ADMIN, User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER]
    )
    if _is_university_actor(user):
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            col_ids = _get_user_college_ids(user)
            user_colleges = College.objects.select_related('linked_license').filter(
                institution_id=user.institution_id, pk__in=col_ids
            ).order_by('name')
        else:
            user_colleges = College.objects.select_related('linked_license').filter(
                institution_id=user.institution_id
            ).order_by('name')
    elif user.is_superuser or user.role == User.Roles.ADMIN:
        user_colleges = College.objects.select_related('institution', 'linked_license').order_by('institution__name', 'name')
    else:
        user_colleges = College.objects.none()

    all_institutions = (
        Institution.objects.all().order_by('name')
        if (user.is_superuser or user.role == User.Roles.ADMIN) and not user.institution_id
        else Institution.objects.none()
    )
    allowed_entity_types = (
        OpeningRequest.EntityType.choices
        if can_open_new_college
        else [c for c in OpeningRequest.EntityType.choices if c[0] != OpeningRequest.EntityType.COLLEGE]
    )

    return render(request, 'institutions/opening/dashboard.html', {
        'requests_list': qs[:80],
        'licensed_list': licensed_qs[:50],
        'can_create': can_create,
        'can_open_new_college': can_open_new_college,
        'user_colleges': user_colleges,
        'all_institutions': all_institutions,
        'user_institution': user.institution,
        'user_is_private_inst': bool(
            user.institution_id and user.institution.institution_type != Institution.InstitutionType.PUBLIC_UNIVERSITY
        ),
        'entity_types': OpeningRequest.EntityType.choices,
        'allowed_entity_types': allowed_entity_types,
        'accreditation_scopes': OpeningRequest.AccreditationScope.choices,
        'sector_choices': OpeningRequest._meta.get_field('academic_sector').choices,
        'stage_choices': OpeningRequest.Stage.choices,
        'degree_levels': AcademicProgram.DegreeLevel.choices,
        'stage_filter': stage_filter,
        'entity_filter': entity_filter,
        'stats': {
            'total': qs.count(),
            'ministry_screening': qs.filter(stage__in=[
                OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING,
                OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE,
                OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION,
            ]).count(),
            'caqa_review': qs.filter(stage__in=[
                OpeningRequest.Stage.STAGE_3_FEES_PENDING,
                OpeningRequest.Stage.STAGE_3_FEE_VERIFICATION,
                OpeningRequest.Stage.STAGE_3_DESK_REVIEW,
                OpeningRequest.Stage.STAGE_3_DEFICIENCY,
                OpeningRequest.Stage.STAGE_4_SITE_VISIT,
                OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO,
                OpeningRequest.Stage.STAGE_5_SECGEN_REVIEW,
            ]).count(),
            'board_pending': qs.filter(stage__in=[
                OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
                OpeningRequest.Stage.STAGE_5_CONDITIONAL_FULFILLMENT,
                OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION,
            ]).count(),
            'ministry_final': qs.filter(stage__in=[
                OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL,
                OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE,
            ]).count(),
            'licensed': licensed_qs.count(),
        },
    })


# ==============================================================================
# STAGE 1: UNIVERSITY CREATES REQUEST + 4 CORE FILES + INDICATORS & EVIDENCES
# ==============================================================================

@login_required
def opening_request_create(request):
    """
    Stage 1 (Create): University initiates an Opening Request (Bachelor Program, Postgraduate Program,
    Department, or New College), uploads the 4 core documents, and auto-populates tailored
    OpeningReadinessIndicator rows matching the entity level.
    """
    if not (_is_university_actor(request.user) or request.user.is_superuser or request.user.role == User.Roles.ADMIN):
        return HttpResponseForbidden("غير مصرح لك: تقديم طلب افتتاح جديد مخصص للمؤسسات التعليمية (الجامعات) فقط.")

    ensure_opening_standards_seeded()

    if request.method == 'POST':
        inst = request.user.institution
        if not inst and (request.user.is_superuser or request.user.role == User.Roles.ADMIN):
            inst_id = request.POST.get('institution_id')
            inst = get_object_or_404(Institution, pk=inst_id) if inst_id else Institution.objects.first()
        if not inst:
            messages.error(request, "لا توجد مؤسسة تعليمية مرتبطة بحسابك.")
            return redirect('institutions:opening_dashboard')

        entity_type = request.POST.get('entity_type', '').strip()
        proposed_name = request.POST.get('proposed_name', '').strip()
        proposed_code = request.POST.get('proposed_code', '').strip()
        specialization = request.POST.get('specialization_field', '').strip()
        degree_level = request.POST.get('degree_level', '').strip()
        capacity_str = request.POST.get('proposed_capacity', '50').strip()
        academic_year = request.POST.get('academic_year', '2026/2027').strip()
        target_college_id = request.POST.get('target_college_id', '').strip()
        notes = request.POST.get('submission_notes', '').strip()
        founding_programs = request.POST.get('founding_programs_summary', '').strip()
        accreditation_scope = request.POST.get('accreditation_scope', '').strip()

        # Private institution Law No. 13/2005 financial & guarantee fields
        def _parse_dec(val):
            val = (val or '').strip()
            if not val:
                return None
            try:
                return Decimal(val)
            except InvalidOperation:
                return None

        declared_capital = _parse_dec(request.POST.get('declared_capital_amount'))
        bank_guarantee_amt = _parse_dec(request.POST.get('bank_guarantee_amount'))
        bank_guarantee_num = request.POST.get('bank_guarantee_number', '').strip()
        bank_guarantee_bank = request.POST.get('bank_guarantee_bank_name', '').strip()

        if entity_type not in dict(OpeningRequest.EntityType.choices) or not proposed_name:
            messages.error(request, "يرجى تحديد نوع الكيان واسم الكلية/القسم/البرنامج المقترح.")
            return redirect('institutions:opening_dashboard')

        # Strict RBAC: College-level roles CANNOT request opening a brand-new College
        if (
            not request.user.is_superuser
            and request.user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]
            and entity_type == OpeningRequest.EntityType.COLLEGE
        ):
            return HttpResponseForbidden(
                "غير مصرح لك: تقديم طلب افتتاح «كلية جديدة» مخصص لرئيس الجامعة أو عمادة الجودة المركزية بالجامعة فقط؛ "
                "صلاحيتك محصورة بالأقسام والبرامج التابعة لكليتك."
            )

        # Security validation for all uploaded core & private files
        upload_fields = [
            'bank_guarantee_file',
            'bylaws_statute_file',
            'premises_ownership_file',
            'university_council_decree_file',
            'feasibility_study_file',
            'curriculum_nars_file',
            'faculty_equipment_file',
        ]
        for ufield in upload_fields:
            f_ok, f_err = _validate_opening_upload(request.FILES.get(ufield))
            if not f_ok:
                messages.error(request, f_err)
                return redirect('institutions:opening_dashboard')

        # Law No. 13/2005 Art. 6 immediate check on Bank Guarantee >= 10% if amounts entered
        is_private_inst = (inst.institution_type != Institution.InstitutionType.PUBLIC_UNIVERSITY)
        if (
            is_private_inst
            and declared_capital is not None
            and bank_guarantee_amt is not None
            and declared_capital > 0
            and bank_guarantee_amt < (declared_capital * Decimal('0.10'))
        ):
            messages.error(
                request,
                "مخالفة المادة (6) من قانون 13/2005: لا يجوز أن تقل قيمة خطاب الضمان البنكي للتعليم الأهلي عن (10%) من رأس المال المصرح به."
            )
            return redirect('institutions:opening_dashboard')

        if accreditation_scope not in dict(OpeningRequest.AccreditationScope.choices):
            if entity_type == OpeningRequest.EntityType.COLLEGE:
                accreditation_scope = (
                    OpeningRequest.AccreditationScope.GENERAL_AND_SPECIAL
                    if founding_programs
                    else OpeningRequest.AccreditationScope.GENERAL_ACCREDITATION
                )
            else:
                accreditation_scope = OpeningRequest.AccreditationScope.SPECIAL_ACCREDITATION

        target_college = None
        if entity_type != OpeningRequest.EntityType.COLLEGE:
            if not request.user.is_superuser and request.user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
                user_col_ids = _get_user_college_ids(request.user)
                if target_college_id.isdigit():
                    if int(target_college_id) not in user_col_ids:
                        return HttpResponseForbidden(
                            "غير مصرح لك: لا يمكنك تقديم طلب افتتاح قسم أو برنامج لصالح كلية أخرى خارج نطاق كليتك."
                        )
                    target_college = College.objects.filter(pk=int(target_college_id), institution=inst).first()
                elif len(user_col_ids) == 1:
                    target_college = College.objects.filter(pk=next(iter(user_col_ids)), institution=inst).first()
            elif target_college_id.isdigit():
                target_college = College.objects.filter(pk=int(target_college_id), institution=inst).first()

            if not target_college:
                messages.error(
                    request,
                    "شرط إلزامي: عند طلب افتتاح قسم أكاديمي أو برنامج بكالوريوس/دراسات عليا يجب تحديد «الكلية الحاضنة» "
                    "التابعة للمؤسسة لضمان مرور الطلب عبر عميد الكلية والتسجيل التلقائي بعد الترخيص."
                )
                return redirect('institutions:opening_dashboard')

        # Prevent duplicate active OpeningRequest with identical name in same institution/college
        dup_exists = OpeningRequest.objects.filter(
            institution=inst,
            target_college=target_college,
            entity_type=entity_type,
            proposed_name__iexact=proposed_name,
        ).exclude(
            stage__in=[
                OpeningRequest.Stage.STAGE_2_MINISTRY_REJECTED,
                OpeningRequest.Stage.STAGE_6_DENIED,
            ]
        ).exists()
        if dup_exists:
            messages.error(
                request,
                f"يوجد طلب افتتاح نشط أو مرخص مسبقاً بنفس الاسم «{proposed_name}» ضمن نفس المؤسسة/الكلية."
            )
            return redirect('institutions:opening_dashboard')

        try:
            capacity = max(1, int(capacity_str))
        except ValueError:
            capacity = 50

        with transaction.atomic():
            seq = OpeningRequest.objects.count() + 1
            year_now = timezone.now().year
            req_num = f"OPEN-{year_now}-{seq:04d}"
            while OpeningRequest.objects.filter(request_number=req_num).exists():
                seq += 1
                req_num = f"OPEN-{year_now}-{seq:04d}"

            from apps.standards.models import AcademicSector
            academic_sector = request.POST.get('academic_sector', AcademicSector.GENERAL).strip()
            if academic_sector not in dict(AcademicSector.choices):
                academic_sector = AcademicSector.GENERAL

            opening_req = OpeningRequest.objects.create(
                request_number=req_num,
                institution=inst,
                target_college=target_college,
                entity_type=entity_type,
                accreditation_scope=accreditation_scope,
                academic_sector=academic_sector,
                proposed_name=proposed_name,
                proposed_code=proposed_code,
                specialization_field=specialization,
                degree_level=degree_level if entity_type in [OpeningRequest.EntityType.BACHELOR_PROGRAM, OpeningRequest.EntityType.POSTGRAD_PROGRAM] else '',
                proposed_capacity=capacity,
                academic_year=academic_year,
                founding_programs_summary=founding_programs,
                declared_capital_amount=declared_capital,
                bank_guarantee_amount=bank_guarantee_amt,
                bank_guarantee_number=bank_guarantee_num,
                bank_guarantee_bank_name=bank_guarantee_bank,
                bank_guarantee_file=request.FILES.get('bank_guarantee_file'),
                bylaws_statute_file=request.FILES.get('bylaws_statute_file'),
                premises_ownership_file=request.FILES.get('premises_ownership_file'),
                stage=OpeningRequest.Stage.STAGE_1_DRAFT,
                university_council_decree_file=request.FILES.get('university_council_decree_file'),
                feasibility_study_file=request.FILES.get('feasibility_study_file'),
                curriculum_nars_file=request.FILES.get('curriculum_nars_file'),
                faculty_equipment_file=request.FILES.get('faculty_equipment_file'),
                submission_notes=notes,
                submitted_by=request.user,
            )

            # Auto-populate exact tailored Readiness Indicators for (entity_type, academic_sector)
            indicators = get_indicators_for_entity_type(entity_type, academic_sector=academic_sector)
            for ind in indicators:
                OpeningIndicatorResponse.objects.create(
                    opening_request=opening_req,
                    indicator=ind,
                )

            record_audit_log(
                user=request.user,
                action='OPENING_REQUEST_CREATED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"إنشاء طلب افتتاح ({req_num}) — {proposed_name} ({opening_req.get_entity_type_display()}) بـ ({indicators.count()}) مؤشر جاهزية.",
                request=request,
            )

        messages.success(
            request,
            f"تم إنشاء مسودة طلب الافتتاح ({req_num}) وتوليد ({indicators.count()}) مؤشر جاهزية تخصصي. "
            f"يرجى استكمال المؤشرات والوثائق ثم رفعه لمسار التوقيع الداخلي (عميد الكلية ← رئيس الجامعة) قبل الإرسال لوزارة التعليم العالي."
        )
        return redirect('institutions:opening_detail', pk=opening_req.pk)

    return redirect('institutions:opening_dashboard')


@login_required
def opening_request_detail(request, pk):
    """
    Master 6-Stage Opening Request Detail & Interactive Workspace.
    """
    opening_req = get_object_or_404(
        OpeningRequest.objects.select_related(
            'institution', 'target_college', 'submitted_by',
            'dean_endorsed_by', 'president_endorsed_by',
            'ministry_screened_by', 'initial_licensed_by',
            'fee_verified_by', 'desk_reviewed_by', 'field_report_submitted_by',
            'secretariat_memo_by', 'secgen_endorsed_by', 'board_decided_by',
            'docketed_meeting', 'docketed_agenda_item', 'docketed_ballot',
            'conditions_verified_by', 'supreme_council_decided_by',
            'licensed_by', 'admissions_activated_by', 'license_status_updated_by',
        ).prefetch_related('technical_committee', 'committee_coi_declared_by'),
        pk=pk,
    )
    if not _can_view_opening_request(request.user, opening_req):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على ملف طلب الافتتاح هذا.")

    responses = list(
        opening_req.indicator_responses.select_related('indicator__standard').all()
    )
    # Group indicator responses by Standard for clean UI
    grouped_standards = []
    std_buckets = {}
    for resp in responses:
        std = resp.indicator.standard
        if std.pk not in std_buckets:
            bucket = {'standard': std, 'responses': []}
            std_buckets[std.pk] = bucket
            grouped_standards.append(bucket)
        std_buckets[std.pk]['responses'].append(resp)

    available_experts = User.objects.filter(
        role__in=[User.Roles.EXTERNAL_REVIEWER, User.Roles.SURVEILLANCE_AUDITOR],
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).order_by('first_name', 'username')

    stages_meta = [
        {'num': 1, 'title': 'إعداد الطلب والتدرج الداخلي (الجودة ← العميد ← الرئيس)', 'actor': 'الجامعة'},
        {'num': 2, 'title': 'الفحص المبدئي والترخيص الأولي ومهلة التجهيز', 'actor': 'وزارة التعليم العالي'},
        {'num': 3, 'title': 'الرسوم والإبراء المالي والفحص المكتبي', 'actor': 'سكرتارية الأمانة والمجلس'},
        {'num': 4, 'title': 'زيارة الجاهزية الميدانية وحساب السعة', 'actor': 'اللجنة الفنية'},
        {'num': 5, 'title': 'التقييم النهائي وتوصية مجلس الإدارة', 'actor': 'الأمانة ومجلس الإدارة'},
        {'num': 6, 'title': 'المجلس الأعلى والترخيص النهائي والتنسيق الموحد', 'actor': 'الوزير والمجلس الأعلى'},
    ]

    today = timezone.now().date()
    issued_initial_license = opening_req.issued_licenses.filter(license_type='INITIAL').first()
    issued_final_license = opening_req.issued_licenses.filter(license_type='FINAL').first()
    return render(request, 'institutions/opening/detail.html', {
        'req': opening_req,
        'issued_initial_license': issued_initial_license,
        'issued_final_license': issued_final_license,
        'grouped_standards': grouped_standards,
        'total_indicators': len(responses),
        'evidences_uploaded_count': sum(1 for r in responses if r.evidence_file),
        'stages_meta': stages_meta,
        'available_experts': available_experts,
        'is_university': _can_university_user_access_opening(request.user, opening_req),
        'is_dean_signer': _is_dean_for_opening(request.user, opening_req),
        'is_president_signer': _is_president_for_opening(request.user, opening_req),
        'is_mohe_screener': _is_mohe_screener_actor(request.user),
        'is_minister': _is_minister_actor(request.user),
        'is_secretariat': _is_secretariat_actor(request.user),
        'is_finance_actor': _is_finance_opening_actor(request.user),
        'is_desk_reviewer': _is_desk_review_actor(request.user),
        'is_committee_assigner': _is_committee_assigner_actor(request.user),
        'is_central_secretariat': _is_central_secretariat_hub(request.user),
        'is_secgen': _is_secgen_actor(request.user),
        'is_condition_verifier': _is_condition_verifier_actor(request.user),
        'is_supreme_council': _is_supreme_council_actor(request.user),
        'is_admissions_director': _is_admissions_director_actor(request.user),
        'is_chairman': _is_chairman_actor(request.user),
        'is_committee_member': _is_assigned_committee_member(request.user, opening_req),
        'user_signed_coi': opening_req.committee_coi_declared_by.filter(pk=request.user.pk).exists(),
        'eligible_board_members': User.objects.filter(
            role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        ).order_by('role', 'first_name'),
        'board_rec_choices': OpeningRequest.BoardRecommendation.choices,
        'license_status_choices': OpeningRequest.LicenseStatus.choices,
        'desk_check_choices': OpeningIndicatorResponse.DeskCheck.choices,
        'committee_check_choices': OpeningIndicatorResponse.CommitteeCheck.choices,
        'today_date': today,
        'default_initial_expiry': today + timedelta(days=365),
    })


@login_required
def opening_save_indicators_and_submit(request, pk):
    """
    Stage 1 (Save/Submit with University Sign-Off Chain), Stage 2c Preparation Updates,
    & Stage 3 Deficiency Resubmission:
      - In STAGE_1_DRAFT: saves indicator responses, evidences, 4 core docs & Law 13/2005 private docs.
        On submit:
          * UNIVERSITY_PRESIDENT -> signs directly & dispatches to Ministry Educational Sector (STAGE_2_MINISTRY_SCREENING)
          * Multi-college Dept/Program (non-Dean) -> routes to College Dean (STAGE_1_PENDING_DEAN)
          * Single-college / College / Dean submitting -> routes to University President (STAGE_1_PENDING_PRESIDENT)
      - In STAGE_2_INITIAL_LICENSED_PREPARATION: saves preparation updates/evidences (submission handled via opening_submit_preparation or submit_action='submit').
      - In STAGE_3_DEFICIENCY: resubmits back to STAGE_3_DESK_REVIEW.
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution', 'target_college'), pk=pk)
    if not (_can_university_user_access_opening(request.user, opening_req) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك بتعديل أو إرسال طلب الافتتاح هذا.")

    editable_stages = [
        OpeningRequest.Stage.STAGE_1_DRAFT,
        OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION,
        OpeningRequest.Stage.STAGE_3_DEFICIENCY,
    ]
    if opening_req.stage not in editable_stages:
        messages.warning(request, "لا يمكن تعديل مؤشرات الطلب في المرحلة الحالية.")
        return redirect('institutions:opening_detail', pk=opening_req.pk)

    if request.method == 'POST':
        action = request.POST.get('submit_action', 'save').strip()

        # Strict security validation on ALL uploaded files (core docs + indicator evidences)
        core_upload_fields = [
            'university_council_decree_file',
            'feasibility_study_file',
            'curriculum_nars_file',
            'faculty_equipment_file',
            'bank_guarantee_file',
            'bylaws_statute_file',
            'premises_ownership_file',
        ]
        for fname in core_upload_fields:
            f_ok, f_err = _validate_opening_upload(request.FILES.get(fname))
            if not f_ok:
                messages.error(request, f_err)
                return redirect('institutions:opening_detail', pk=opening_req.pk)
        for resp in opening_req.indicator_responses.all():
            f_ok, f_err = _validate_opening_upload(request.FILES.get(f'ev_file_{resp.pk}'))
            if not f_ok:
                messages.error(request, f_err)
                return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            # Optional updates to core + private Law 13/2005 files
            for fname in core_upload_fields:
                if request.FILES.get(fname):
                    setattr(opening_req, fname, request.FILES[fname])

            # Optional updates to private institution fields & founding programs
            for tfield in ('bank_guarantee_number', 'bank_guarantee_bank_name', 'founding_programs_summary'):
                if tfield in request.POST:
                    val = request.POST.get(tfield, '').strip()
                    if val:
                        setattr(opening_req, tfield, val)
            for dfield in ('declared_capital_amount', 'bank_guarantee_amount'):
                raw_d = request.POST.get(dfield, '').strip()
                if raw_d:
                    try:
                        setattr(opening_req, dfield, Decimal(raw_d))
                    except InvalidOperation:
                        pass

            for resp in opening_req.indicator_responses.all():
                txt = request.POST.get(f'resp_{resp.pk}', '').strip()
                ev_t = request.POST.get(f'ev_title_{resp.pk}', '').strip()
                ev_f = request.FILES.get(f'ev_file_{resp.pk}')
                changed = False
                if txt:
                    resp.university_response = txt
                    changed = True
                if ev_t:
                    resp.evidence_title = ev_t
                    changed = True
                if ev_f:
                    resp.evidence_file = ev_f
                    changed = True
                if changed:
                    resp.save()

            if action == 'submit':
                if opening_req.stage == OpeningRequest.Stage.STAGE_3_DEFICIENCY:
                    opening_req.stage = OpeningRequest.Stage.STAGE_3_DESK_REVIEW
                    opening_req.save()
                    for sec in _dedupe_users(_get_active_users([
                        User.Roles.COUNCIL_SECRETARY,
                        User.Roles.COUNCIL_SECRETARY_GENERAL,
                        User.Roles.DG_ACCREDITATION,
                    ])):
                        send_notification(
                            user=sec,
                            title=f"استكمال نواقص طلب افتتاح ({opening_req.request_number}) — {opening_req.institution.name}",
                            message=f"استكملت جامعة ({opening_req.institution.name}) نواقص الفحص المكتبي لطلب افتتاح ({opening_req.proposed_name}).",
                            url=f"/institutions/opening/{opening_req.pk}/",
                        )
                    messages.success(request, "تم إرسال النواقص المستكملة والشواهد المحدثة إلى سكرتارية الأمانة العامة لإعادة الفحص المكتبي.")

                elif opening_req.stage == OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION:
                    opening_req.preparation_completion_notes = (
                        request.POST.get('preparation_completion_notes', '').strip()
                        or opening_req.preparation_completion_notes
                        or "تم استكمال كافة التجهيزات الميدانية والمؤشرات والشواهد بناءً على الترخيص الأولي."
                    )
                    opening_req.preparation_submitted_at = timezone.now()
                    opening_req.stage = OpeningRequest.Stage.STAGE_3_FEES_PENDING
                    opening_req.save()
                    for sec in _dedupe_users(_get_active_users([
                        User.Roles.COUNCIL_SECRETARY,
                        User.Roles.COUNCIL_SECRETARY_GENERAL,
                        User.Roles.DG_ACCREDITATION,
                    ])):
                        send_notification(
                            user=sec,
                            title=f"طلب تقييم الجاهزية والاعتماد بعد الترخيص الأولي ({opening_req.request_number}) — {opening_req.institution.name}",
                            message=(
                                f"أنهت جامعة ({opening_req.institution.name}) التجهيزات الميدانية بموجب الترخيص الأولي رقم "
                                f"({opening_req.initial_license_number}) وتقدمت بطلب تقييم الجاهزية والاعتماد العام/الخاص للترخيص النهائي."
                            ),
                            url=f"/institutions/opening/{opening_req.pk}/",
                        )
                    messages.success(request, "تم إرسال ملف استكمال التجهيزات وطلب الاعتماد العام/الخاص إلى سكرتارية الأمانة العامة بمجلس الاعتماد.")

                else:  # STAGE_1_DRAFT -> Internal University Sign-Off Chain
                    # Mandatory core documents gate before official dispatch from DRAFT
                    if not opening_req.university_council_decree_file or not opening_req.feasibility_study_file:
                        opening_req.save()
                        messages.error(
                            request,
                            "شرط إلزامي قبل الإرسال الرسمي: يجب إرفاق (قرار مجلس الجامعة بالموافقة) و(دراسة الجدوى وسوق العمل) على الأقل."
                        )
                        return redirect('institutions:opening_detail', pk=opening_req.pk)

                    # Mandatory founding programs summary for brand-new Colleges (COL-4)
                    if opening_req.entity_type == OpeningRequest.EntityType.COLLEGE and not (opening_req.founding_programs_summary or '').strip():
                        opening_req.save()
                        messages.error(
                            request,
                            "شرط إلزامي (المعيار COL-4): عند طلب افتتاح كلية جديدة يجب ذكر الأقسام/البرامج التأسيسية المقترحة (برنامجين أو قسمين على الأقل)."
                        )
                        return redirect('institutions:opening_detail', pk=opening_req.pk)

                    # Law No. 13/2005 Art. 6 STRICT Private Institution gate (cannot leave blank!)
                    if opening_req.is_private_institution:
                        if (
                            not opening_req.declared_capital_amount
                            or opening_req.declared_capital_amount <= 0
                            or opening_req.bank_guarantee_amount is None
                            or opening_req.bank_guarantee_amount < (opening_req.declared_capital_amount * Decimal('0.10'))
                        ):
                            opening_req.save()
                            messages.error(
                                request,
                                "شرط قانوني إلزامي (المادة 6 — قانون 13/2005 للتعليم الأهلي): يجب إدخال رأس المال المصرح به "
                                "وخطاب ضمان بنكي لا تقل قيمته عن (10%) من رأس المال قبل الإرسال الرسمي."
                            )
                            return redirect('institutions:opening_detail', pk=opening_req.pk)
                        if not opening_req.bank_guarantee_file:
                            opening_req.save()
                            messages.error(
                                request,
                                "شرط قانوني إلزامي (المادة 6 — قانون 13/2005): يجب إرفاق نسخة ملف خطاب الضمان البنكي (10%) قبل الإرسال الرسمي."
                            )
                            return redirect('institutions:opening_detail', pk=opening_req.pk)

                    opening_req.submitted_by = request.user
                    if request.user.role == User.Roles.UNIVERSITY_PRESIDENT:
                        opening_req.president_endorsed = True
                        opening_req.president_endorsed_by = request.user
                        opening_req.president_endorsed_at = timezone.now()
                        opening_req.submitted_at = timezone.now()
                        opening_req.stage = OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING
                        opening_req.save()
                        for m_user in _dedupe_users(_get_active_users([User.Roles.MOHE_EDUCATIONAL_SECTOR, User.Roles.MINISTER])):
                            send_notification(
                                user=m_user,
                                title=f"وصول طلب افتتاح معتمد من رئيس الجامعة ({opening_req.request_number}) — {opening_req.institution.name}",
                                message=(
                                    f"قدّمت جامعة ({opening_req.institution.name}) بتوقيع رئيس الجامعة طلب افتتاح "
                                    f"({opening_req.get_entity_type_display()}): «{opening_req.proposed_name}» للفحص المبدئي."
                                ),
                                url=f"/institutions/opening/{opening_req.pk}/",
                            )
                        messages.success(request, f"تم اعتماد طلب الافتتاح ({opening_req.request_number}) بتوقيع رئيس الجامعة وإرساله رسمياً لوزارة التعليم العالي.")

                    elif opening_req.requires_dean_approval and request.user.role != User.Roles.COLLEGE_DEAN:
                        opening_req.stage = OpeningRequest.Stage.STAGE_1_PENDING_DEAN
                        opening_req.save()
                        for dean in _get_college_deans_for_opening(opening_req):
                            send_notification(
                                user=dean,
                                title=f"طلب افتتاح بانتظار توقيع عميد الكلية ({opening_req.request_number})",
                                message=(
                                    f"أعدّ مسؤول/عميد الجودة ملف طلب افتتاح «{opening_req.proposed_name}» "
                                    f"بكلية ({opening_req.target_college.name}) وبانتظار مراجعتك وتوقيعك لرفعه لرئيس الجامعة."
                                ),
                                url=f"/institutions/opening/{opening_req.pk}/",
                            )
                        messages.success(request, "تم إرسال ملف طلب الافتتاح بنجاح إلى عميد الكلية للمراجعة والتوقيع قبل رفعه لرئيس الجامعة.")

                    else:
                        if request.user.role == User.Roles.COLLEGE_DEAN:
                            opening_req.dean_endorsed = True
                            opening_req.dean_endorsed_by = request.user
                            opening_req.dean_endorsed_at = timezone.now()
                        opening_req.stage = OpeningRequest.Stage.STAGE_1_PENDING_PRESIDENT
                        opening_req.save()
                        for pres in _get_university_presidents(opening_req.institution):
                            send_notification(
                                user=pres,
                                title=f"طلب افتتاح بانتظار توقيع واعتماد رئيس الجامعة ({opening_req.request_number})",
                                message=(
                                    f"طلب افتتاح «{opening_req.proposed_name}» ({opening_req.get_entity_type_display()}) "
                                    f"جاهز لاعتمادك وتوقيعك الرئاسي لرفعه رسمياً إلى وزارة التعليم العالي."
                                ),
                                url=f"/institutions/opening/{opening_req.pk}/",
                            )
                        messages.success(request, "تم إرسال ملف طلب الافتتاح إلى رئيس الجامعة للاعتماد والتوقيع الرسمي قبل رفعه للوزارة.")
            else:
                opening_req.save()
                messages.info(request, "تم حفظ بيانات ومؤشرات الجاهزية والشواهد بنجاح.")

            record_audit_log(
                user=request.user,
                action='OPENING_REQUEST_SUBMITTED' if action == 'submit' else 'OPENING_INDICATORS_SAVED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"تحديث/إرسال طلب الافتتاح ({opening_req.request_number}) — المرحلة الحالية: {opening_req.get_stage_display()}",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_dean_endorse(request, pk):
    """
    Stage 1 (B): College Dean reviews & signs opening request -> forwards to University President (STAGE_1_PENDING_PRESIDENT)
    OR returns to draft (STAGE_1_DRAFT). Strictly gated to COLLEGE_DEAN of that institution/college.
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution', 'target_college'), pk=pk)
    if not _is_dean_for_opening(request.user, opening_req):
        return HttpResponseForbidden("غير مصرح لك: توقيع وإحالة طلب الافتتاح في هذه المرحلة مخصص حصراً لعميد الكلية المعنية.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_1_PENDING_DEAN:
        return HttpResponseForbidden("الطلب ليس في مرحلة انتظار توقيع عميد الكلية حالياً.")

    if request.method == 'POST':
        decision = request.POST.get('dean_decision', 'ENDORSE').strip()
        decree_ref = request.POST.get('dean_decree_ref', '').strip()
        notes = request.POST.get('dean_notes', '').strip()

        with transaction.atomic():
            opening_req.dean_decree_ref = decree_ref
            opening_req.dean_notes = notes
            if decision == 'RETURN':
                opening_req.dean_endorsed = False
                opening_req.stage = OpeningRequest.Stage.STAGE_1_DRAFT
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    if u.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.COLLEGE_QUALITY_OFFICER]:
                        send_notification(
                            user=u,
                            title=f"إعادة طلب الافتتاح من عميد الكلية للتعديل ({opening_req.request_number})",
                            message=f"أعاد عميد الكلية ملف «{opening_req.proposed_name}» للتعديل. الملاحظات: {notes or 'يرجى استكمال النواقص.'}",
                            url=f"/institutions/opening/{opening_req.pk}/",
                        )
                messages.warning(request, "تمت إعادة ملف طلب الافتتاح إلى مسؤول/عميد الجودة للتعديل.")
            else:
                opening_req.dean_endorsed = True
                opening_req.dean_endorsed_by = request.user
                opening_req.dean_endorsed_at = timezone.now()
                opening_req.stage = OpeningRequest.Stage.STAGE_1_PENDING_PRESIDENT
                opening_req.save()
                for pres in _get_university_presidents(opening_req.institution):
                    send_notification(
                        user=pres,
                        title=f"طلب افتتاح موقّع من عميد الكلية بانتظار اعتماد رئيس الجامعة ({opening_req.request_number})",
                        message=(
                            f"وقّع عميد الكلية على طلب افتتاح «{opening_req.proposed_name}» "
                            f"(مرجع مجلس الكلية: {decree_ref or 'معتمد'}) ورفعه لاعتمادك النهائي وإرساله للوزارة."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(request, "تم توقيع عميد الكلية بنجاح ورفع ملف طلب الافتتاح إلى رئيس الجامعة.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE1_DEAN_{decision}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"قرار عميد الكلية على طلب الافتتاح ({opening_req.request_number}): {decision}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_president_endorse(request, pk):
    """
    Stage 1 (C): University President signs & officially submits opening request to Ministry of Higher Education
    (MOHE_EDUCATIONAL_SECTOR) OR returns to draft. Strictly gated to UNIVERSITY_PRESIDENT of that institution.
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution', 'target_college'), pk=pk)
    if not _is_president_for_opening(request.user, opening_req):
        return HttpResponseForbidden("غير مصرح لك: الاعتماد الرئاسي والإرسال الرسمي لوزارة التعليم العالي مخصص حصراً لرئيس الجامعة.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_1_PENDING_PRESIDENT:
        return HttpResponseForbidden("الطلب ليس في مرحلة انتظار اعتماد وتوقيع رئيس الجامعة حالياً.")
    if opening_req.requires_dean_approval and not opening_req.dean_endorsed:
        return HttpResponseForbidden("حظر إجرائي: يجب استيفاء توقيع عميد الكلية المعنية أولاً قبل اعتماد رئيس الجامعة.")

    if request.method == 'POST':
        decision = request.POST.get('president_decision', 'ENDORSE_AND_SUBMIT').strip()
        decree_ref = request.POST.get('president_decree_ref', '').strip()
        notes = request.POST.get('president_notes', '').strip()

        with transaction.atomic():
            opening_req.president_decree_ref = decree_ref
            opening_req.president_notes = notes
            if decision == 'RETURN':
                opening_req.president_endorsed = False
                opening_req.stage = OpeningRequest.Stage.STAGE_1_DRAFT
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    if u.role != User.Roles.UNIVERSITY_PRESIDENT:
                        send_notification(
                            user=u,
                            title=f"إعادة طلب الافتتاح من رئيس الجامعة للتعديل ({opening_req.request_number})",
                            message=f"أعاد رئيس الجامعة طلب افتتاح «{opening_req.proposed_name}» للاستكمال. الملاحظات: {notes or 'يرجى المراجعة.'}",
                            url=f"/institutions/opening/{opening_req.pk}/",
                        )
                messages.warning(request, "تمت إعادة طلب الافتتاح إلى مسودة الجامعة للتعديل والاستكمال.")
            else:
                opening_req.president_endorsed = True
                opening_req.president_endorsed_by = request.user
                opening_req.president_endorsed_at = timezone.now()
                opening_req.submitted_at = timezone.now()
                opening_req.stage = OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING
                opening_req.save()

                for m_user in _dedupe_users(_get_active_users([User.Roles.MOHE_EDUCATIONAL_SECTOR, User.Roles.MINISTER])):
                    send_notification(
                        user=m_user,
                        title=f"وصول طلب افتتاح رسمي جديد ({opening_req.request_number}) — {opening_req.institution.name}",
                        message=(
                            f"رفعت جامعة ({opening_req.institution.name}) بتوقيع رئيس الجامعة (قرار: {decree_ref or 'معتمد'}) "
                            f"طلب افتتاح ({opening_req.get_entity_type_display()}): «{opening_req.proposed_name}» "
                            f"للفحص المبدئي ومراجعة الجدوى والضمان البنكي بقطاع الشؤون التعليمية."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(
                    request,
                    f"تم اعتماد وتوقيع رئيس الجامعة على طلب الافتتاح ({opening_req.request_number}) وإرساله رسمياً إلى قطاع الشؤون التعليمية بوزارة التعليم العالي."
                )

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE1_PRESIDENT_{decision}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"قرار رئيس الجامعة على طلب الافتتاح ({opening_req.request_number}): {decision}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 2: MINISTRY PRELIMINARY SCREENING -> INITIAL (PROVISIONAL) LICENSE -> PREPARATION
# ==============================================================================

@login_required
def opening_ministry_screen(request, pk):
    """
    Stage 2 (A): Ministry Educational Sector / Private Higher Education Directorate (MOHE_EDUCATIONAL_SECTOR)
    verifies market saturation, national plan alignment, legal standing, and (for private institutions)
    the mandatory 10% Bank Guarantee & Bylaws per Law No. 13/2005 Art. 6:
      - REJECT -> STAGE_2_MINISTRY_REJECTED
      - RECOMMEND_INITIAL_LICENSE -> STAGE_2_PENDING_INITIAL_LICENSE (elevated to H.E. Minister to issue Initial License)
    """
    if not _is_mohe_screener_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: الفحص المبدئي لطلبات الافتتاح مخصص حصراً لقطاع الشؤون التعليمية/التعليم الأهلي بوزارة التعليم العالي."
        )

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING:
        return HttpResponseForbidden("لا يمكن تنفيذ الفحص المبدئي للوزارة إلا على الطلبات في المرحلة الثانية (STAGE_2_MINISTRY_SCREENING).")

    if request.method == 'POST':
        decision = request.POST.get('ministry_decision', '').strip()
        notes = request.POST.get('ministry_screening_notes', '').strip()
        bank_verified = ('bank_guarantee_verified' in request.POST)

        # Law No. 13/2005 Art. 6 gate for Private Institutions
        if decision != 'REJECT' and opening_req.is_private_institution and not bank_verified:
            messages.error(
                request,
                "شرط قانوني إلزامي (المادة 6 — قانون 13/2005): يجب تأكيد التحقق من خطاب الضمان البنكي (10%) والنظام الأساسي للمؤسسات الأهلية قبل التوصية بالترخيص الأولي."
            )
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            opening_req.market_saturation_checked = ('market_saturation_checked' in request.POST)
            opening_req.national_plan_aligned = ('national_plan_aligned' in request.POST)
            opening_req.legal_status_verified = ('legal_status_verified' in request.POST)
            opening_req.bank_guarantee_verified = bank_verified if opening_req.is_private_institution else True
            opening_req.ministry_screening_notes = notes
            opening_req.ministry_screened_by = request.user
            opening_req.ministry_screened_at = timezone.now()

            if decision == 'REJECT':
                opening_req.stage = OpeningRequest.Stage.STAGE_2_MINISTRY_REJECTED
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"عدم الموافقة المبدئية على طلب الافتتاح ({opening_req.request_number})",
                        message=(
                            f"أفاد قطاع الشؤون التعليمية بوزارة التعليم العالي بعدم الموافقة المبدئية على طلب افتتاح ({opening_req.proposed_name}). "
                            f"الأسباب: {notes or 'عدم استيفاء معايير الخطة الوطنية أو تشبع سوق العمل أو الضمان البنكي.'}"
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, f"تم تسجيل عدم الموافقة المبدئية وإشعار جامعة ({opening_req.institution.name}) بالأسباب.")
            else:
                opening_req.stage = OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE
                opening_req.save()

                # Elevate to H.E. Minister to issue formal Initial (Provisional) License Decree
                for m_user in _get_active_users([User.Roles.MINISTER]):
                    send_notification(
                        user=m_user,
                        title=f"توصية قطاع الشؤون التعليمية بإصدار «ترخيص أولي» ({opening_req.request_number}) — {opening_req.institution.name}",
                        message=(
                            f"استوفى طلب افتتاح «{opening_req.proposed_name}» لجامعة ({opening_req.institution.name}) "
                            f"الفحص المبدئي والجدوى {'والضمان البنكي (10%) ' if opening_req.is_private_institution else ''}"
                            f"وهو مرفوع لمعاليكم لإصدار قرار الترخيص الأولي (المبدئي) بمهلة التجهيز."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"اجتياز الفحص المبدئي بالوزارة والرفع لمعالي الوزير للترخيص الأولي ({opening_req.request_number})",
                        message=f"أوصى قطاع الشؤون التعليمية برفع طلب افتتاح ({opening_req.proposed_name}) لمعالي الوزير لإصدار الترخيص الأولي.",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(
                    request,
                    f"تم اعتماد الفحص المبدئي ورفع طلب الافتتاح ({opening_req.request_number}) لمعالي وزير التعليم العالي لإصدار قرار «الترخيص الأولي»."
                )

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE2A_SCREEN_{decision or "RECOMMEND_INITIAL"}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"نتيجة الفحص المبدئي بقطاع الشؤون التعليمية للطلب ({opening_req.request_number}): {decision}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_issue_initial_license(request, pk):
    """
    Stage 2 (B): STRICTLY H.E. Minister of Higher Education (MINISTER) issues the formal
    Initial (Provisional) Opening License Decree with preparation grace period and statutory prohibition
    against student admission/teaching before Final License.
    """
    if not _is_minister_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار قرار الترخيص الأولي (المبدئي) مخصص حصراً لمعالي وزير التعليم العالي والبحث العلمي.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE:
        return HttpResponseForbidden("لا يمكن إصدار الترخيص الأولي إلا بعد استيفاء الفحص المبدئي ورفعه لمعالي الوزير.")

    if request.method == 'POST':
        action = request.POST.get('initial_license_action', 'ISSUE_INITIAL_LICENSE').strip()
        notes = request.POST.get('initial_license_notes', '').strip()

        with transaction.atomic():
            if action == 'REJECT':
                opening_req.initial_license_notes = notes
                opening_req.stage = OpeningRequest.Stage.STAGE_2_MINISTRY_REJECTED
                opening_req.save()
                for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.MOHE_EDUCATIONAL_SECTOR])):
                    send_notification(
                        user=u,
                        title=f"عدم الموافقة الوزارية على الترخيص الأولي ({opening_req.request_number})",
                        message=f"قرر معالي وزير التعليم العالي عدم منح الترخيص الأولي لـ «{opening_req.proposed_name}». الأسباب: {notes or 'توجيه وزاري.'}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                record_audit_log(
                    user=request.user,
                    action='OPENING_STAGE2B_INITIAL_LICENSE_REJECTED',
                    target_model='OpeningRequest',
                    target_id=opening_req.pk,
                    details=f"رفض منح الترخيص الأولي للطلب ({opening_req.request_number}).",
                    request=request,
                )
                messages.warning(request, "تم تسجيل قرار عدم الموافقة على الترخيص الأولي وإشعار الجامعة وقطاع الشؤون التعليمية.")
            else:
                today = timezone.now().date()
                lic_num = request.POST.get('initial_license_number', '').strip() or f"ترخيص-أولي-{today.year}-{opening_req.pk:04d}"
                lic_date = request.POST.get('initial_license_date', '').strip() or str(today)
                expiry_date = request.POST.get('initial_license_expiry_date', '').strip() or str(today + timedelta(days=365))
                statutory_clause = (
                    "تنبيه قانوني ملزم: هذا الترخيص أولي (مبدئي) لأغراض استكمال البنية التحتية والتجهيزات والكادر فقط، "
                    "ويُحظر قانوناً الإعلان عن القبول أو تسجيل أي طلاب أو بدء الدراسة قبل صدور قرار الترخيص النهائي."
                )
                full_notes = f"{notes}\n{statutory_clause}".strip() if notes else statutory_clause

                opening_req.initial_license_number = lic_num
                opening_req.initial_license_date = lic_date
                opening_req.initial_license_expiry_date = expiry_date
                opening_req.initial_license_notes = full_notes
                opening_req.initial_licensed_by = request.user
                opening_req.initial_licensed_at = timezone.now()
                opening_req.stage = OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION
                opening_req.save()

                # Stage 5: Auto-generate verifiable INITIAL License Certificate in Vault + My Library
                init_doc = request.FILES.get('initial_license_file')
                if init_doc:
                    f_ok, f_err = _validate_opening_upload(init_doc)
                    if not f_ok:
                        init_doc = None
                from .models import HigherEducationLicense
                from .license_vault_views import sync_opening_request_license
                sync_opening_request_license(
                    opening_req,
                    HigherEducationLicense.LicenseType.INITIAL,
                    actor=request.user,
                    request=request,
                    uploaded_doc=init_doc,
                )

                SovereignTransaction.objects.create(
                    reference_number=f"SOV-INIT-{opening_req.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                    transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                    sender=request.user,
                    sending_authority='معالي وزير التعليم العالي والبحث العلمي',
                    receiving_authority=f"جامعة {opening_req.institution.name} + قطاع الشؤون التعليمية",
                    subject=f"قرار الترخيص الأولي (المبدئي) لافتتاح ({opening_req.proposed_name}) — {lic_num}",
                    description=f"مهلة التجهيز حتى: ({expiry_date}). {full_notes}",
                    status=SovereignTransaction.TransactionStatus.APPROVED,
                )

                for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.MOHE_EDUCATIONAL_SECTOR])):
                    send_notification(
                        user=u,
                        title=f"صدور قرار «الترخيص الأولي (المبدئي)» ({lic_num}) — {opening_req.proposed_name}",
                        message=(
                            f"أصدر معالي وزير التعليم العالي الترخيص الأولي رقم ({lic_num}) بمهلة تجهيز حتى ({expiry_date}). "
                            f"يرجى استكمال التجهيزات الميدانية والشواهد ثم رفع طلب التقييم والاعتماد للترخيص النهائي. "
                            f"(يُحظر قبول الطلاب أو بدء الدراسة قبل صدور الترخيص النهائي)."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )

                record_audit_log(
                    user=request.user,
                    action='OPENING_STAGE2B_INITIAL_LICENSE_ISSUED',
                    target_model='OpeningRequest',
                    target_id=opening_req.pk,
                    details=f"إصدار الترخيص الأولي ({lic_num}) بمهلة تجهيز حتى ({expiry_date}) للطلب ({opening_req.request_number}).",
                    request=request,
                )
                messages.success(
                    request,
                    f"تم إصدار قرار «الترخيص الأولي (المبدئي)» رقم ({lic_num}) بمهلة تجهيز حتى ({expiry_date}) وإشعار الجامعة بنجاح."
                )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_submit_preparation(request, pk):
    """
    Stage 2 (C): After receiving the Initial License and completing physical infrastructure/labs/faculty preparation,
    University submits the readiness completion package requesting General/Special Accreditation & Final License assessment.
    Advances to STAGE_3_FEES_PENDING and routes directly to COUNCIL_SECRETARY (Central Secretariat Hub).
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if not (_can_university_user_access_opening(request.user, opening_req) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: رفع ملف استكمال التجهيزات وطلب التقييم النهائي مخصص للمؤسسة/الكلية المعنية فقط.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION:
        return HttpResponseForbidden("لا يمكن رفع طلب استكمال التجهيزات والاعتماد إلا بعد صدور قرار الترخيص الأولي.")

    if request.method == 'POST':
        notes = request.POST.get('preparation_completion_notes', '').strip()
        prep_fields = ['premises_ownership_file', 'faculty_equipment_file', 'curriculum_nars_file', 'bylaws_statute_file']
        for fname in prep_fields:
            f_ok, f_err = _validate_opening_upload(request.FILES.get(fname))
            if not f_ok:
                messages.error(request, f_err)
                return redirect('institutions:opening_detail', pk=opening_req.pk)
        with transaction.atomic():
            for fname in prep_fields:
                if request.FILES.get(fname):
                    setattr(opening_req, fname, request.FILES[fname])

            opening_req.preparation_completion_notes = notes or "تم استكمال البنية التحتية والمعامل والكادر الأكاديمي وفق شروط الترخيص الأولي."
            opening_req.preparation_submitted_at = timezone.now()
            opening_req.stage = OpeningRequest.Stage.STAGE_3_FEES_PENDING
            opening_req.save()

            # Route strictly to Central Secretariat Hub (COUNCIL_SECRETARY) + DG Finance for fee notice
            for sec in _dedupe_users(_get_active_users([
                User.Roles.COUNCIL_SECRETARY,
                User.Roles.DG_FINANCE_ADMIN,
            ])):
                send_notification(
                    user=sec,
                    title=f"إحالة طلب تقييم جاهزية افتتاح بعد الترخيص الأولي ({opening_req.proposed_name}) — {opening_req.institution.name}",
                    message=(
                        f"استكملت جامعة ({opening_req.institution.name}) تجهيزات الترخيص الأولي رقم ({opening_req.initial_license_number}) "
                        f"وقدمت ملف طلب الاعتماد العام/الخاص وتقييم الجاهزية للترخيص النهائي (رقم الطلب: {opening_req.request_number})."
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )
            for mohe in _get_active_users([User.Roles.MOHE_EDUCATIONAL_SECTOR]):
                send_notification(
                    user=mohe,
                    title=f"تقدّم الجامعة لمرحلة التقييم والترخيص النهائي ({opening_req.request_number})",
                    message=f"أعلنت جامعة ({opening_req.institution.name}) استكمال تجهيزات الترخيص الأولي ({opening_req.initial_license_number}) وأُحيل الملف لمجلس الاعتماد.",
                    url=f"/institutions/opening/{opening_req.pk}/",
                )

            record_audit_log(
                user=request.user,
                action='OPENING_STAGE2C_PREPARATION_SUBMITTED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"تقديم ملف استكمال التجهيزات بعد الترخيص الأولي ({opening_req.initial_license_number}) لمجلس الاعتماد.",
                request=request,
            )
        messages.success(
            request,
            "تم إرسال ملف استكمال التجهيزات وطلب الاعتماد العام/الخاص إلى سكرتارية الأمانة العامة بمجلس الاعتماد بنجاح."
        )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 3: FINANCE FEE NOTICE -> UNIVERSITY PAYMENT -> FINANCE CLEARANCE -> DESK REVIEW
# ==============================================================================

@login_required
def opening_issue_fee_notice(request, pk):
    """Stage 3 (A): Strictly DG_FINANCE_ADMIN issues opening evaluation fee notice to University."""
    if not _is_finance_opening_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار إشعار رسوم تقييم الافتتاح مخصص حصراً لمدير عام الشؤون المالية والإدارية.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_3_FEES_PENDING:
        return HttpResponseForbidden("لا يمكن إصدار إشعار الرسوم إلا للطلبات في مرحلة انتظار الرسوم (STAGE_3_FEES_PENDING).")

    if request.method == 'POST':
        amt_str = request.POST.get('evaluation_fee_amount', '500000').strip()
        try:
            amt = Decimal(amt_str)
        except InvalidOperation:
            amt = Decimal('500000.00')

        opening_req.evaluation_fee_amount = amt
        opening_req.fee_invoice_number = f"INV-OPEN-{timezone.now().year}-{opening_req.pk:04d}"
        opening_req.fee_verified = False
        opening_req.stage = OpeningRequest.Stage.STAGE_3_FEES_PENDING
        opening_req.save(update_fields=['evaluation_fee_amount', 'fee_invoice_number', 'fee_verified', 'stage', 'updated_at'])

        for u in _get_university_users(opening_req.institution):
            send_notification(
                user=u,
                title=f"إشعار رسوم تقييم جاهزية الافتتاح ({opening_req.fee_invoice_number})",
                message=(
                    f"أصدرت الشؤون المالية بمجلس الاعتماد إشعار رسوم تقييم الافتتاح رقم ({opening_req.fee_invoice_number}) "
                    f"بمبلغ ({amt:,.2f}) لطلب ({opening_req.proposed_name}). يرجى السداد وإرفاق السند."
                ),
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        for sec in _get_active_users([User.Roles.COUNCIL_SECRETARY]):
            send_notification(
                user=sec,
                title=f"صدور إشعار رسوم طلب الافتتاح ({opening_req.fee_invoice_number})",
                message=f"أصدرت الشؤون المالية إشعار الرسوم بمبلغ ({amt:,.2f}) لجامعة ({opening_req.institution.name}).",
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        record_audit_log(
            user=request.user,
            action='OPENING_STAGE3A_FEE_ISSUED',
            target_model='OpeningRequest',
            target_id=opening_req.pk,
            details=f"إصدار إشعار رسوم ({opening_req.fee_invoice_number}) بمبلغ ({amt}) للطلب ({opening_req.request_number}).",
            request=request,
        )
        messages.success(request, f"تم إصدار إشعار الرسوم ({opening_req.fee_invoice_number}) وإرساله للجامعة وسكرتارية الأمانة.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_upload_fee_receipt(request, pk):
    """Stage 3 (A-Pay): University uploads validated fee payment receipt -> routes to STAGE_3_FEE_VERIFICATION (Finance Gate)."""
    from apps.accreditation.views import _validate_uploaded_file

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if not (_can_university_user_access_opening(request.user, opening_req) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك بإرفاق سند السداد لهذا الطلب.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_3_FEES_PENDING:
        return HttpResponseForbidden("الطلب ليس في مرحلة تسديد الرسوم حالياً.")

    if request.method == 'POST':
        receipt = request.FILES.get('fee_receipt_file')
        if not receipt:
            messages.error(request, "يرجى إرفاق ملف سند سداد رسوم تقييم الافتتاح.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)
        ok_f, err_f = _validate_uploaded_file(receipt)
        if not ok_f:
            messages.error(request, err_f)
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        opening_req.fee_receipt_file = receipt
        opening_req.fee_paid_at = timezone.now()
        opening_req.fee_verified = False
        opening_req.stage = OpeningRequest.Stage.STAGE_3_FEE_VERIFICATION
        opening_req.save(update_fields=['fee_receipt_file', 'fee_paid_at', 'fee_verified', 'stage', 'updated_at'])

        for fin in _dedupe_users(_get_active_users([User.Roles.DG_FINANCE_ADMIN, User.Roles.COUNCIL_SECRETARY])):
            send_notification(
                user=fin,
                title=f"سند سداد رسوم الافتتاح بانتظار الاعتماد والإبراء المالي ({opening_req.request_number})",
                message=(
                    f"أرفقت جامعة ({opening_req.institution.name}) سند سداد رسوم تقييم افتتاح ({opening_req.proposed_name}). "
                    f"يرجى مراجعة السند واعتماد الإبراء المالي لفتح الفحص المكتبي."
                ),
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        record_audit_log(
            user=request.user,
            action='OPENING_STAGE3A_RECEIPT_UPLOADED',
            target_model='OpeningRequest',
            target_id=opening_req.pk,
            details=f"رفع سند سداد رسوم الافتتاح للطلب ({opening_req.request_number}) بانتظار التحقق المالي.",
            request=request,
        )
        messages.success(request, "تم إرفاق سند سداد الرسوم وإحالته إلى مدير عام الشؤون المالية للتحقق وإصدار الإبراء المالي.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_verify_fee_payment(request, pk):
    """
    Stage 3 (B — Mandatory Financial Clearance Gate):
    STRICTLY DG_FINANCE_ADMIN verifies the uploaded receipt and issues financial clearance
    (advancing to STAGE_3_DESK_REVIEW and notifying Central Secretariat Hub + DG Accreditation)
    OR rejects the receipt back to STAGE_3_FEES_PENDING.
    """
    if not _is_finance_opening_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: التحقق من سند السداد وإصدار الإبراء المالي مخصص حصراً لمدير عام الشؤون المالية والإدارية.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_3_FEE_VERIFICATION:
        return HttpResponseForbidden("الطلب ليس في مرحلة انتظار التحقق والإبراء المالي (STAGE_3_FEE_VERIFICATION).")

    if request.method == 'POST':
        fin_action = request.POST.get('finance_action', 'APPROVE_CLEARANCE').strip()
        notes = request.POST.get('fee_verification_notes', '').strip()

        with transaction.atomic():
            opening_req.fee_verified_by = request.user
            opening_req.fee_verified_at = timezone.now()
            opening_req.fee_verification_notes = notes

            if fin_action == 'REJECT_RECEIPT':
                opening_req.fee_verified = False
                opening_req.stage = OpeningRequest.Stage.STAGE_3_FEES_PENDING
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"ملاحظة مالية على سند سداد رسوم الافتتاح ({opening_req.request_number})",
                        message=f"أعادت الشؤون المالية سند السداد لعدم المطابقة. الملاحظات: {notes or 'يرجى إرفاق سند توريد بنكي واضح ومطابق.'}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, "تمت إعادة سند السداد للجامعة لإرفاق سند مطابق.")
            else:
                opening_req.fee_verified = True
                opening_req.stage = OpeningRequest.Stage.STAGE_3_DESK_REVIEW
                opening_req.save()
                # Notify Central Secretariat Hub (COUNCIL_SECRETARY) + DG Accreditation to start Desk Review
                for sec in _dedupe_users(_get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.DG_ACCREDITATION])):
                    send_notification(
                        user=sec,
                        title=f"صدور الإبراء المالي وجاهزية الفحص المكتبي ({opening_req.request_number}) — {opening_req.institution.name}",
                        message=(
                            f"اعتمدت الشؤون المالية سند سداد رسوم تقييم افتتاح «{opening_req.proposed_name}». "
                            f"الملف جاهز الآن للفحص المكتبي وتقييم المؤشرات عبر سكرتارية الأمانة وإدارة الاعتماد."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"اعتماد الإبراء المالي لطلب الافتتاح ({opening_req.request_number})",
                        message=f"تم التحقق المالي واعتماد سداد رسوم طلب افتتاح «{opening_req.proposed_name}»، وانتقل الملف للفحص المكتبي.",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(request, "تم اعتماد الإبراء المالي بنجاح وإحالة الملف إلى سكرتارية الأمانة وإدارة الاعتماد للفحص المكتبي.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE3B_FINANCE_{fin_action}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"قرار الشؤون المالية على سند السداد للطلب ({opening_req.request_number}): {fin_action}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_desk_review(request, pk):
    """
    Stage 3 (C): Strictly Central Secretariat Hub (COUNCIL_SECRETARY) or DG Accreditation (DG_ACCREDITATION)
    desk-reviews each readiness indicator & core docs (DG_FINANCE_ADMIN & DG_EVALUATION blocked with 403).
    Blocks passing to Site Visit if any indicator is marked NEEDS_COMPLETION.
    """
    if not _is_desk_review_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: الفحص المكتبي وتقييم مؤشرات طلب الافتتاح مخصص حصراً لسكرتارية الأمانة ومدير عام الاعتماد والتراخيص."
        )

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_3_DESK_REVIEW:
        return HttpResponseForbidden("لا يمكن إجراء الفحص المكتبي إلا بعد اعتماد الإبراء المالي (STAGE_3_DESK_REVIEW).")
    if not opening_req.fee_verified:
        return HttpResponseForbidden("حظر إجرائي: لا يمكن اعتماد الفحص المكتبي قبل صدور الإبراء المالي من الشؤون المالية.")

    if request.method == 'POST':
        desk_action = request.POST.get('desk_action', '').strip()
        notes = request.POST.get('desk_review_notes', '').strip()

        with transaction.atomic():
            deficiency_indicator_codes = []
            for resp in opening_req.indicator_responses.select_related('indicator').all():
                st = request.POST.get(f'desk_{resp.pk}', '').strip()
                dn = request.POST.get(f'dnote_{resp.pk}', '').strip()
                changed = False
                if st in dict(OpeningIndicatorResponse.DeskCheck.choices):
                    resp.desk_review_status = st
                    changed = True
                if dn:
                    resp.desk_notes = dn
                    changed = True
                if changed:
                    resp.save(update_fields=['desk_review_status', 'desk_notes', 'updated_at'])
                if resp.desk_review_status == OpeningIndicatorResponse.DeskCheck.NEEDS_COMPLETION:
                    deficiency_indicator_codes.append(resp.indicator.code)

            if desk_action != 'DEFICIENCY' and deficiency_indicator_codes:
                messages.error(
                    request,
                    f"لا يمكن اعتماد استيفاء الفحص المكتبي مع وجود مؤشرات مصنفة كـ (ناقص — مطلوب استكمال): {', '.join(deficiency_indicator_codes[:6])}. "
                    f"يرجى اختيار «إرسال إشعار استكمال نواقص للجامعة» أو تعديل حالة المؤشرات."
                )
                return redirect('institutions:opening_detail', pk=opening_req.pk)

            opening_req.desk_reviewed_by = request.user
            opening_req.desk_reviewed_at = timezone.now()
            opening_req.desk_review_notes = notes

            if desk_action == 'DEFICIENCY':
                opening_req.stage = OpeningRequest.Stage.STAGE_3_DEFICIENCY
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"إشعار استكمال نواقص الفحص المكتبي لطلب الافتتاح ({opening_req.request_number})",
                        message=f"رصدت الأمانة نواقص في ملف افتتاح ({opening_req.proposed_name}) قبل النزول الميداني. التفاصيل: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, "تم حفظ تقييم المؤشرات وإرسال إشعار استكمال النواقص إلى الجامعة قبل النزول الميداني.")
            else:
                opening_req.stage = OpeningRequest.Stage.STAGE_4_SITE_VISIT
                opening_req.save()
                # Route via Central Secretariat Hub to DG Evaluation to form the Technical Site Visit Committee!
                for ev in _dedupe_users(_get_active_users([User.Roles.DG_EVALUATION, User.Roles.COUNCIL_SECRETARY])):
                    send_notification(
                        user=ev,
                        title=f"إحالة طلب افتتاح مكتمل مكتبياً لتشكيل اللجنة الميدانية ({opening_req.request_number})",
                        message=(
                            f"اجتاز طلب افتتاح «{opening_req.proposed_name}» لجامعة ({opening_req.institution.name}) "
                            f"الفحص المكتبي بنجاح. يرجى تشكيل اللجنة الفنية الميدانية وجدولة زيارة الجاهزية."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"استيفاء الفحص المكتبي لطلب الافتتاح ({opening_req.request_number})",
                        message=f"استوفى طلب افتتاح ({opening_req.proposed_name}) الفحص المكتبي وأُحيل لإدارة التقييم لتشكيل اللجنة الميدانية.",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(request, "تم اعتماد الفحص المكتبي وتقييم المؤشرات وإحالة الملف لإدارة التقييم لتشكيل اللجنة الميدانية (المرحلة 4).")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE3C_DESK_{desk_action or "PASS"}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"نتيجة الفحص المكتبي لطلب الافتتاح ({opening_req.request_number}): {desk_action}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 4: TECHNICAL COMMITTEE FORMATION (DG EVALUATION) + COI GATE + FIELD CAPACITY
# ==============================================================================

@login_required
def opening_assign_committee(request, pk):
    """
    Stage 4 (Assign): Strictly DG_EVALUATION (or Central Secretariat Hub mediation) forms the conflict-free
    Technical Committee of approved experts. DG_FINANCE_ADMIN & DG_ACCREDITATION are strictly blocked (403).
    """
    if not _is_committee_assigner_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تشكيل اللجنة الفنية للزيارة الميدانية مخصص حصراً لمدير عام التقييم والمراجعة الخارجية وسكرتارية الأمانة."
        )

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_4_SITE_VISIT:
        return HttpResponseForbidden("لا يمكن تشكيل اللجنة الميدانية إلا للطلبات التي اجتازت الفحص المكتبي (STAGE_4_SITE_VISIT).")

    if request.method == 'POST':
        visit_date = request.POST.get('visit_date', '').strip()
        schedule_notes = request.POST.get('visit_schedule_notes', '').strip()
        expert_ids = request.POST.getlist('expert_ids')

        if not visit_date or not expert_ids:
            messages.error(request, "يرجى تحديد موعد الزيارة الميدانية واختيار خبير فني واحد على الأقل.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        experts = list(
            User.objects.filter(
                pk__in=expert_ids,
                role__in=[User.Roles.EXTERNAL_REVIEWER, User.Roles.SURVEILLANCE_AUDITOR],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            ).exclude(institution_id=opening_req.institution_id)
        )
        if not experts:
            messages.error(request, "لم يتم العثور على خبراء فنيين مؤهلين (غير منتمين لنفس الجامعة) ضمن الاختيار.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            opening_req.visit_date = visit_date
            opening_req.visit_schedule_notes = schedule_notes or f"فحص ميداني للقاعات والمعامل والمكتبة ومقابلة الكادر وحساب الطاقة الاستيعابية لـ ({opening_req.proposed_name})."
            opening_req.stage = OpeningRequest.Stage.STAGE_4_SITE_VISIT
            opening_req.save()
            opening_req.technical_committee.set(experts)
            opening_req.committee_coi_declared_by.clear()

            for exp in experts:
                send_notification(
                    user=exp,
                    title=f"تكليف لجنة فنية لزيارة جاهزية افتتاح ({opening_req.request_number}) — {opening_req.institution.name}",
                    message=(
                        f"كلّفتك إدارة التقييم ضمن اللجنة الفنية لزيارة جاهزية افتتاح ({opening_req.proposed_name}) "
                        f"بجامعة ({opening_req.institution.name}) بتاريخ ({visit_date}). يرجى توقيع إقرار الحياد (COI) ورفع التقرير الميداني."
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )

            for u in _get_university_users(opening_req.institution):
                send_notification(
                    user=u,
                    title=f"إشعار بموعد وجدول زيارة تقييم جاهزية الافتتاح ({opening_req.request_number})",
                    message=(
                        f"تقرر نزول اللجنة الفنية لتقييم جاهزية افتتاح ({opening_req.proposed_name}) "
                        f"بتاريخ ({visit_date}). الجدول: {opening_req.visit_schedule_notes}"
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )

            record_audit_log(
                user=request.user,
                action='OPENING_STAGE4_COMMITTEE_ASSIGNED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"تشكيل اللجنة الفنية للزيارة الميدانية بتاريخ ({visit_date}) للطلب ({opening_req.request_number}).",
                request=request,
            )
        messages.success(request, f"تم تشكيل اللجنة الفنية وجدولة الزيارة بتاريخ ({visit_date}) وإرسال الإشعارات للجنة والجامعة.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_submit_field_report(request, pk):
    """
    Stage 4 (Report + Mandatory COI Gate + Field Seat Capacity Calculation):
    Assigned Technical Committee member signs COI, evaluates each indicator on-site,
    calculates recommended field seat capacity, and submits report -> routes to Central Secretariat Hub (STAGE_5_SECRETARIAT_MEMO).
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if not (_is_assigned_committee_member(request.user, opening_req) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: رفع تقرير جاهزية الافتتاح الميداني مخصص حصراً لأعضاء اللجنة الفنية المكلفة.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_4_SITE_VISIT:
        return HttpResponseForbidden("لا يمكن رفع التقرير الميداني إلا خلال مرحلة الزيارة الميدانية (STAGE_4_SITE_VISIT).")

    if request.method == 'POST':
        coi_signed = (
            request.POST.get('coi_declared') in ('1', 'on', 'true', 'True')
            or opening_req.committee_coi_declared_by.filter(pk=request.user.pk).exists()
        )
        if not coi_signed:
            messages.error(
                request,
                "بوابة النزاهة الإلزامية (COI): يجب توقيع إقرار الحياد وعدم تضارب المصالح قبل رفع تقرير الجاهزية الميداني."
            )
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        field_report = request.POST.get('field_readiness_report', '').strip()
        halls_labs = request.POST.get('field_halls_labs_findings', '').strip()
        faculty_findings = request.POST.get('field_faculty_interviews_findings', '').strip()
        rec_cap_str = request.POST.get('field_recommended_capacity', '').strip()
        cap_just = request.POST.get('field_capacity_justification', '').strip()

        if not field_report:
            messages.error(request, "يرجى كتابة نص تقرير جاهزية الافتتاح الميداني.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        try:
            field_cap = max(1, int(rec_cap_str)) if rec_cap_str else opening_req.proposed_capacity
        except ValueError:
            field_cap = opening_req.proposed_capacity

        with transaction.atomic():
            opening_req.committee_coi_declared_by.add(request.user)
            for resp in opening_req.indicator_responses.all():
                st = request.POST.get(f'comm_{resp.pk}', '').strip()
                cn = request.POST.get(f'cnote_{resp.pk}', '').strip()
                if st in dict(OpeningIndicatorResponse.CommitteeCheck.choices):
                    resp.committee_verification_status = st
                if cn:
                    resp.committee_notes = cn
                resp.save(update_fields=['committee_verification_status', 'committee_notes', 'updated_at'])

            opening_req.field_readiness_report = field_report
            opening_req.field_halls_labs_findings = halls_labs
            opening_req.field_faculty_interviews_findings = faculty_findings
            opening_req.field_recommended_capacity = field_cap
            opening_req.field_capacity_justification = cap_just
            opening_req.field_report_submitted_by = request.user
            opening_req.field_report_submitted_at = timezone.now()
            opening_req.stage = OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO
            opening_req.save()

            # Route strictly to Central Secretariat Hub (COUNCIL_SECRETARY) first + awareness to DG Evaluation
            for sec in _dedupe_users(_get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.DG_EVALUATION])):
                send_notification(
                    user=sec,
                    title=f"اكتمال تقرير الجاهزية الميداني وحساب السعة ({opening_req.request_number})",
                    message=(
                        f"رفعت اللجنة الفنية تقرير جاهزية الافتتاح الميداني لـ ({opening_req.proposed_name}) "
                        f"بجامعة ({opening_req.institution.name}) بطاقة استيعابية مقترحة ميدانياً ({field_cap} مقعداً). "
                        f"جاهز لتجميع مذكرة سكرتارية الأمانة ورفعها للأمين العام."
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )

            record_audit_log(
                user=request.user,
                action='OPENING_STAGE4_FIELD_REPORT_SUBMITTED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"توقيع COI ورفع التقرير الميداني بطاقة استيعابية مقترحة ({field_cap}) للطلب ({opening_req.request_number}).",
                request=request,
            )
        messages.success(request, f"تم توقيع إقرار الحياد ورفع تقرير الجاهزية الميداني (السعة المقترحة: {field_cap} مقعداً) وإحالته لسكرتارية الأمانة العامة.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 5: CENTRAL SECRETARIAT HUB -> SECRETARY GENERAL -> COUNCIL BOARD -> CONDITIONAL GATE
# ==============================================================================

@login_required
def opening_secretariat_memo(request, pk):
    """
    Stage 5 (A — Central Secretariat Hub Mediation):
    STRICTLY Central Secretariat Hub (COUNCIL_SECRETARY) compiles desk review + field report + recommended capacity
    into the Final Readiness Technical Memo and elevates it to the Secretary-General (STAGE_5_SECGEN_REVIEW).
    """
    if not _is_central_secretariat_hub(request.user):
        return HttpResponseForbidden("غير مصرح لك: تجميع ورفع مذكرة التقييم الفني النهائي مخصص حصراً لسكرتارية الأمانة العامة (الوسيط المركزي).")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO:
        return HttpResponseForbidden("لا يمكن رفع مذكرة سكرتارية الأمانة إلا بعد استلام تقرير الزيارة الميدانية (STAGE_5_SECRETARIAT_MEMO).")

    if request.method == 'POST':
        memo = request.POST.get('secretariat_final_memo', '').strip()
        if not memo:
            messages.error(request, "يرجى كتابة مذكرة التقييم الفني النهائي للجاهزية.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        opening_req.secretariat_final_memo = memo
        opening_req.secretariat_memo_by = request.user
        opening_req.secretariat_memo_at = timezone.now()
        opening_req.stage = OpeningRequest.Stage.STAGE_5_SECGEN_REVIEW
        opening_req.save()

        for sg in _get_active_users([User.Roles.COUNCIL_SECRETARY_GENERAL]):
            send_notification(
                user=sg,
                title=f"مذكرة سكرتارية الأمانة لجاهزية افتتاح ({opening_req.proposed_name}) بانتظار اعتمادك للرفع للمجلس",
                message=(
                    f"أحالت سكرتارية الأمانة العامة ملف ومذكرة التقييم الفني النهائي لطلب الافتتاح ({opening_req.request_number}) "
                    f"لجامعة ({opening_req.institution.name}) لمراجعتك واعتماد رفعه لمجلس الإدارة."
                ),
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        record_audit_log(
            user=request.user,
            action='OPENING_STAGE5A_SECRETARIAT_MEMO_SENT_TO_SECGEN',
            target_model='OpeningRequest',
            target_id=opening_req.pk,
            details=f"رفع مذكرة التقييم الفني من سكرتارية الأمانة إلى الأمين العام ({opening_req.request_number}).",
            request=request,
        )
        messages.success(request, "تم إعداد مذكرة التقييم الفني النهائي وإحالة الملف المتكامل إلى أمين عام المجلس للرفع لمجلس الإدارة.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_secgen_elevate(request, pk):
    """
    Stage 5 (B — Secretary-General Gate):
    STRICTLY COUNCIL_SECRETARY_GENERAL reviews Secretariat's compiled dossier & elevates to Council Board
    (STAGE_5_BOARD_RECOMMENDATION) OR returns to Secretariat (STAGE_5_SECRETARIAT_MEMO).
    """
    if not _is_secgen_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: اعتماد رفع ملف الجاهزية إلى مجلس الإدارة مخصص حصراً لأمين عام المجلس.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_SECGEN_REVIEW:
        return HttpResponseForbidden("الملف ليس في مرحلة مراجعة واعتماد أمين عام المجلس (STAGE_5_SECGEN_REVIEW).")

    if request.method == 'POST':
        sg_action = request.POST.get('secgen_action', 'ELEVATE_TO_BOARD').strip()
        notes = request.POST.get('secgen_endorsement_notes', '').strip()

        with transaction.atomic():
            opening_req.secgen_endorsed_by = request.user
            opening_req.secgen_endorsed_at = timezone.now()
            opening_req.secgen_endorsement_notes = notes

            if sg_action == 'RETURN_TO_SECRETARIAT':
                opening_req.stage = OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO
                opening_req.save()
                for sec in _get_active_users([User.Roles.COUNCIL_SECRETARY]):
                    send_notification(
                        user=sec,
                        title=f"إعادة ملف الافتتاح من الأمين العام للاستكمال ({opening_req.request_number})",
                        message=f"أعاد أمين عام المجلس مذكرة افتتاح ({opening_req.proposed_name}) لسكرتارية الأمانة. الملاحظات: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, "تمت إعادة الملف إلى سكرتارية الأمانة العامة لاستكمال الملاحظات.")
            else:
                opening_req.stage = OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION
                opening_req.save()
                for chair in get_chairman_users():
                    send_notification(
                        user=chair,
                        title=f"ملف جاهزية افتتاح مرفوع من الأمين العام لمجلس الإدارة ({opening_req.proposed_name}) — {opening_req.institution.name}",
                        message=(
                            f"اعتمد أمين عام المجلس رفع الملف المتكامل لطلب الافتتاح ({opening_req.request_number}) "
                            f"بطاقة استيعابية مقترحة ({opening_req.field_recommended_capacity or opening_req.proposed_capacity} مقعداً) "
                            f"لمناقشته في مجلس الإدارة وإصدار التوصية الفنية."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(request, "تم اعتماد الأمين العام ورفع الملف المتكامل بنجاح إلى رئيس ومجلس الإدارة.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE5B_SECGEN_{sg_action}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"إجراء أمين عام المجلس على طلب الافتتاح ({opening_req.request_number}): {sg_action}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_docket_board_meeting(request, pk):
    """
    Stage 5 (C-1 — Mandatory Collective Board Governance Gate):
    STRICTLY COUNCIL_CHAIRMAN creates a formal CouncilMeeting, adds an Opening Readiness AgendaItem,
    opens a SECRET CouncilBallot, invites Board Members, and links them to this OpeningRequest.
    """
    if not _is_chairman_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إدراج طلب الافتتاح في جلسة تصويت لمجلس الإدارة مخصص حصراً لرئيس المجلس.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION:
        return HttpResponseForbidden("يجب استكمال اعتماد الأمين العام قبل إدراج طلب الافتتاح في جلسة مجلس الإدارة.")

    if request.method == 'POST':
        meeting_date = request.POST.get('meeting_date', '').strip() or str(timezone.now().date())
        location = request.POST.get('location', '').strip() or "قاعة اجتماعات مجلس الاعتماد الأكاديمي"
        member_ids = request.POST.getlist('member_ids')

        with transaction.atomic():
            seq = CouncilMeeting.objects.count() + 1
            meeting_num = f"MEET-OPEN-{timezone.now().year}-{seq:03d}"
            meeting = CouncilMeeting.objects.create(
                meeting_number=meeting_num,
                meeting_type=CouncilMeeting.MeetingType.EXTRAORDINARY,
                meeting_date=meeting_date,
                location=location,
                chairperson_name=request.user.get_full_name() or request.user.username,
                chairperson_user=request.user,
                use_dynamic_quorum=True,
                meeting_agenda=f"التصويت على جاهزية طلب افتتاح ({opening_req.proposed_name}) — {opening_req.institution.name}",
                status=CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
            )

            agenda_item = CouncilAgendaItem.objects.create(
                meeting=meeting,
                item_number="1",
                position=1,
                title=f"التوصية الفنية لطلب افتتاح ({opening_req.proposed_name}) — {opening_req.institution.name}",
                item_category=CouncilAgendaItem.ItemCategory.ACCREDITATION_COMMITTEE_REPORT,
                referring_entity="الأمانة العامة للمجلس (مرفوع من الأمين العام)",
                description=(
                    f"مناقشة مذكرة التقييم الفني والتقرير الميداني لطلب افتتاح ({opening_req.get_entity_type_display()}): "
                    f"«{opening_req.proposed_name}» — الطاقة الاستيعابية المقترحة ميدانياً: "
                    f"({opening_req.field_recommended_capacity or opening_req.proposed_capacity} مقعداً)."
                ),
                initial_recommendation=opening_req.secretariat_final_memo[:400] if opening_req.secretariat_final_memo else "إصدار التوصية الفنية",
                required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                status=CouncilAgendaItem.ItemStatus.SCHEDULED,
            )

            ballot = CouncilBallot.objects.create(
                meeting=meeting,
                agenda_item=agenda_item,
                title=f"التصويت السري على توصية جاهزية افتتاح ({opening_req.request_number}): {opening_req.proposed_name}",
                proposed_decision_text=f"إقرار جاهزية افتتاح «{opening_req.proposed_name}» بجامعة ({opening_req.institution.name})",
                voting_mode=CouncilBallot.VotingMode.SECRET,
                status=CouncilBallot.BallotStatus.OPEN,
                opened_by=request.user,
            )

            board_qs = User.objects.filter(
                role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )
            if member_ids:
                board_qs = board_qs.filter(pk__in=member_ids)
            invited_members = list(board_qs)

            CouncilMeetingAttendance.objects.get_or_create(
                meeting=meeting,
                member=request.user,
                defaults={
                    'attendee_category': CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                    'status': CouncilMeetingAttendance.RSVPStatus.CONFIRMED,
                    'is_currently_present': True,
                    'created_by': request.user,
                    'sent_by': request.user,
                    'invitation_sent_at': timezone.now(),
                    'confirmed_at': timezone.now(),
                },
            )
            for m in invited_members:
                CouncilMeetingAttendance.objects.get_or_create(
                    meeting=meeting,
                    member=m,
                    defaults={
                        'attendee_category': CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                        'status': CouncilMeetingAttendance.RSVPStatus.INVITED,
                        'is_currently_present': False,
                        'created_by': request.user,
                        'sent_by': request.user,
                        'invitation_sent_at': timezone.now(),
                    },
                )
                send_notification(
                    user=m,
                    title=f"دعوة لجلسة تصويت مجلس الإدارة على طلب افتتاح ({meeting_num})",
                    message=(
                        f"دعاكم رئيس المجلس لحضور الجلسة ({meeting_num}) بتاريخ ({meeting_date}) "
                        f"للتصويت السري على جاهزية افتتاح «{opening_req.proposed_name}» بجامعة ({opening_req.institution.name})."
                    ),
                    url=f"/decisions/phase3/meetings/{meeting.pk}/",
                )

            opening_req.docketed_meeting = meeting
            opening_req.docketed_agenda_item = agenda_item
            opening_req.docketed_ballot = ballot
            opening_req.save(update_fields=['docketed_meeting', 'docketed_agenda_item', 'docketed_ballot', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='OPENING_STAGE5C_DOCKETED_IN_BOARD_MEETING',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"إدراج طلب الافتتاح ({opening_req.request_number}) في جلسة المجلس ({meeting_num}) للتصويت السري.",
                request=request,
            )

        messages.success(
            request,
            f"تم إنشاء جلسة مجلس الإدارة ({meeting_num}) وفتح الاقتراع السري وإرسال الدعوات للأعضاء. "
            f"بعد انتهاء التصويت وإغلاق الجلسة يمكنك إصدار قرار التوصية الفنية."
        )
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    return redirect('institutions:opening_detail', pk=opening_req.pk)


def _advance_post_board_approval(opening_req, actor, decree_ref, rec_label):
    """
    Helper routing approved OpeningRequest after FULL_READINESS or verified CONDITIONAL_READINESS:
      - If requires_supreme_council_approval (College / Postgraduate / Public University) -> STAGE_6_SUPREME_COUNCIL_APPROVAL
      - Otherwise -> STAGE_6_MINISTRY_FINAL_LICENSE directly to H.E. Minister.
    """
    if opening_req.requires_supreme_council_approval and not opening_req.supreme_council_approved:
        opening_req.stage = OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL
        opening_req.save()
        for sc in _get_active_users([User.Roles.SUPREME_COUNCIL_HE]):
            send_notification(
                user=sc,
                title=f"ملف افتتاح مرفوع لمصادقة المجلس الأعلى للتعليم العالي ({opening_req.request_number})",
                message=(
                    f"اجتاز طلب افتتاح ({opening_req.get_entity_type_display()}): «{opening_req.proposed_name}» "
                    f"بجامعة ({opening_req.institution.name}) تقييم مجلس الاعتماد الأكاديمي ({decree_ref}: {rec_label}) "
                    f"وهو مرفوع لمصادقة المجلس الأعلى للتعليم العالي وفق المادة (10) من قانون 13/2005."
                ),
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        return True  # Routed to Supreme Council
    else:
        opening_req.stage = OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE
        opening_req.save()
        for m_user in _get_active_users([User.Roles.MINISTER]):
            send_notification(
                user=m_user,
                title=f"توصية فنية من مجلس الاعتماد جاهزة للترخيص النهائي ({opening_req.request_number}): {rec_label}",
                message=(
                    f"رفع رئيس مجلس الاعتماد التوصية الفنية رقم ({decree_ref}) بشأن افتتاح ({opening_req.proposed_name}) "
                    f"بجامعة ({opening_req.institution.name}): [{rec_label}] — السعة المقترحة ميدانياً: "
                    f"({opening_req.field_recommended_capacity or opening_req.proposed_capacity} مقعداً)."
                ),
                url=f"/institutions/opening/{opening_req.pk}/",
            )
        return False


@login_required
def opening_board_recommendation(request, pk):
    """
    Stage 5 (C-2 — Collective Board Voting Gate Enforced):
    Council Chairman issues Technical Recommendation ONLY AFTER Board Meeting voting is closed & tallied (403 otherwise!):
      - FULL_READINESS -> Supreme Council (if College/Postgrad/Public) OR Minister (STAGE_6_MINISTRY_FINAL_LICENSE)
      - CONDITIONAL_READINESS -> STAGE_5_CONDITIONAL_FULFILLMENT
      - NOT_READY_REJECT -> STAGE_6_DENIED
    """
    if not _is_chairman_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار التوصية الفنية لمجلس الإدارة بشأن الافتتاح مخصص لرئيس المجلس.")

    opening_req = get_object_or_404(
        OpeningRequest.objects.select_related('institution', 'docketed_meeting', 'docketed_ballot', 'docketed_agenda_item'),
        pk=pk,
    )
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION:
        return HttpResponseForbidden("لا يمكن إصدار التوصية الفنية للمجلس إلا بعد رفع الملف من أمين عام المجلس (STAGE_5_BOARD_RECOMMENDATION).")

    if not opening_req.is_board_vote_completed:
        return HttpResponseForbidden(
            "حظر حوكمة جماعية (المرحلة 5ج): لا يجوز إصدار التوصية الفنية منفرداً قبل إدراج طلب الافتتاح في جلسة رسمية "
            "لمجلس الإدارة وإجراء التصويت السري وإنهاء الجلسة وفرز الأصوات."
        )

    if request.method == 'POST':
        rec = request.POST.get('board_recommendation', '').strip()
        notes = request.POST.get('board_conditions_notes', '').strip()
        decree_ref = request.POST.get('board_decree_ref', '').strip() or f"توصية-افتتاح-{timezone.now().year}-{opening_req.pk:04d}"

        if rec not in dict(OpeningRequest.BoardRecommendation.choices):
            messages.error(request, "يرجى اختيار نوع التوصية الفنية للمجلس.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            opening_req.board_recommendation = rec
            opening_req.board_conditions_notes = notes
            opening_req.board_decree_ref = decree_ref
            opening_req.board_decided_by = request.user
            opening_req.board_decided_at = timezone.now()
            if opening_req.docketed_agenda_item:
                opening_req.docketed_agenda_item.status = CouncilAgendaItem.ItemStatus.DECIDED
                opening_req.docketed_agenda_item.save(update_fields=['status'])

            rec_label = opening_req.get_board_recommendation_display()
            minister_user = User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
            SovereignTransaction.objects.create(
                reference_number=f"SOV-OPEN-{opening_req.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                sender=request.user,
                recipient=minister_user,
                sending_authority='رئيس مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
                receiving_authority='معالي وزير التعليم العالي والبحث العلمي / المجلس الأعلى للتعليم العالي',
                subject=f"توصية فنية لطلب افتتاح ({opening_req.proposed_name}) — {rec_label}",
                description=f"القرار ({decree_ref}) بموجب تصويت الجلسة ({opening_req.docketed_meeting.meeting_number}): {rec_label}. الحيثيات: {notes}",
                status=SovereignTransaction.TransactionStatus.SUBMITTED,
            )

            if rec == OpeningRequest.BoardRecommendation.NOT_READY_REJECT:
                opening_req.stage = OpeningRequest.Stage.STAGE_6_DENIED
                opening_req.save()
                for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.MINISTER])):
                    send_notification(
                        user=u,
                        title=f"قرار مجلس الاعتماد بعدم الجاهزية لطلب الافتتاح ({decree_ref})",
                        message=f"أصدر مجلس الإدارة قراراً بعدم جاهزية طلب افتتاح ({opening_req.proposed_name}). الحيثيات: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, f"تم توثيق قرار مجلس الإدارة بعدم الجاهزية ({decree_ref}) وإشعار الجامعة والوزارة.")

            elif rec == OpeningRequest.BoardRecommendation.CONDITIONAL_READINESS:
                opening_req.conditions_verified_met = False
                opening_req.stage = OpeningRequest.Stage.STAGE_5_CONDITIONAL_FULFILLMENT
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"توصية «جاهزية مشروطة» — مطلوب استيفاء الشروط قبل الترخيص النهائي ({decree_ref})",
                        message=(
                            f"أصدر مجلس الاعتماد توصية «الجاهزية المشروطة» لطلب افتتاح ({opening_req.proposed_name}). "
                            f"الشروط الواجب استيفاؤها وتوثيقها قبل الرفع للترخيص النهائي: {notes}"
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(
                    request,
                    f"تم إصدار توصية «الجاهزية المشروطة» ({decree_ref}) وإخطار الجامعة لاستيفاء الشروط والتحقق منها قبل الرفع للترخيص النهائي."
                )
            else:
                routed_to_supreme = _advance_post_board_approval(opening_req, request.user, decree_ref, rec_label)
                for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.DG_ACCREDITATION])):
                    send_notification(
                        user=u,
                        title=f"صدور التوصية الفنية لمجلس الاعتماد لطلب الافتتاح ({decree_ref})",
                        message=f"أصدر المجلس التوصية الفنية [{rec_label}] لطلب افتتاح ({opening_req.proposed_name}).",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                if routed_to_supreme:
                    messages.success(request, f"تم إصدار التوصية الفنية ({rec_label}) ورفع الملف للمجلس الأعلى للتعليم العالي للمصادقة السيادية.")
                else:
                    messages.success(request, f"تم إصدار التوصية الفنية ({rec_label}) ورفعها إلى معالي وزير التعليم العالي للترخيص النهائي.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE5C_BOARD_{rec}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"التوصية الفنية للمجلس ({decree_ref}) بعد التصويت السري لطلب الافتتاح ({opening_req.request_number}): {rec_label}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_submit_condition_fulfillment(request, pk):
    """
    Stage 5 (D): University uploads evidence fulfilling the Board's Conditional Readiness requirements
    -> advances to STAGE_5_CONDITIONAL_VERIFICATION for Secretariat/Accreditation verification.
    """
    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if not (_can_university_user_access_opening(request.user, opening_req) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: رفع شواهد استيفاء شروط الجاهزية المشروطة مخصص للجامعة/الكلية المعنية.")
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_CONDITIONAL_FULFILLMENT:
        return HttpResponseForbidden("الطلب ليس في مرحلة استيفاء شروط الجاهزية المشروطة.")

    if request.method == 'POST':
        notes = request.POST.get('conditional_fulfillment_notes', '').strip()
        cond_file = request.FILES.get('conditional_fulfillment_file')
        f_ok, f_err = _validate_opening_upload(cond_file)
        if not f_ok:
            messages.error(request, f_err)
            return redirect('institutions:opening_detail', pk=opening_req.pk)
        if not notes:
            messages.error(request, "يرجى كتابة بيان استيفاء الشروط المطلوبة.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            opening_req.conditional_fulfillment_notes = notes
            if cond_file:
                opening_req.conditional_fulfillment_file = cond_file
            opening_req.conditional_submitted_at = timezone.now()
            opening_req.stage = OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION
            opening_req.save()

            for sec in _dedupe_users(_get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.DG_ACCREDITATION, User.Roles.COUNCIL_SECRETARY_GENERAL])):
                send_notification(
                    user=sec,
                    title=f"استيفاء شروط «الجاهزية المشروطة» بانتظار التحقق ({opening_req.request_number})",
                    message=f"رفعت جامعة ({opening_req.institution.name}) شواهد استيفاء شروط الجاهزية المشروطة لطلب ({opening_req.proposed_name}).",
                    url=f"/institutions/opening/{opening_req.pk}/",
                )
            record_audit_log(
                user=request.user,
                action='OPENING_STAGE5D_CONDITIONS_SUBMITTED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"رفع شواهد استيفاء شروط الجاهزية المشروطة للطلب ({opening_req.request_number}).",
                request=request,
            )
        messages.success(request, "تم إرسال شواهد استيفاء الشروط إلى سكرتارية الأمانة للتحقق منها قبل الرفع للمصادقة النهائية.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_verify_condition_fulfillment(request, pk):
    """
    Stage 5 (E): Central Secretariat / DG Accreditation / SecGen verifies the University's conditional fulfillment:
      - CONDITIONS_MET -> marks conditions_verified_met=True & routes to Supreme Council (if required) OR Minister
      - CONDITIONS_NOT_MET -> returns to STAGE_5_CONDITIONAL_FULFILLMENT with feedback
    """
    if not _is_condition_verifier_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: التحقق من استيفاء شروط الجاهزية المشروطة مخصص لسكرتارية الأمانة وإدارة الاعتماد والأمين العام.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION:
        return HttpResponseForbidden("الطلب ليس في مرحلة التحقق من استيفاء شروط الجاهزية المشروطة.")

    if request.method == 'POST':
        verify_action = request.POST.get('verify_action', 'CONDITIONS_MET').strip()
        notes = request.POST.get('conditions_verification_notes', '').strip()

        with transaction.atomic():
            opening_req.conditions_verified_by = request.user
            opening_req.conditions_verified_at = timezone.now()
            opening_req.conditions_verification_notes = notes

            if verify_action == 'CONDITIONS_NOT_MET':
                opening_req.conditions_verified_met = False
                opening_req.stage = OpeningRequest.Stage.STAGE_5_CONDITIONAL_FULFILLMENT
                opening_req.save()
                for u in _get_university_users(opening_req.institution):
                    send_notification(
                        user=u,
                        title=f"عدم كفاية شواهد استيفاء الشروط ({opening_req.request_number})",
                        message=f"يرجى استكمال الشروط المتبقية لـ ({opening_req.proposed_name}). الملاحظات: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, "تمت إعادة الملف للجامعة لاستكمال الشروط غير المستوفاة.")
            else:
                opening_req.conditions_verified_met = True
                routed_to_supreme = _advance_post_board_approval(
                    opening_req, request.user, opening_req.board_decree_ref or opening_req.request_number, "استيفاء شروط الجاهزية المشروطة"
                )
                if routed_to_supreme:
                    messages.success(request, "تم اعتماد استيفاء شروط الجاهزية المشروطة ورفع الملف للمجلس الأعلى للتعليم العالي للمصادقة.")
                else:
                    messages.success(request, "تم اعتماد استيفاء شروط الجاهزية المشروطة ورفع الملف لمعالي وزير التعليم العالي للترخيص النهائي.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE5E_CONDITIONS_{verify_action}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"نتيجة التحقق من شروط الجاهزية المشروطة ({opening_req.request_number}): {verify_action}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 6 (A): SUPREME COUNCIL OF HIGHER EDUCATION RATIFICATION (COLLEGES / POSTGRAD / PUBLIC)
# ==============================================================================

@login_required
def opening_supreme_council_ratify(request, pk):
    """
    Stage 6 (A — Law No. 13/2005 Art. 10 & Yemeni Universities Law):
    STRICTLY SUPREME_COUNCIL_HE ratifies opening of New Colleges, Postgraduate Programs,
    and Public University openings before H.E. Minister issues the Final License Decree.
    """
    if not _is_supreme_council_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: المصادقة السيادية في هذه المرحلة مخصصة حصراً للمجلس الأعلى للتعليم العالي والجامعات.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL:
        return HttpResponseForbidden("الطلب ليس في مرحلة مصادقة المجلس الأعلى للتعليم العالي حالياً.")

    if request.method == 'POST':
        sc_action = request.POST.get('supreme_action', 'APPROVE').strip()
        decree_ref = request.POST.get('supreme_council_decree_ref', '').strip() or f"مصادقة-أعلى-{timezone.now().year}-{opening_req.pk:04d}"
        notes = request.POST.get('supreme_council_notes', '').strip()

        with transaction.atomic():
            opening_req.supreme_council_decree_ref = decree_ref
            opening_req.supreme_council_notes = notes
            opening_req.supreme_council_decided_by = request.user
            opening_req.supreme_council_decided_at = timezone.now()

            if sc_action == 'REJECT':
                opening_req.supreme_council_approved = False
                opening_req.stage = OpeningRequest.Stage.STAGE_6_DENIED
                opening_req.save()
                for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.MINISTER])):
                    send_notification(
                        user=u,
                        title=f"عدم مصادقة المجلس الأعلى للتعليم العالي على طلب الافتتاح ({decree_ref})",
                        message=f"قرر المجلس الأعلى عدم المصادقة على افتتاح «{opening_req.proposed_name}». الأسباب: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.warning(request, f"تم توثيق قرار المجلس الأعلى بعدم المصادقة ({decree_ref}).")

            elif sc_action == 'RETURN_TO_CAQA':
                opening_req.supreme_council_approved = False
                opening_req.docketed_meeting = None
                opening_req.docketed_ballot = None
                opening_req.docketed_agenda_item = None
                opening_req.stage = OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO
                opening_req.save()
                for sec in _dedupe_users(_get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.COUNCIL_SECRETARY_GENERAL])):
                    send_notification(
                        user=sec,
                        title=f"إعادة ملف افتتاح من المجلس الأعلى لمزيد من الدراسة ({opening_req.request_number})",
                        message=f"أعاد المجلس الأعلى ملف افتتاح «{opening_req.proposed_name}» لمجلس الاعتماد. الملاحظات: {notes}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.info(request, "تمت إعادة الملف إلى مجلس الاعتماد لمزيد من الدراسة الفنية.")

            else:  # APPROVE
                opening_req.supreme_council_approved = True
                opening_req.stage = OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE
                opening_req.save()

                SovereignTransaction.objects.create(
                    reference_number=f"SOV-SUP-{opening_req.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                    transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                    sender=request.user,
                    sending_authority='المجلس الأعلى للتعليم العالي والجامعات',
                    receiving_authority='معالي وزير التعليم العالي والبحث العلمي',
                    subject=f"مصادقة المجلس الأعلى على افتتاح ({opening_req.proposed_name}) — {decree_ref}",
                    description=f"تمت المصادقة السيادية وفق المادة (10) من قانون 13/2005. {notes}",
                    status=SovereignTransaction.TransactionStatus.APPROVED,
                )
                for m_user in _get_active_users([User.Roles.MINISTER]):
                    send_notification(
                        user=m_user,
                        title=f"مصادقة المجلس الأعلى جاهزة لإصدار الترخيص النهائي ({decree_ref}) — {opening_req.institution.name}",
                        message=(
                            f"صادق المجلس الأعلى للتعليم العالي بقرار رقم ({decree_ref}) على افتتاح «{opening_req.proposed_name}» "
                            f"بجامعة ({opening_req.institution.name}). جاهز لإصدار القرار الوزاري بالترخيص النهائي."
                        ),
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                messages.success(request, f"تم توثيق مصادقة المجلس الأعلى ({decree_ref}) ورفع الملف لمعالي الوزير لإصدار الترخيص النهائي.")

            record_audit_log(
                user=request.user,
                action=f'OPENING_STAGE6A_SUPREME_COUNCIL_{sc_action}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"قرار المجلس الأعلى ({decree_ref}) على طلب الافتتاح ({opening_req.request_number}): {sc_action}.",
                request=request,
            )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 6 (B): H.E. MINISTER FINAL DECISION (ISSUE LICENSE / RETURN / REJECT) + TERMINAL LOCK
# ==============================================================================

@login_required
def opening_ministry_issue_license(request, pk):
    """
    Stage 6 (B): STRICTLY H.E. Minister of Higher Education (MINISTER) makes the final sovereign decision:
      - ISSUE_LICENSE (default): Issues Ministerial Final Opening License Decree, sets approved seat capacity,
        auto-registers entity, notifies MOHE_ADMISSIONS_DIRECTOR (Unified Admissions Portal) + University + CAQA.
      - RETURN_FOR_COMPLETION: Returns file to CAQA Secretariat (STAGE_5_SECRETARIAT_MEMO) with Ministerial directives.
      - REJECT: Final Ministerial Rejection (STAGE_6_DENIED) with stated reasons.
    Enforces Terminal Lock (403 if already STAGE_6_LICENSED or STAGE_6_DENIED) & Supreme Council Gate!
    """
    if not _is_minister_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار القرار الوزاري بالترخيص بالافتتاح وتحديد الطاقة الاستيعابية مخصص حصراً لمعالي وزير التعليم العالي.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution', 'target_college'), pk=pk)

    # Terminal Lock: cannot overwrite an already finalized request!
    if opening_req.stage in [OpeningRequest.Stage.STAGE_6_LICENSED, OpeningRequest.Stage.STAGE_6_DENIED]:
        return HttpResponseForbidden("حظر نظامي: صدر القرار الوزاري النهائي لهذا الطلب مسبقاً والملف مقفل نهائياً (لإدارة السعة أو الإيقاف استخدم لوحة إدارة حالة الترخيص).")

    if opening_req.board_recommendation not in [
        OpeningRequest.BoardRecommendation.FULL_READINESS,
        OpeningRequest.BoardRecommendation.CONDITIONAL_READINESS,
    ]:
        return HttpResponseForbidden(
            "حظر نظامي: لا يجوز إصدار الترخيص الوزاري بالافتتاح قبل صدور توصية فنية إيجابية من مجلس الاعتماد الأكاديمي."
        )
    if (
        opening_req.board_recommendation == OpeningRequest.BoardRecommendation.CONDITIONAL_READINESS
        and not opening_req.conditions_verified_met
    ):
        return HttpResponseForbidden(
            "حظر نظامي: صدرت توصية بالجاهزية المشروطة، ولا يجوز إصدار الترخيص النهائي قبل استيفاء الجامعة للشروط والتحقق الفني منها."
        )
    if opening_req.requires_supreme_council_approval and not opening_req.supreme_council_approved:
        return HttpResponseForbidden(
            "حظر نظامي (المادة 10 — قانون 13/2005): يتطلب هذا الكيان مصادقة المجلس الأعلى للتعليم العالي أولاً قبل صدور الترخيص الوزاري النهائي."
        )
    if opening_req.stage != OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE:
        return HttpResponseForbidden("الملف ليس في مرحلة البت الوزاري النهائي حالياً.")

    if request.method == 'POST':
        minister_action = request.POST.get('minister_final_action', 'ISSUE_LICENSE').strip()
        notes = request.POST.get('ministerial_license_notes', '').strip()

        if minister_action == 'RETURN_FOR_COMPLETION':
            with transaction.atomic():
                opening_req.ministerial_license_notes = notes
                opening_req.docketed_meeting = None
                opening_req.docketed_ballot = None
                opening_req.docketed_agenda_item = None
                opening_req.stage = OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO
                opening_req.save()
                for sec in _dedupe_users(_get_active_users([User.Roles.COUNCIL_SECRETARY, User.Roles.COUNCIL_SECRETARY_GENERAL]) + get_chairman_users()):
                    send_notification(
                        user=sec,
                        title=f"إعادة ملف افتتاح من معالي الوزير للاستكمال ({opening_req.request_number})",
                        message=f"أعاد معالي وزير التعليم العالي ملف افتتاح «{opening_req.proposed_name}» للاستكمال. التوجيهات: {notes or 'يرجى استيفاء الملاحظات الوزارية.'}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                record_audit_log(
                    user=request.user,
                    action='OPENING_STAGE6B_MINISTER_RETURNED',
                    target_model='OpeningRequest',
                    target_id=opening_req.pk,
                    details=f"إعادة طلب الافتتاح ({opening_req.request_number}) من معالي الوزير للاستكمال.",
                    request=request,
                )
            messages.warning(request, "تمت إعادة الملف إلى مجلس الاعتماد الأكاديمي للاستكمال وفق توجيهات معالي الوزير.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        if minister_action == 'REJECT':
            with transaction.atomic():
                opening_req.ministerial_license_notes = notes
                opening_req.licensed_by = request.user
                opening_req.licensed_at = timezone.now()
                opening_req.stage = OpeningRequest.Stage.STAGE_6_DENIED
                opening_req.save()
                for u in _dedupe_users(_get_university_users(opening_req.institution) + get_chairman_users() + _get_active_users([User.Roles.COUNCIL_SECRETARY])):
                    send_notification(
                        user=u,
                        title=f"قرار معالي الوزير بعدم منح الترخيص النهائي ({opening_req.request_number})",
                        message=f"قرر معالي وزير التعليم العالي عدم الترخيص بافتتاح «{opening_req.proposed_name}». الأسباب: {notes or 'قرار وزاري مسبب.'}",
                        url=f"/institutions/opening/{opening_req.pk}/",
                    )
                record_audit_log(
                    user=request.user,
                    action='OPENING_STAGE6B_MINISTER_REJECTED',
                    target_model='OpeningRequest',
                    target_id=opening_req.pk,
                    details=f"رفض وزاري نهائي لطلب الافتتاح ({opening_req.request_number}).",
                    request=request,
                )
            messages.error(request, "تم توثيق قرار معالي الوزير بالرفض النهائي وإشعار الجامعة ومجلس الاعتماد.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        # Default: ISSUE_LICENSE
        lic_num = request.POST.get('ministerial_license_number', '').strip() or f"قرار-وزاري-افتتاح-{timezone.now().year}-{opening_req.pk:04d}"
        lic_date = request.POST.get('ministerial_license_date', '').strip() or str(timezone.now().date())
        default_cap = str(opening_req.field_recommended_capacity or opening_req.proposed_capacity)
        cap_str = request.POST.get('approved_seat_capacity', default_cap).strip()
        auto_register = request.POST.get('auto_register_entity', '1') == '1'

        try:
            seat_cap = max(1, int(cap_str))
        except ValueError:
            seat_cap = opening_req.field_recommended_capacity or opening_req.proposed_capacity

        with transaction.atomic():
            opening_req.ministerial_license_number = lic_num
            opening_req.ministerial_license_date = lic_date
            opening_req.approved_seat_capacity = seat_cap
            opening_req.ministerial_license_notes = notes or f"ترخيص وزاري نهائي بافتتاح ({opening_req.proposed_name}) بطاقة استيعابية ({seat_cap}) مقعداً وإدراجه في بوابة التنسيق الموحد."
            opening_req.admission_portal_notified = True
            opening_req.license_status = OpeningRequest.LicenseStatus.ACTIVE
            opening_req.licensed_by = request.user
            opening_req.licensed_at = timezone.now()
            opening_req.stage = OpeningRequest.Stage.STAGE_6_LICENSED

            # Auto-register into University Structure with electronic_license_ref if checked!
            if auto_register:
                if opening_req.entity_type == OpeningRequest.EntityType.COLLEGE and not opening_req.registered_college_id:
                    col, _ = College.objects.get_or_create(
                        institution=opening_req.institution,
                        name=opening_req.proposed_name,
                        defaults={
                            'establishment_year': timezone.now().year,
                            'ministry_license_number': lic_num,
                            'ministry_license_date': lic_date,
                            'electronic_license_ref': lic_num,
                        },
                    )
                    opening_req.registered_college = col
                elif opening_req.entity_type == OpeningRequest.EntityType.DEPARTMENT and opening_req.target_college and not opening_req.registered_department_id:
                    dept, _ = Department.objects.get_or_create(
                        college=opening_req.target_college,
                        name=opening_req.proposed_name,
                        defaults={
                            'establishment_year': timezone.now().year,
                            'ministry_license_number': lic_num,
                            'ministry_license_date': lic_date,
                            'electronic_license_ref': lic_num,
                        },
                    )
                    opening_req.registered_department = dept
                elif opening_req.entity_type in [
                    OpeningRequest.EntityType.BACHELOR_PROGRAM,
                    OpeningRequest.EntityType.POSTGRAD_PROGRAM,
                ] and opening_req.target_college and not opening_req.registered_program_id:
                    deg = opening_req.degree_level or (
                        AcademicProgram.DegreeLevel.MASTER
                        if opening_req.entity_type == OpeningRequest.EntityType.POSTGRAD_PROGRAM
                        else AcademicProgram.DegreeLevel.BACHELOR
                    )
                    prog, _ = AcademicProgram.objects.get_or_create(
                        college=opening_req.target_college,
                        name=opening_req.proposed_name,
                        defaults={
                            'code': opening_req.proposed_code,
                            'degree_level': deg,
                            'ministry_approval_decree': lic_num,
                            'ministry_license_date': lic_date,
                            'electronic_license_ref': lic_num,
                            'approved_seat_capacity': seat_cap,
                            'admissions_status': AcademicProgram.AdmissionsStatus.OPEN,
                            'admissions_updated_by': request.user,
                            'admissions_updated_at': timezone.now(),
                        },
                    )
                    opening_req.registered_program = prog

            opening_req.save()

            from apps.decisions.mohe_caqa_sync import sync_program_admissions_from_opening
            sync_program_admissions_from_opening(opening_req, actor=request.user)

            # Stage 5: Auto-generate verifiable FINAL License Certificate in Vault + My Library (preserves INITIAL as SUPERSEDED_BY_FINAL)
            final_doc = request.FILES.get('ministerial_license_file')
            if final_doc:
                f_ok, f_err = _validate_opening_upload(final_doc)
                if not f_ok:
                    final_doc = None
            from .models import HigherEducationLicense
            from .license_vault_views import sync_opening_request_license
            sync_opening_request_license(
                opening_req,
                HigherEducationLicense.LicenseType.FINAL,
                actor=request.user,
                request=request,
                uploaded_doc=final_doc,
            )

            SovereignTransaction.objects.create(
                reference_number=f"SOV-LIC-{opening_req.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                sender=request.user,
                sending_authority='معالي وزير التعليم العالي والبحث العلمي',
                receiving_authority=f"جامعة {opening_req.institution.name} + مجلس الاعتماد + الإدارة العامة للقبول والتنسيق",
                subject=f"القرار الوزاري بالترخيص النهائي بافتتاح ({opening_req.proposed_name}) — {lic_num}",
                description=f"طاقة استيعابية معتمدة: ({seat_cap}) مقعداً. {opening_req.ministerial_license_notes}",
                status=SovereignTransaction.TransactionStatus.APPROVED,
            )

            recipients = _dedupe_users(
                _get_university_users(opening_req.institution)
                + get_chairman_users()
                + _get_active_users([
                    User.Roles.MOHE_ADMISSIONS_DIRECTOR,
                    User.Roles.MOHE_EDUCATIONAL_SECTOR,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.DG_ACCREDITATION,
                    User.Roles.COUNCIL_SECRETARY,
                ])
            )
            for u in recipients:
                send_notification(
                    user=u,
                    title=f"صدور القرار الوزاري بالترخيص النهائي بافتتاح ({opening_req.proposed_name}) — {lic_num}",
                    message=(
                        f"أصدر معالي وزير التعليم العالي القرار الوزاري رقم ({lic_num}) بالترخيص النهائي بافتتاح "
                        f"({opening_req.proposed_name}) في جامعة ({opening_req.institution.name}) بطاقة استيعابية "
                        f"({seat_cap}) مقعداً، وإخطار الإدارة العامة للقبول والتنسيق الموحد للتفعيل."
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )

            record_audit_log(
                user=request.user,
                action='OPENING_STAGE6_MINISTERIAL_LICENSE_ISSUED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"صدور الترخيص الوزاري النهائي ({lic_num}) لـ ({opening_req.proposed_name}) بطاقة استيعابية ({seat_cap}) مقعداً.",
                request=request,
            )

        messages.success(
            request,
            f"تم إصدار القرار الوزاري بالترخيص النهائي ({lic_num}) وتحديد الطاقة الاستيعابية ({seat_cap} مقعداً) "
            f"وإخطار الإدارة العامة للقبول والتنسيق والجامعة ومجلس الاعتماد بنجاح."
        )

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# STAGE 6 (C): UNIFIED ADMISSIONS PORTAL ACTIVATION & POST-LICENSE STATUS MANAGEMENT
# ==============================================================================

@login_required
def opening_admissions_activate(request, pk):
    """
    Stage 6 (C): STRICTLY MOHE_ADMISSIONS_DIRECTOR confirms activation of the licensed College/Program
    and its approved seat capacity inside the Unified Electronic Admissions & Coordination Portal.
    """
    if not _is_admissions_director_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: تفعيل البرنامج/الكلية في بوابة التنسيق الموحد مخصص حصراً لمدير عام القبول والتسجيل والتنسيق الموحد.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_6_LICENSED:
        return HttpResponseForbidden("لا يمكن التفعيل في بوابة التنسيق الموحد قبل صدور القرار الوزاري بالترخيص النهائي.")
    if opening_req.license_status != OpeningRequest.LicenseStatus.ACTIVE:
        return HttpResponseForbidden("لا يمكن تفعيل القبول لترخيص موقوف أو مسحوب حالياً.")

    if request.method == 'POST':
        portal_code = request.POST.get('admissions_portal_code', '').strip() or f"UAP-{timezone.now().year}-{opening_req.pk:04d}"
        notes = request.POST.get('admissions_notes', '').strip()

        with transaction.atomic():
            opening_req.admissions_activated = True
            opening_req.admissions_portal_code = portal_code
            opening_req.admissions_notes = notes or f"تم التفعيل الفعلي في بوابة التنسيق الموحد بسعة ({opening_req.approved_seat_capacity}) مقعداً."
            opening_req.admissions_activated_by = request.user
            opening_req.admissions_activated_at = timezone.now()
            opening_req.save()

            from .license_vault_views import sync_opening_license_post_updates
            sync_opening_license_post_updates(opening_req)

            from apps.decisions.mohe_caqa_sync import sync_program_admissions_from_opening
            sync_program_admissions_from_opening(opening_req, actor=request.user)

            for u in _dedupe_users(_get_university_users(opening_req.institution) + _get_active_users([User.Roles.MINISTER])):
                send_notification(
                    user=u,
                    title=f"تفعيل «{opening_req.proposed_name}» في بوابة التنسيق والقبول الموحد ({portal_code})",
                    message=(
                        f"فعّلت الإدارة العامة للقبول والتسجيل والتنسيق الموحد الكيان المرخص «{opening_req.proposed_name}» "
                        f"برمز بوابة التنسيق ({portal_code}) وطاقة استيعابية ({opening_req.approved_seat_capacity} مقعداً)."
                    ),
                    url=f"/institutions/opening/{opening_req.pk}/",
                )
            record_audit_log(
                user=request.user,
                action='OPENING_STAGE6C_ADMISSIONS_ACTIVATED',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"تفعيل بوابة التنسيق الموحد برمز ({portal_code}) وسعة ({opening_req.approved_seat_capacity}) للطلب ({opening_req.request_number}).",
                request=request,
            )
        messages.success(request, f"تم تفعيل «{opening_req.proposed_name}» في بوابة التنسيق والقبول الموحد برمز ({portal_code}) بنجاح.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


@login_required
def opening_manage_license_status(request, pk):
    """
    Post-License Regulatory Governance (STRICTLY H.E. MINISTER):
    Allows adjusting approved seat capacity, suspending student admissions (ADMISSIONS_SUSPENDED),
    re-activating (ACTIVE), or permanently revoking the opening license (REVOKED) with full audit & notifications.
    """
    if not _is_minister_actor(request.user):
        return HttpResponseForbidden("غير مصرح لك: إدارة حالة الترخيص النهائي (تعديل السعة / إيقاف القبول / سحب الترخيص) مخصصة حصراً لمعالي وزير التعليم العالي.")

    opening_req = get_object_or_404(OpeningRequest.objects.select_related('institution'), pk=pk)
    if opening_req.stage != OpeningRequest.Stage.STAGE_6_LICENSED:
        return HttpResponseForbidden("لا يمكن إدارة حالة الترخيص إلا للكيانات الصادر لها ترخيص وزاري نهائي.")

    if request.method == 'POST':
        new_status = request.POST.get('license_status', opening_req.license_status).strip()
        new_cap_str = request.POST.get('approved_seat_capacity', '').strip()
        reason = request.POST.get('license_status_reason', '').strip()

        if new_status not in dict(OpeningRequest.LicenseStatus.choices):
            messages.error(request, "حالة الترخيص المختارة غير صالحة.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)
        if not reason:
            messages.error(request, "يرجى ذكر المبرر النظامي والقرار الوزاري لتحديث حالة أو سعة الترخيص.")
            return redirect('institutions:opening_detail', pk=opening_req.pk)

        with transaction.atomic():
            opening_req.license_status = new_status
            if new_cap_str.isdigit() and int(new_cap_str) > 0:
                opening_req.approved_seat_capacity = int(new_cap_str)
            if new_status != OpeningRequest.LicenseStatus.ACTIVE:
                opening_req.admissions_activated = False
            opening_req.license_status_reason = reason
            opening_req.license_status_updated_by = request.user
            opening_req.license_status_updated_at = timezone.now()
            opening_req.save()

            from .license_vault_views import sync_opening_license_post_updates
            sync_opening_license_post_updates(opening_req)

            from apps.decisions.mohe_caqa_sync import sync_ministry_license_sanction_to_caqa
            sync_ministry_license_sanction_to_caqa(
                opening_req=opening_req,
                new_status=new_status,
                reason=reason,
                actor=request.user,
                request=request,
            )

            st_label = opening_req.get_license_status_display()
            SovereignTransaction.objects.create(
                reference_number=f"SOV-LIC-MOD-{opening_req.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                sender=request.user,
                sending_authority='معالي وزير التعليم العالي والبحث العلمي',
                receiving_authority=f"جامعة {opening_req.institution.name} + الإدارة العامة للقبول والتنسيق + مجلس الاعتماد",
                subject=f"تحديث حالة/سعة ترخيص ({opening_req.proposed_name}) — {st_label}",
                description=f"الحالة الجديدة: {st_label} | السعة: ({opening_req.approved_seat_capacity}) مقعداً. المبررات: {reason}",
                status=SovereignTransaction.TransactionStatus.APPROVED,
            )

            for u in _dedupe_users(
                _get_university_users(opening_req.institution)
                + _get_active_users([User.Roles.MOHE_ADMISSIONS_DIRECTOR, User.Roles.MOHE_EDUCATIONAL_SECTOR, User.Roles.COUNCIL_SECRETARY])
                + get_chairman_users()
            ):
                send_notification(
                    user=u,
                    title=f"تحديث وزاري لحالة ترخيص «{opening_req.proposed_name}»: {st_label}",
                    message=f"أصدر معالي الوزير قراراً بتحديث حالة ترخيص ({opening_req.ministerial_license_number}) إلى [{st_label}] بسعة ({opening_req.approved_seat_capacity}) مقعداً. السبب: {reason}",
                    url=f"/institutions/opening/{opening_req.pk}/",
                )
            record_audit_log(
                user=request.user,
                action=f'OPENING_LICENSE_STATUS_{new_status}',
                target_model='OpeningRequest',
                target_id=opening_req.pk,
                details=f"تحديث حالة الترخيص ({opening_req.ministerial_license_number}) إلى ({new_status}) وسعة ({opening_req.approved_seat_capacity}). السبب: {reason}",
                request=request,
            )
        messages.success(request, f"تم تحديث حالة الترخيص النهائي إلى ({st_label}) وسعة ({opening_req.approved_seat_capacity} مقعداً) وإشعار كافة الجهات.")

    return redirect('institutions:opening_detail', pk=opening_req.pk)


# ==============================================================================
# SECURE DOCUMENT VIEWERS (CORE DOCS + PER-INDICATOR EVIDENCES)
# ==============================================================================

@login_required
def opening_evidence_view(request, response_pk):
    resp = get_object_or_404(OpeningIndicatorResponse.objects.select_related('opening_request'), pk=response_pk)
    if not _can_view_opening_request(request.user, resp.opening_request):
        return HttpResponseForbidden("غير مصرح لك بعرض هذا الشاهد.")
    if not resp.evidence_file or not os.path.exists(resp.evidence_file.path):
        raise Http404("ملف الشاهد غير متوفر.")
    return FileResponse(
        open(resp.evidence_file.path, 'rb'),
        as_attachment=(request.GET.get('download') == '1'),
        filename=os.path.basename(resp.evidence_file.path),
    )


@login_required
def opening_core_doc_view(request, pk, doc_field):
    allowed_fields = {
        'university_council_decree_file',
        'feasibility_study_file',
        'curriculum_nars_file',
        'faculty_equipment_file',
        'bank_guarantee_file',
        'bylaws_statute_file',
        'premises_ownership_file',
        'fee_receipt_file',
        'conditional_fulfillment_file',
    }
    if doc_field not in allowed_fields:
        raise Http404("نوع الوثيقة غير صحيح.")
    opening_req = get_object_or_404(OpeningRequest, pk=pk)
    if not _can_view_opening_request(request.user, opening_req):
        return HttpResponseForbidden("غير مصرح لك بعرض هذه الوثيقة.")
    f = getattr(opening_req, doc_field, None)
    if not f or not os.path.exists(f.path):
        raise Http404("الوثيقة غير متوفرة.")
    return FileResponse(
        open(f.path, 'rb'),
        as_attachment=(request.GET.get('download') == '1'),
        filename=os.path.basename(f.path),
    )
