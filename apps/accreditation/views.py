import hashlib
import os
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.http import Http404, FileResponse, HttpResponseForbidden
from django.core.exceptions import ValidationError

from .models import (
    AccreditationApplication,
    StageChoices,
    ApplicationStatus,
    SelfStudyReport,
    SelfStudyIndicatorResponse,
    EvidenceDocument,
    DeskReviewEvaluation,
    DeskReviewChecklistItem,
    ReviewTeam,
    ReviewTeamMember,
    IndicatorEvaluationScore,
    ExternalReviewReport,
    ApplicationStatusHistory,
    ConflictOfInterestDeclaration,
    GrievanceAppeal,
    SecretariatAssessmentComparisonReport,
    SecretariatHubState,
)
from .workflow import WorkflowEngine
from apps.standards.models import (
    StandardCategory,
    StandardIndicator,
    AccreditationTrackType,
    RubricEvaluationLevel,
    StandardVersion,
)
from apps.institutions.models import Institution, AcademicProgram
from apps.accounts.models import User, record_audit_log, send_notification, notify_institution, notify_role
from apps.operations.models import Invoice, FeeSchedule
from apps.operations.services import notify_invoice_issued

ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'png', 'jpg', 'jpeg', 'zip'}
FORBIDDEN_EXTENSIONS = {'exe', 'bat', 'sh', 'cmd', 'js', 'php', 'py', 'vbs', 'msi', 'scr', 'html', 'htm', 'svg'}


def _validate_uploaded_file(uploaded_file):
    """Validates file extension against security whitelist/blacklist. Returns (is_ok, error_message)."""
    if not uploaded_file:
        return True, None
    ext = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
    if ext in FORBIDDEN_EXTENSIONS or ext not in ALLOWED_EXTENSIONS:
        return False, f"الملف المرفق بصيغة غير مقبولة أمنياً (.{ext}). الصيغ المسموحة: PDF, Word, Excel, PowerPoint, صور, ZIP."
    return True, None


def _verify_tenant_access(request, application):
    """
    Prevents cross-institution/cross-college access AND strictly isolates
    GRIEVANCE_COMMITTEE_MEMBER (القاضي / رئيس لجنة التظلمات المستقلة) from the evaluation cycle.
    """
    if request.user.role == User.Roles.GRIEVANCE_COMMITTEE_MEMBER and not request.user.is_superuser:
        return False
    if request.user.role in [
        User.Roles.INSTITUTION_OFFICER,
        User.Roles.UNIVERSITY_PRESIDENT,
        User.Roles.COLLEGE_DEAN,
        User.Roles.COLLEGE_QUALITY_OFFICER,
    ]:
        # Strict Fail-Closed: university roles with no institution assigned are denied!
        if not request.user.institution_id or application.institution_id != request.user.institution_id:
            return False
        if request.user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            eff_college = application.effective_college
            if eff_college:
                is_designated = (
                    (request.user.college_id and eff_college.id == request.user.college_id) or
                    (request.user.role == User.Roles.COLLEGE_DEAN and eff_college.dean_user_id == request.user.id) or
                    (request.user.role == User.Roles.COLLEGE_QUALITY_OFFICER and eff_college.quality_officer_user_id == request.user.id) or
                    (application.applicant_user_id == request.user.id)
                )
                if not is_designated:
                    return False
            else:
                # Whole-university institutional application: only allowed for college roles if single-college or applicant
                is_single = getattr(application.institution, 'is_single_college', False)
                if not is_single and application.applicant_user_id != request.user.id:
                    return False
    return True


def _verify_reviewer_access(request, application):
    """Ensures reviewer is explicitly assigned to this panel AND Secretariat has dispatched the assignment."""
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        if not hasattr(application, 'review_team'):
            return False
        is_chair = application.review_team.chairperson_id == request.user.id
        is_member = application.review_team.members.filter(user=request.user).exists()
        if not (is_chair or is_member):
            return False
        # Secretariat Central Broker Gate: hidden while TEAM_ASSIGNED_AT_SEC (before Secretariat dispatches)
        hub = getattr(application, 'secretariat_hub', None)
        if hub and hub.desk_status == SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC:
            return False
        return True
    return True


def _verify_reviewer_coi_clean(request, application):
    """Ensures an external reviewer has signed a ConflictOfInterestDeclaration without conflict before accessing dossier/evidence."""
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        coi = ConflictOfInterestDeclaration.objects.filter(
            application=application,
            reviewer=request.user
        ).first()
        if not coi or coi.is_conflict_acknowledged:
            return False
    return True


def _filter_apps_for_user(request, applications):
    """Applies strict multi-tenant & reviewer-assignment filtering on application list views."""
    from django.db.models import Q

    user = request.user
    if user.role == User.Roles.GRIEVANCE_COMMITTEE_MEMBER and not user.is_superuser:
        return applications.none()
    if user.is_institution_rep:
        if not user.institution_id:
            return applications.none()
        applications = applications.filter(institution_id=user.institution_id)
        if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            if user.college_id:
                applications = applications.filter(
                    Q(college_id=user.college_id) | Q(program__college_id=user.college_id) | Q(applicant_user_id=user.id)
                ).distinct()
            else:
                applications = applications.filter(applicant_user_id=user.id)
    elif user.role == User.Roles.EXTERNAL_REVIEWER and not user.is_staff:
        applications = applications.filter(
            Q(review_team__chairperson=user) | Q(review_team__members__user=user)
        ).exclude(
            secretariat_hub__desk_status=SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
        ).distinct()
    return applications


@login_required
def institutional_list(request):
    if request.user.role == User.Roles.GRIEVANCE_COMMITTEE_MEMBER and not request.user.is_superuser:
        return HttpResponseForbidden(
            "غير مصرح لك: رئيس وأعضاء لجنة التظلمات المستقلة (الهيئات المستقلة) معزولون تماماً عن دورة التقييم والاعتماد."
        )
    applications = AccreditationApplication.objects.filter(
        track=AccreditationTrackType.INSTITUTIONAL
    ).select_related('institution', 'college', 'applicant_user').order_by('-created_at')

    applications = _filter_apps_for_user(request, applications)

    can_create_app = (
        request.user.role == User.Roles.INSTITUTION_OFFICER
        or (
            request.user.role == User.Roles.COLLEGE_QUALITY_OFFICER
            and request.user.institution_id
            and getattr(request.user.institution, 'is_single_college', False)
        )
    )
    context = {
        'applications': applications,
        'track_title': 'طلبات الاعتماد المؤسسي للجامعات',
        'track_type': AccreditationTrackType.INSTITUTIONAL,
        'can_create_app': can_create_app,
    }
    return render(request, 'accreditation/application_list.html', context)


@login_required
def programmatic_list(request):
    if request.user.role == User.Roles.GRIEVANCE_COMMITTEE_MEMBER and not request.user.is_superuser:
        return HttpResponseForbidden(
            "غير مصرح لك: رئيس وأعضاء لجنة التظلمات المستقلة (الهيئات المستقلة) معزولون تماماً عن دورة التقييم والاعتماد."
        )
    applications = AccreditationApplication.objects.filter(
        track__in=[AccreditationTrackType.PROGRAMMATIC, AccreditationTrackType.MEDICAL_PROGRAMMATIC]
    ).select_related('institution', 'college', 'program__college', 'applicant_user').order_by('-created_at')

    applications = _filter_apps_for_user(request, applications)

    can_create_app = request.user.role in [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER]
    context = {
        'applications': applications,
        'track_title': 'طلبات الاعتماد البرامجي التخصصي',
        'track_type': AccreditationTrackType.PROGRAMMATIC,
        'can_create_app': can_create_app,
    }
    return render(request, 'accreditation/application_list.html', context)

@login_required
def application_create(request):
    """
    Phase 1 - Step 1:
    STRICTLY restricted to Quality Officers ONLY (COLLEGE_QUALITY_OFFICER or INSTITUTION_OFFICER).
    Creates the application, selects track/college/program, and sends the application report:
    - Multi-college university (linked to a college) -> College Dean (PENDING_DEAN_APPROVAL)
    - Single-college private university or university-wide -> University President directly (PENDING_PRESIDENT_APPROVAL)
    """
    from .phase1_views import is_authorized_quality_officer, dispatch_quality_officer_submission
    from apps.institutions.models import College

    if not is_authorized_quality_officer(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنشاء وتحديد نوع طلب الاعتماد في المرحلة الأولى مخصص حصراً لمسؤول الجودة (مسؤول وحدة جودة الكلية أو عميد مركز الجودة بالجامعة)."
        )

    institution = request.user.institution
    is_college_qo = (request.user.role == User.Roles.COLLEGE_QUALITY_OFFICER)
    user_college = request.user.college if is_college_qo else None

    default_track = request.GET.get(
        'track',
        AccreditationTrackType.PROGRAMMATIC if is_college_qo else AccreditationTrackType.INSTITUTIONAL
    )
    preselected_program_id = request.GET.get('program', '')

    if request.method == 'POST':
        selected_track = request.POST.get('track', '').strip()
        program_id = request.POST.get('program', '').strip()
        college_id = request.POST.get('college', '').strip()
        academic_year = request.POST.get('academic_year', '2025/2026').strip()
        contact_name = request.POST.get('contact_person_name', '').strip() or (request.user.get_full_name() or request.user.username)
        contact_phone = request.POST.get('contact_phone', '').strip() or request.user.phone
        contact_email = request.POST.get('contact_email', '').strip() or request.user.email
        notes = request.POST.get('notes', '').strip()
        license_file = request.FILES.get('initial_license_document')
        selected_license_id = request.POST.get('selected_license_id', '').strip()

        linked_license = None
        if selected_license_id:
            from apps.institutions.models import HigherEducationLicense
            from apps.institutions.license_vault_views import get_scoped_licenses_queryset
            if not selected_license_id.isdigit():
                messages.error(request, "معرّف شهادة الترخيص المختارة غير صالح.")
                return redirect('accreditation:application_create')
            linked_license = get_scoped_licenses_queryset(request.user, institution=institution).filter(
                pk=int(selected_license_id)
            ).first()
            if not linked_license:
                messages.error(request, "شهادة الترخيص المختارة غير موجودة ضمن نطاق مؤسستك أو كليتك.")
                return redirect('accreditation:application_create')
            if linked_license.license_type == HigherEducationLicense.LicenseType.INITIAL:
                messages.error(
                    request,
                    f"حظر نظامي (قانون 13/2005): الترخيص المختار ({linked_license.license_number}) هو «ترخيص أولي (مبدئي) للتجهيز فقط»، "
                    "ولا يجوز تقديم طلب اعتماد أكاديمي بترخيص أولي؛ يُشترط اختيار «ترخيص نهائي ساري»."
                )
                return redirect('accreditation:application_create')
            if linked_license.status != HigherEducationLicense.LicenseStatus.ACTIVE:
                messages.error(
                    request,
                    f"لا يمكن ربط الترخيص ({linked_license.license_number}) بطلب الاعتماد لأن حالته الحالية هي ({linked_license.get_status_display()})."
                )
                return redirect('accreditation:application_create')

        if selected_track not in dict(AccreditationTrackType.choices):
            messages.error(request, "يرجى اختيار نوع ومسار اعتماد صحيح.")
            return redirect('accreditation:application_create')

        program = None
        selected_college = user_college

        if selected_track in [AccreditationTrackType.PROGRAMMATIC, AccreditationTrackType.MEDICAL_PROGRAMMATIC]:
            if not program_id:
                messages.error(request, "يجب اختيار البرنامج الأكاديمي عند تحديد مسار الاعتماد البرامجي.")
                return redirect('accreditation:application_create')
            program = get_object_or_404(AcademicProgram.objects.select_related('college'), pk=program_id)
            if program.college.institution_id != institution.id:
                return HttpResponseForbidden("غير مصرح لك بتقديم طلب لبرنامج يتبع جامعة أخرى.")
            if is_college_qo and user_college and program.college_id != user_college.id:
                return HttpResponseForbidden("غير مصرح لك بتقديم طلب لبرنامج يتبع كلية أخرى.")
            # Phase 2 Interoperability Gate 1: Block programs with suspended admissions or revoked license
            if program.is_admissions_blocked:
                messages.error(
                    request,
                    f"حظر نظامي (التكامل بين الوزارة والمجلس): لا يمكن التقدم للاعتماد البرامجي للبرنامج «{program.name}» "
                    f"لأن حالته الحالية في بوابة القبول والتنسيق هي ({program.get_admissions_status_display()})."
                )
                return redirect('accreditation:application_create')
            # Phase 2 Interoperability Gate 2: Validate program's linked Higher Education License
            from apps.institutions.models import HigherEducationLicense
            if program.linked_license_id:
                prog_lic = program.linked_license
                if prog_lic.license_type == HigherEducationLicense.LicenseType.INITIAL:
                    messages.error(
                        request,
                        f"حظر نظامي (قانون 13/2005): البرنامج «{program.name}» مرتبط بترخيص أولي ({prog_lic.license_number}) للتجهيز فقط؛ "
                        "يُشترط صدور ترخيص وزاري نهائي ساري قبل التقدم للاعتماد الأكاديمي."
                    )
                    return redirect('accreditation:application_create')
                if prog_lic.status != HigherEducationLicense.LicenseStatus.ACTIVE:
                    messages.error(
                        request,
                        f"حظر نظامي: الترخيص الوزاري للبرنامج «{program.name}» ({prog_lic.license_number}) غير ساري حالياً "
                        f"({prog_lic.get_status_display()})، ولا يجوز التقدم للاعتماد قبل تسوية وضعه مع الوزارة."
                    )
                    return redirect('accreditation:application_create')
                if not linked_license:
                    linked_license = prog_lic
            elif not linked_license:
                # Check if vault licenses exist specifically for this program — if ALL are INITIAL or non-ACTIVE, block!
                prog_vault_qs = HigherEducationLicense.objects.filter(program=program)
                if prog_vault_qs.exists():
                    active_final = prog_vault_qs.filter(
                        license_type=HigherEducationLicense.LicenseType.FINAL,
                        status=HigherEducationLicense.LicenseStatus.ACTIVE,
                    ).first()
                    if active_final:
                        linked_license = active_final
                    else:
                        messages.error(
                            request,
                            f"حظر نظامي (قانون 13/2005): لا يملك البرنامج «{program.name}» ترخيصاً وزارياً نهائياً سارياً في خزنة التراخيص؛ "
                            "يُشترط استكمال الترخيص النهائي الساري قبل التقدم للاعتماد الأكاديمي."
                        )
                        return redirect('accreditation:application_create')
            selected_college = program.college
        else:
            # Institutional track: ALWAYS comprehensive for the entire University as a whole (شامل للجامعة ككل)
            if is_college_qo and not getattr(institution, 'is_single_college', False):
                return HttpResponseForbidden(
                    "غير مصرح لك: طلب الاعتماد المؤسسي الشامل للجامعة ككل يقدمه مسؤول جودة الجامعة (مركز التطوير وضمان الجودة بالجامعة)؛ "
                    "صلاحية مسؤول جودة الكلية تقتصر على البرامج الأكاديمية التابعة لكليته."
                )
            selected_college = None
            program = None

        # Generate unique application number
        count = AccreditationApplication.objects.count() + 1
        if selected_track == AccreditationTrackType.INSTITUTIONAL:
            prefix = 'INST'
        elif selected_track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
            prefix = 'MED'
        else:
            prefix = 'PROG'
        app_number = f"CAQA-{prefix}-2026-{count:04d}"
        while AccreditationApplication.objects.filter(application_number=app_number).exists():
            count += 1
            app_number = f"CAQA-{prefix}-2026-{count:04d}"

        from apps.standards.models import AcademicSector
        if selected_track == AccreditationTrackType.INSTITUTIONAL:
            target_sector = AcademicSector.GENERAL
        elif selected_track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
            target_sector = AcademicSector.MEDICAL_HEALTH
        elif program:
            target_sector = getattr(program, 'academic_sector', AcademicSector.GENERAL)
            if target_sector == AcademicSector.GENERAL and program.degree_level in ('MASTER', 'PHD'):
                target_sector = AcademicSector.POSTGRADUATE
        else:
            target_sector = AcademicSector.GENERAL

        active_version = StandardVersion.resolve_active_for(selected_track, target_sector)

        is_save_draft = 'save_draft' in request.POST

        with transaction.atomic():
            app = AccreditationApplication.objects.create(
                application_number=app_number,
                track=selected_track,
                institution=institution,
                college=selected_college,
                program=program,
                standard_version=active_version,
                applicant_user=request.user,
                academic_year=academic_year,
                current_stage=StageChoices.STAGE_1,
                status=ApplicationStatus.DRAFT,
                contact_person_name=contact_name,
                contact_phone=contact_phone,
                contact_email=contact_email,
                notes=notes,
                initial_license_document=license_file or (linked_license.license_document_file if (linked_license and linked_license.license_document_file) else None),
                linked_license=linked_license,
            )

            SelfStudyReport.objects.create(
                application=app,
                executive_summary="يجري حالياً إعداد الملخص التنفيذي للدراسة الذاتية من قبل اللجان الداخلية للمؤسسة...",
                internal_committee_names=f"مسؤول الجودة: {request.user.get_full_name() or request.user.username}",
            )

            record_audit_log(
                user=request.user,
                action='APPLICATION_DRAFT_CREATED',
                target_model='AccreditationApplication',
                target_id=app.pk,
                details=f"إنشاء طلب اعتماد ({app.application_number}) لمؤسسة ({institution.name})",
                request=request
            )

            if not is_save_draft:
                _, dispatch_msg = dispatch_quality_officer_submission(app, request.user, request=request)
                messages.success(request, dispatch_msg)
            else:
                messages.success(
                    request,
                    f"تم حفظ مسودة طلب الاعتماد برقم ({app.application_number}). يمكنك مراجعة تقرير الطلب وإرساله لعميد الكلية / رئيس الجامعة في أي وقت."
                )

        return redirect('accreditation:application_report', pk=app.pk)

    institutions = Institution.objects.filter(pk=institution.pk)
    if is_college_qo and user_college:
        colleges = College.objects.filter(pk=user_college.pk)
        programs = AcademicProgram.objects.filter(college=user_college).select_related('college__institution')
    else:
        colleges = College.objects.filter(institution=institution)
        programs = AcademicProgram.objects.filter(college__institution=institution).select_related('college__institution')

    from apps.institutions.license_vault_views import get_scoped_licenses_queryset
    usable_final_licenses = get_scoped_licenses_queryset(
        request.user, institution=institution, college=user_college, only_usable_final=True
    )

    context = {
        'default_track': default_track,
        'preselected_program_id': preselected_program_id,
        'institution': institution,
        'institutions': institutions,
        'colleges': colleges,
        'user_college': user_college,
        'is_college_qo': is_college_qo,
        'is_single_college': getattr(institution, 'is_single_college', False),
        'programs': programs,
        'usable_final_licenses': usable_final_licenses,
        'tracks': AccreditationTrackType.choices,
    }
    return render(request, 'accreditation/application_create.html', context)

@login_required
def application_detail(request, pk):
    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'program', 'applicant_user', 'standard_version'
        ),
        pk=pk
    )
    
    # Enforce Object-level permissions
    if not _verify_tenant_access(request, application):
        messages.error(request, "وصول محجوب: لا يحق لك الاطلاع على طلبات اعتماد خاصة بمؤسسة أو كلية أخرى.")
        return redirect('core_dashboard')

    if application.is_phase1_in_progress:
        from .phase1_views import verify_phase1_report_access
        if not verify_phase1_report_access(request.user, application):
            return HttpResponseForbidden(
                "غير مصرح لك بالاطلاع على ملف هذا الطلب في المرحلة الأولى؛ الصلاحية محصورة بالمستهدفين المعنيين فقط."
            )

    if not _verify_reviewer_access(request, application):
        messages.error(request, "غير مصرح لك: لست عضواً في لجنة المحكمين المكلفة بهذا الملف.")
        return redirect('core_dashboard')

    ssr, _ = SelfStudyReport.objects.get_or_create(
        application=application,
        defaults={'executive_summary': 'تقرير الدراسة الذاتية قيد الإعداد', 'internal_committee_names': 'لجنة الجودة'}
    )
    
    evidences = application.evidences.select_related('indicator__category').all()
    desk_review = application.desk_reviews.last()
    review_team = getattr(application, 'review_team', None)
    site_visit = getattr(application, 'site_visit', None)
    external_report = getattr(application, 'external_report', None)
    council_decision = getattr(application, 'council_decision', None)
    status_history = application.status_history.select_related('changed_by').all()[:8]
    grievances = application.grievances.all()

    # Reviewer COI & Secretariat Dossier Dispatch check (strictly hidden from institutions)
    from .phase1_views import is_authorized_quality_officer, is_authorized_university_president
    from .phase2_views import (
        is_assigned_chairperson,
        is_assigned_team_member,
        is_dossier_dispatched,
        is_initial_visit_plan_dispatched_to_chair,
    )

    reviewer_coi = None
    is_panel_chair = is_assigned_chairperson(request.user, application)
    is_panel_member = is_assigned_team_member(request.user, application) and not is_panel_chair
    dossier_dispatched = is_dossier_dispatched(application)
    visit_plan_ready = is_initial_visit_plan_dispatched_to_chair(application)
    reviewer_can_view_dossier = True

    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        reviewer_coi = ConflictOfInterestDeclaration.objects.filter(application=application, reviewer=request.user).first()
        coi_is_clean = bool(reviewer_coi and not reviewer_coi.is_conflict_acknowledged)
        reviewer_can_view_dossier = bool(coi_is_clean and dossier_dispatched)
        if not reviewer_can_view_dossier:
            # Strictly hide confidential SSR summary, evidences, and reports before clean COI + dossier dispatch
            evidences = application.evidences.none()
            external_report = None
            desk_review = None

    final_evaluation_report = getattr(application, 'final_evaluation_report', None)
    improvement_cycle = None
    if council_decision:
        from apps.surveillance.models import ImprovementSurveillanceCycle
        improvement_cycle = ImprovementSurveillanceCycle.objects.filter(decision=council_decision).first()

    from .guidance_engine import get_contextual_guidance
    guidance = get_contextual_guidance(request.user, application)
    latest_invoice = application.invoices.order_by('-issued_at').first()

    is_quality_officer_for_app = is_authorized_quality_officer(request.user, application)
    is_president_for_app = is_authorized_university_president(request.user, application)

    context = {
        'app': application,
        'ssr': ssr if reviewer_can_view_dossier else None,
        'evidences_count': evidences.count(),
        'desk_review': desk_review,
        'review_team': review_team,
        'site_visit': site_visit,
        'external_report': external_report,
        'final_evaluation_report': final_evaluation_report if reviewer_can_view_dossier else None,
        'council_decision': council_decision,
        'improvement_cycle': improvement_cycle,
        'status_history': status_history,
        'grievances': grievances,
        'reviewer_coi': reviewer_coi,
        'stages': StageChoices.choices,
        'guidance': guidance,
        'latest_invoice': latest_invoice,
        # Exact scoped RBAC flags for the 7-stage template
        'is_institution_rep': request.user.is_institution_rep,
        'is_quality_officer_for_app': is_quality_officer_for_app,
        'is_president_for_app': is_president_for_app,
        'is_panel_chair': is_panel_chair,
        'is_panel_member': is_panel_member,
        'dossier_dispatched': dossier_dispatched,
        'visit_plan_ready': visit_plan_ready,
        'reviewer_can_view_dossier': reviewer_can_view_dossier,
    }
    return render(request, 'accreditation/application_detail.html', context)

@login_required
def self_study_edit(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY the Quality Officer (COLLEGE_QUALITY_OFFICER or INSTITUTION_OFFICER) of that institution/college
    may create, edit, and submit the Self-Study Report (SSR).
    """
    from .phase1_views import is_authorized_quality_officer, get_dg_accreditation_users
    from .phase2_views import get_council_secretary_users

    application = get_object_or_404(AccreditationApplication, pk=pk)

    if not is_authorized_quality_officer(request.user, application):
        if request.method == 'POST':
            return HttpResponseForbidden(
                "غير مصرح لك: إنشاء وتعبئة وإرسال التقييم الذاتي مخصص حصراً لمسؤول جودة الكلية أو الجامعة."
            )
        return redirect('accreditation:self_study_report_view', pk=application.pk)

    external_mod_statuses = [
        ApplicationStatus.SITE_VISIT_SCHEDULED,
        ApplicationStatus.SITE_VISIT_COMPLETED,
        ApplicationStatus.DRAFT_REPORT_ISSUED,
        ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
        ApplicationStatus.RESPONSE_SUBMITTED,
    ]
    if not application.can_start_self_study and application.status not in external_mod_statuses:
        if request.method == 'POST':
            return HttpResponseForbidden(
                "لا يمكن تعديل أو تسليم التقييم الذاتي قبل موافقة مدير عام الاعتماد وتحديد التكلفة."
            )
        messages.warning(request, "لا يمكن البدء في إعداد التقييم الذاتي قبل موافقة مدير عام الاعتماد والتراخيص وتحديد التكلفة.")
        return redirect('accreditation:application_detail', pk=application.pk)

    ssr, _ = SelfStudyReport.objects.get_or_create(application=application)

    if request.method == 'POST':
        if ssr.is_locked:
            return HttpResponseForbidden(
                "تقرير الدراسة الذاتية مغلق رسمياً بعد التسليم ولا يمكن تعديله إلا بعد فتحه بملاحظة رسمية."
            )

        ssr.executive_summary = request.POST.get('executive_summary', ssr.executive_summary)
        ssr.historical_background = request.POST.get('historical_background', ssr.historical_background)
        ssr.internal_committee_names = request.POST.get('internal_committee_names', ssr.internal_committee_names)
        ssr.methodology = request.POST.get('methodology', ssr.methodology)
        ssr.strengths_overview = request.POST.get('strengths_overview', ssr.strengths_overview)
        ssr.weaknesses_and_challenges = request.POST.get('weaknesses_and_challenges', ssr.weaknesses_and_challenges)

        if 'submit_ssr_officially' in request.POST or 'submit_self_study_official' in request.POST:
            # Check if this is an optional modification following the External Chairperson's discrepancy note
            is_external_modification = application.status in [
                ApplicationStatus.SITE_VISIT_SCHEDULED,
                ApplicationStatus.SITE_VISIT_COMPLETED,
                ApplicationStatus.DRAFT_REPORT_ISSUED,
                ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
                ApplicationStatus.RESPONSE_SUBMITTED,
            ]
            if is_external_modification:
                ssr.is_locked = True
                ssr.save()
                record_audit_log(
                    user=request.user,
                    action='SELF_EVALUATION_MODIFIED_AFTER_EXTERNAL_NOTE',
                    target_model='SelfStudyReport',
                    target_id=ssr.pk,
                    details=f"تعديل وإعادة إرسال التقييم الذاتي استجابةً لملاحظة رئيس فريق التقييم الخارجي ({application.application_number})",
                    request=request
                )
                team = getattr(application, 'review_team', None)
                if team and team.chairperson:
                    send_notification(
                        user=team.chairperson,
                        title=f"تم تعديل التقييم الذاتي بناءً على ملاحظتكم ({application.application_number})",
                        message=(
                            f"قامت مؤسسة ({application.institution.name}) بتعديل وإعادة إرسال التقييم الذاتي "
                            f"للطلب ({application.application_number}) بناءً على ملاحظة عدم التطابق. "
                            f"اضغط لمراجعة التقييم الذاتي المحدّث."
                        ),
                        url=f"/accreditation/{application.pk}/self-study/report/",
                    )
                messages.success(request, "تم حفظ وإرسال التقييم الذاتي المعدّل إلى رئيس فريق التقييم الخارجي بنجاح.")
                return redirect('accreditation:self_study_report_view', pk=application.pk)

            # Require at least 1 evidence document OR completed indicator responses before official SSR submission
            has_evidences = application.evidences.exists()
            has_indicator_responses = SelfStudyIndicatorResponse.objects.filter(report=ssr).exists()
            if not has_evidences and not has_indicator_responses:
                ssr.save()
                messages.warning(
                    request,
                    "تم حفظ المسودة، ولكن لا يمكن التسليم الرسمي للتقييم الذاتي قبل تعبئة المؤشرات أو رفع الشواهد الثبوتية."
                )
                return redirect('accreditation:self_study_indicators_edit', pk=application.pk)

            # Standard Phase 2 submission -> EXCLUSIVELY notifies DG_ACCREDITATION + COUNCIL_SECRETARY
            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.SELF_EVALUATION_SUBMITTED,
                    user=request.user,
                    reason="إرسال التقييم الذاتي والأدلة والشواهد من مسؤول الجودة إلى مدير عام الاعتماد وسكرتارية الأمانة",
                    request=request
                )
                ssr.is_locked = True
                ssr.save()

                record_audit_log(
                    user=request.user,
                    action='SELF_EVALUATION_SUBMITTED',
                    target_model='SelfStudyReport',
                    target_id=ssr.pk,
                    details=f"تسليم تقرير التقييم الذاتي والأدلة والشواهد للطلب ({application.application_number})",
                    request=request
                )

                # Update Secretariat Central Hub (القسم 2: إدارة تقارير الجامعات)
                hub = SecretariatHubState.for_app(application)
                hub.uni_report_status = SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI
                hub.ssr_received_at = timezone.now()
                hub.save(update_fields=['uni_report_status', 'ssr_received_at', 'updated_at'])

                eff_college = application.effective_college
                college_part = f" - {eff_college.name}" if eff_college else ""

                # STRICT NOTIFICATION: EXCLUSIVELY to Unified Council Secretariat (القسم 2) ONLY
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"وصول تقرير التقييم الذاتي والشواهد من جامعة: {application.institution.name}",
                        message=(
                            f"أرسل مسؤول جودة ({application.institution.name}){college_part} التقييم الذاتي (SSR) "
                            f"وبنك الأدلة والشواهد ({application.evidences.count()} شاهد) للطلب رقم ({application.application_number}). "
                            f"يُعرض التقرير في القسم الثاني (إدارة تقارير الجامعات) لإحالته إلى الفحص المكتبي."
                        ),
                        url="/accreditation/secretariat-hub/?section=2",
                    )

                messages.success(
                    request,
                    "تم إرسال التقييم الذاتي والأدلة والشواهد بنجاح إلى سكرتارية الأمانة العامة (القسم الثاني: إدارة تقارير الجامعات)."
                )
            except ValidationError as e:
                messages.error(request, f"تعذر الإرسال: {e.message}")
        else:
            if application.status == ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION:
                try:
                    WorkflowEngine.execute_transition(
                        application=application,
                        target_status=ApplicationStatus.SELF_EVALUATION_IN_PROGRESS,
                        user=request.user,
                        reason="بدء تعبئة مسودة التقييم الذاتي",
                        request=request,
                    )
                except ValidationError:
                    pass
            ssr.save()
            messages.success(request, "تم حفظ مسودة التقييم الذاتي بنجاح.")

        return redirect('accreditation:self_study_report_view', pk=application.pk)

    return render(request, 'accreditation/self_study_form.html', {'app': application, 'ssr': ssr})

@login_required
def evidence_manage(request, pk):
    from .phase1_views import is_authorized_quality_officer

    application = get_object_or_404(AccreditationApplication, pk=pk)

    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك بالوصول لهذا الطلب.")

    # Reviewer guard before dossier dispatch
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        from .phase2_views import is_assigned_team_member, has_clean_coi, is_dossier_dispatched
        if not (_verify_reviewer_access(request, application) and is_assigned_team_member(request.user, application) and has_clean_coi(request.user, application) and is_dossier_dispatched(application)):
            return HttpResponseForbidden("لا يمكن الاطلاع على الشواهد قبل توقيع إقرار النزاهة وإرسال خطة الزيارة والملفات من سكرتارية الأمانة العامة.")

    indicators = application.get_applicable_indicators()

    can_upload = is_authorized_quality_officer(request.user, application)

    if request.method == 'POST':
        if not can_upload:
            return HttpResponseForbidden(
                "غير مصرح لك: رفع الأدلة والشواهد مخصص حصراً لمسؤول جودة الكلية أو الجامعة."
            )

        if hasattr(application, 'self_study_report') and application.self_study_report.is_locked:
            return HttpResponseForbidden(
                "بنك الشواهد مغلق رسمياً بعد تسليم التقييم الذاتي ولا يمكن الإضافة إلا بعد إعادة فتحه."
            )

        indicator_id = request.POST.get('indicator')
        code = request.POST.get('code', '').strip()
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        external_url = request.POST.get('external_url', '').strip()
        doc_file = request.FILES.get('document_file')

        # Security check: File extension validation
        if doc_file:
            ext = doc_file.name.split('.')[-1].lower() if '.' in doc_file.name else ''
            if ext in FORBIDDEN_EXTENSIONS or (ext not in ALLOWED_EXTENSIONS):
                messages.error(request, f"الملف المرفق بصيغة غير مقبولة أمنياً (.{ext}). الصيغ المسموحة: PDF, Word, Excel, صور, ZIP.")
                return redirect('accreditation:evidence_manage', pk=application.pk)

            # Security check: Duplicate file detection using SHA-256
            hasher = hashlib.sha256()
            for chunk in doc_file.chunks():
                hasher.update(chunk)
            file_hash = hasher.hexdigest()

            if EvidenceDocument.objects.filter(application=application, sha256_hash=file_hash).exists():
                messages.warning(request, "تنبيه: هذا الملف تم رفعه مسبقاً بنفس المحتوى الرقمي لهذا الطلب.")

        indicator = get_object_or_404(StandardIndicator.objects.select_related('category'), pk=indicator_id)
        allowed_tracks = [application.track]
        if application.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
            allowed_tracks.append(AccreditationTrackType.PROGRAMMATIC)
        if indicator.category.track not in allowed_tracks:
            messages.error(request, "لا يمكن ربط وثيقة الشاهد بمؤشر ينتمي إلى مسار اعتماد مختلف عن مسار الطلب.")
            return redirect('accreditation:evidence_manage', pk=application.pk)

        evidence = EvidenceDocument.objects.create(
            application=application,
            indicator=indicator,
            code=code or f"EV-{application.evidences.count()+1:03d}",
            title=title,
            description=description,
            external_url=external_url,
            document_file=doc_file,
        )

        record_audit_log(
            user=request.user,
            action='EVIDENCE_UPLOADED',
            target_model='EvidenceDocument',
            target_id=evidence.pk,
            details=f"رفع شاهد جديد: ({evidence.title}) مرتبط بمؤشر ({indicator.code})",
            request=request
        )

        # Synchronize uploaded evidence into My Library (مكتبتي)
        try:
            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()
        except Exception:
            pass

        # Notify ONLY Unified Council Secretariat (المحور المركزي) when evidence is uploaded — no lateral bypass to DGs/SecGen
        from .phase2_views import get_council_secretary_users
        for sec_u in get_council_secretary_users():
            send_notification(
                user=sec_u,
                title=f"رفع شاهد جديد من جامعة ({application.institution.name}): {application.application_number}",
                message=(
                    f"رفع مسؤول جودة ({application.institution.name}) وثيقة الشاهد ({evidence.code}: {evidence.title}) "
                    f"المرتبطة بالمؤشر ({indicator.code}) للطلب ({application.application_number}). "
                    f"إجمالي الشواهد المرفوعة: ({application.evidences.count()})."
                ),
                url="/accreditation/secretariat-hub/?section=2",
            )

        messages.success(request, f"تمت إضافة وثيقة الشاهد: ({title}) وربطها بالمؤشر ({indicator.code}) وحفظها بمكتبتك بنجاح.")
        return redirect('accreditation:evidence_manage', pk=application.pk)

    from .phase2_views import (
        is_assigned_chairperson,
        is_assigned_team_member,
        is_initial_visit_plan_dispatched_to_chair,
    )
    from apps.site_visits.models import SiteVisitSchedule
    selected_indicator_id = request.GET.get('indicator', '').strip()
    filter_indicator_id = request.GET.get('filter_indicator', '').strip()
    evidences = application.evidences.select_related('indicator__category').order_by('-uploaded_at')
    if filter_indicator_id.isdigit():
        evidences = evidences.filter(indicator_id=int(filter_indicator_id))
    is_panel_chair = is_assigned_chairperson(request.user, application)
    is_panel_member = is_assigned_team_member(request.user, application) and not is_panel_chair
    visit_plan_ready = is_initial_visit_plan_dispatched_to_chair(application)
    visit_schedule = SiteVisitSchedule.objects.filter(application=application).first()
    my_assigned_tasks = application.reviewer_tasks.filter(assigned_to=request.user) if is_panel_member else []
    context = {
        'app': application,
        'indicators': indicators,
        'evidences': evidences,
        'selected_indicator_id': selected_indicator_id,
        'filter_indicator_id': filter_indicator_id,
        'can_upload_evidence': can_upload,
        'is_panel_chair': is_panel_chair,
        'is_panel_member': is_panel_member,
        'visit_plan_ready': visit_plan_ready,
        'visit_schedule': visit_schedule,
        'my_assigned_tasks': my_assigned_tasks,
    }
    return render(request, 'accreditation/evidence_manage.html', context)


@login_required
def evidence_edit(request, pk):
    """
    Allows Quality Officers (INSTITUTION_OFFICER / COLLEGE_QUALITY_OFFICER), University President,
    or Admin to EDIT an existing indicator evidence (title, code, description, indicator, external_url, or file).
    """
    evidence = get_object_or_404(EvidenceDocument.objects.select_related('application__institution', 'indicator'), pk=pk)
    application = evidence.application

    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك بالوصول لهذا الطلب.")

    is_owner_officer = (
        request.user.role in [
            User.Roles.INSTITUTION_OFFICER,
            User.Roles.COLLEGE_QUALITY_OFFICER,
            User.Roles.UNIVERSITY_PRESIDENT,
        ]
        and request.user.institution_id == application.institution_id
    )
    is_admin = request.user.is_superuser or request.user.role == User.Roles.ADMIN
    if not (is_owner_officer or is_admin):
        return HttpResponseForbidden("غير مصرح لك بتعديل شواهد هذا الطلب.")

    if hasattr(application, 'self_study_report') and application.self_study_report.is_locked and not is_admin:
        messages.error(request, "لا يمكن تعديل الشواهد بعد تسليم وقفل تقرير التقييم الذاتي رسمياً.")
        return redirect('accreditation:evidence_manage', pk=application.pk)

    if request.method == 'POST':
        indicator_id = request.POST.get('indicator', '').strip()
        code = request.POST.get('code', '').strip()
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        external_url = request.POST.get('external_url', '').strip()
        doc_file = request.FILES.get('document_file')

        if not title:
            messages.error(request, "عنوان الشاهد حقل إلزامي.")
            return redirect('accreditation:evidence_manage', pk=application.pk)

        if indicator_id.isdigit():
            new_ind = get_object_or_404(StandardIndicator, pk=int(indicator_id))
            allowed_tracks = [application.track]
            if application.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
                allowed_tracks.append(AccreditationTrackType.PROGRAMMATIC)
            if new_ind.category.track in allowed_tracks:
                evidence.indicator = new_ind

        if code:
            evidence.code = code
        evidence.title = title
        evidence.description = description
        evidence.external_url = external_url
        if doc_file:
            is_valid_file, file_err = _validate_uploaded_file(doc_file)
            if not is_valid_file:
                messages.error(request, file_err)
                return redirect('accreditation:evidence_manage', pk=application.pk)
            hasher = hashlib.sha256()
            for chunk in doc_file.chunks():
                hasher.update(chunk)
            evidence.sha256_hash = hasher.hexdigest()
            evidence.document_file = doc_file
        evidence.save()

        record_audit_log(
            user=request.user,
            action='EVIDENCE_UPDATED',
            target_model='EvidenceDocument',
            target_id=evidence.pk,
            details=f"تعديل وثيقة الشاهد ({evidence.code}: {evidence.title}) للمؤشر ({evidence.indicator.code})",
            request=request,
        )
        messages.success(request, f"تم تعديل وتحديث وثيقة الشاهد ({evidence.title}) بنجاح.")

    return redirect('accreditation:evidence_manage', pk=application.pk)


@login_required
def evidence_delete(request, pk):
    """
    Deletes an uploaded evidence document for an application.
    Authorized for Institution Officers of that application or Admin.
    """
    evidence = get_object_or_404(EvidenceDocument.objects.select_related('application__institution'), pk=pk)
    application = evidence.application

    if not _verify_tenant_access(request, application):
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('core_dashboard')

    from .phase1_views import is_authorized_quality_officer
    is_owner_officer = (
        is_authorized_quality_officer(request.user, application)
        or (
            request.user.role == User.Roles.UNIVERSITY_PRESIDENT
            and request.user.institution_id
            and request.user.institution_id == application.institution_id
        )
    )
    is_admin = request.user.is_superuser or request.user.role == User.Roles.ADMIN
    is_restricted = request.user.role in [User.Roles.COUNCIL_SECRETARY, User.Roles.BOARD_MEMBER, User.Roles.EXTERNAL_REVIEWER]

    if is_restricted or not (is_owner_officer or is_admin):
        return HttpResponseForbidden("غير مصرح لك بحذف شواهد هذا الطلب.")

    if hasattr(application, 'self_study_report') and application.self_study_report.is_locked and not is_admin:
        messages.error(request, "لا يمكن حذف الشواهد بعد تسليم وقفل تقرير التقييم الذاتي رسمياً.")
        return redirect('accreditation:evidence_manage', pk=application.pk)

    if request.method == 'POST':
        title = evidence.title
        evidence.delete()
        record_audit_log(
            user=request.user,
            action='EVIDENCE_DELETED',
            target_model='EvidenceDocument',
            target_id=pk,
            details=f"حذف وثيقة الشاهد ({title}) للطلب ({application.application_number})",
            request=request
        )
        messages.success(request, f"تم حذف وثيقة الشاهد ({title}) بنجاح.")

    return redirect('accreditation:evidence_manage', pk=application.pk)


@login_required
def evidence_download(request, pk):
    """Secure evidence download enforcing RBAC and COI checks."""
    evidence = get_object_or_404(EvidenceDocument.objects.select_related('application'), pk=pk)
    app = evidence.application

    if not _verify_tenant_access(request, app):
        raise Http404("غير مصرح بالوصول إلى المستند.")
    if not _verify_reviewer_access(request, app):
        raise Http404("غير مصرح بالوصول إلى المستند.")
    if not _verify_reviewer_coi_clean(request, app):
        raise Http404("يجب توقيع إقرار الحيادية وخلو تضارب المصالح أولاً للوصول إلى وثائق الشواهد.")
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        from .phase2_views import is_dossier_dispatched
        if not is_dossier_dispatched(app):
            return HttpResponseForbidden("لا يمكن تحميل أو عرض وثائق الشواهد قبل إرسال الملف من سكرتارية الأمانة العامة.")

    if not evidence.document_file or not os.path.exists(evidence.document_file.path):
        raise Http404("الملف غير متوفر على خادم التخزين.")

    record_audit_log(
        user=request.user,
        action='EVIDENCE_DOWNLOADED',
        target_model='EvidenceDocument',
        target_id=evidence.pk,
        details=f"تنزيل وثيقة الشاهد: {evidence.title}",
        request=request
    )
    as_attach = (request.GET.get('inline') != '1')
    return FileResponse(
        open(evidence.document_file.path, 'rb'),
        as_attachment=as_attach,
        filename=os.path.basename(evidence.document_file.path),
    )

@login_required
def desk_review_process(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY Secretariat (COUNCIL_SECRETARY / سكرتارية الأمانة) performs Desk Review.
    Notifies DG_ACCREDITATION upon completion (DESK_ACCEPTED) or Quality Officer upon deficiency.
    """
    from .phase2_views import is_authorized_council_secretary
    from .phase1_views import get_dg_accreditation_users, get_quality_officers_for_app

    application = get_object_or_404(AccreditationApplication, pk=pk)

    if not is_authorized_council_secretary(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إجراء الفحص المكتبي الشكلي والموضوعي مخصص حصراً لسكرتارية الأمانة."
        )

    desk_review, _ = DeskReviewEvaluation.objects.get_or_create(
        application=application,
        defaults={'reviewer': request.user}
    )

    default_items = [
        ("الترخيص الوزاري وقرارات الإنشاء الرسمية النافذة", "قانون التعليم العالي رقم (13) لسنة 2005 ولائحته التنفيذية", True),
        ("توصيف البرنامج الأكاديمي ومصفوفة نتاجات التعلم المعتمدة", "الدليل الوطني لضمان الجودة والاعتماد الأكاديمي", True),
        ("تقرير الدراسة الذاتية وقرارات لجان الجودة الداخلية", "دليل إجراءات الاعتماد الوطني", True),
        ("سجلات وبيانات أعضاء هيئة التدريس ونصابهم الأكاديمي", "معايير الاعتماد - معيار أعضاء هيئة التدريس", True),
        ("بنك الشواهد والأدلة الرقمية الثبوتية الداعمة للمؤشرات", "دليل إعداد بنك الشواهد", True),
        ("ملاءمة المرافق والقاعات والمعامل السريرية والورش", "معايير البنية التحتية ومصادر التعلم", True),
    ]
    if desk_review.checklist_items.count() == 0:
        for title, ref, mandatory in default_items:
            DeskReviewChecklistItem.objects.create(
                desk_review=desk_review,
                item_title=title,
                regulatory_reference=ref,
                is_mandatory=mandatory,
                status=DeskReviewChecklistItem.ItemStatus.MET
            )

    if request.method == 'POST':
        decision = request.POST.get('decision', '').strip()
        valid_desk_decisions = {
            'UNDER_REVIEW',
            DeskReviewEvaluation.DeskDecision.ACCEPTED,
            DeskReviewEvaluation.DeskDecision.NEEDS_COMPLETION,
            DeskReviewEvaluation.DeskDecision.REJECTED,
        }
        if decision not in valid_desk_decisions:
            messages.error(request, "يرجى اختيار قرار فحص مكتبي صحيح.")
            return redirect('accreditation:desk_review_process', pk=application.pk)

        completeness_raw = request.POST.get('completeness_percentage', '80')
        try:
            completeness_val = max(0, min(100, int(completeness_raw)))
        except (ValueError, TypeError):
            completeness_val = 80
        formal_met = 'formal_criteria_met' in request.POST
        technical_remarks = request.POST.get('technical_remarks', '')
        deficiencies = request.POST.get('deficiencies_requested', '')

        desk_review.decision = decision
        desk_review.completeness_percentage = completeness_val
        desk_review.formal_criteria_met = formal_met
        desk_review.technical_remarks = technical_remarks
        desk_review.deficiencies_requested = deficiencies
        desk_review.reviewer = request.user
        desk_review.is_completed = True
        desk_review.save()

        for item in desk_review.checklist_items.all():
            item_status = request.POST.get(f"item_status_{item.id}")
            item_notes = request.POST.get(f"item_notes_{item.id}", '')
            if item_status:
                item.status = item_status
                item.notes = item_notes
                item.save()

        if application.status in [ApplicationStatus.SUBMITTED, ApplicationStatus.SELF_EVALUATION_SUBMITTED]:
            WorkflowEngine.execute_transition(
                application=application,
                target_status=ApplicationStatus.DESK_UNDER_REVIEW,
                user=request.user,
                reason="بدء الفحص المكتبي بواسطة سكرتارية الأمانة",
                request=request
            )

        if decision == 'UNDER_REVIEW':
            target_status = ApplicationStatus.DESK_UNDER_REVIEW
        elif decision == DeskReviewEvaluation.DeskDecision.ACCEPTED:
            target_status = ApplicationStatus.DESK_ACCEPTED
        elif decision == DeskReviewEvaluation.DeskDecision.NEEDS_COMPLETION:
            target_status = ApplicationStatus.DESK_DEFICIENCY
        else:
            target_status = ApplicationStatus.DENIED

        try:
            if application.status != target_status:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=target_status,
                    user=request.user,
                    reason=f"نتيجة الفحص المكتبي من سكرتارية الأمانة: {desk_review.get_decision_display()}",
                    request=request
                )
            messages.success(request, f"تم بنجاح حفظ واعتماد نتيجة الفحص المكتبي ({desk_review.get_decision_display()}).")

            if target_status == ApplicationStatus.DESK_ACCEPTED:
                # Update Secretariat Central Hub Section 4 -> ready to send to DG Accreditation for signature
                hub = SecretariatHubState.for_app(application)
                hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.DESK_COMPLETED
                hub.save(update_fields=['uni_report_status', 'desk_status', 'updated_at'])
                messages.info(
                    request,
                    "أصبح التقرير جاهزاً في القسم الرابع (إدارة الفحص المكتبي) لإرساله إلى مدير عام الاعتماد والتراخيص للتوقيع."
                )
            elif target_status == ApplicationStatus.DESK_DEFICIENCY:
                if hasattr(application, 'self_study_report'):
                    application.self_study_report.is_locked = False
                    application.self_study_report.save(update_fields=['is_locked'])
                for qo in get_quality_officers_for_app(application):
                    send_notification(
                        user=qo,
                        title=f"إشعار استيفاء نواقص في الفحص المكتبي ({application.application_number})",
                        message=f"رصدت سكرتارية الأمانة نواقص في الفحص المكتبي: ({deficiencies}). تم إعادة فتح التقييم الذاتي لاستكمالها.",
                        url=f"/accreditation/{application.pk}/self-study/",
                    )
        except ValidationError as e:
            messages.error(request, f"تنبيه سير العمل: {e.message}")

        return redirect('accreditation:desk_review_process', pk=application.pk)

    return render(request, 'accreditation/desk_review_form.html', {
        'app': application,
        'review': desk_review,
        'checklist_items': desk_review.checklist_items.all(),
    })

@login_required
def assign_review_team(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY DG_EVALUATION (مدير عام التقييم والمراجعة الخارجية) selects the Review Team Chairperson and Members.
    Notifies:
    - Chairperson: Full institution/college/location/track details + FULL list of selected Team Members & their details + COI link.
    - Each Selected Member: Full institution/college/location/track details + Chairperson name + COI link.
    """
    from .phase2_views import is_authorized_dg_evaluation

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk
    )

    if not is_authorized_dg_evaluation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: اختيار وتحديد رئيس وأعضاء فريق المحكمين الخارجيين مخصص حصراً لمدير عام التقييم والمراجعة الخارجية."
        )

    allowed_statuses = [
        ApplicationStatus.REFERRED_TO_EVALUATION,
        ApplicationStatus.DESK_ACCEPTED,
        ApplicationStatus.FINANCIAL_CLEARED,
        ApplicationStatus.PANEL_ASSIGNED,
    ]
    if application.status not in allowed_statuses:
        messages.warning(request, "لا يمكن تشكيل فريق المحكمين قبل إحالة الطلب والتقييم الذاتي والشواهد من مدير عام الاعتماد والتراخيص.")
        return redirect('accreditation:application_detail', pk=application.pk)

    if request.method == 'POST':
        chair_id = request.POST.get('chairperson', '').strip()
        if not chair_id:
            messages.error(request, "يجب اختيار رئيس فريق المحكمين الخارجيين.")
            return redirect('accreditation:assign_review_team', pk=application.pk)

        chair_user = get_object_or_404(User, pk=chair_id)
        if not chair_user.is_active or chair_user.role != User.Roles.EXTERNAL_REVIEWER:
            messages.error(request, "يجب أن يكون رئيس الفريق المختار محكماً خارجياً معتمداً ونشطاً.")
            return redirect('accreditation:assign_review_team', pk=application.pk)

        member_ids = list(request.POST.getlist('member_ids') or request.POST.getlist('members'))
        valid_members = []
        for m_id in member_ids:
            m_user = User.objects.filter(pk=m_id, role=User.Roles.EXTERNAL_REVIEWER, is_active=True).first()
            if m_user and m_user.id != chair_user.id and m_user not in valid_members:
                valid_members.append(m_user)

        if not valid_members:
            messages.error(
                request,
                "يجب اختيار رئيس الفريق وعضو واحد على الأقل من أعضاء فريق التقييم الخارجي (غير رئيس الفريق) قبل إرسال تقرير تعيين الفريق إلى سكرتارية الأمانة."
            )
            if request.POST.get('from_hub'):
                return redirect('/accreditation/dg-evaluation-hub/?section=1')
            return redirect('accreditation:assign_review_team', pk=application.pk)

        with transaction.atomic():
            team, _ = ReviewTeam.objects.get_or_create(
                application=application,
                defaults={
                    'decree_number': request.POST.get('decree_number') or f"قرار تكليف فريق التقييم ({application.application_number})",
                    'formation_date': timezone.now().date(),
                    'chairperson': chair_user,
                }
            )
            team.decree_number = request.POST.get('decree_number') or team.decree_number
            team.chairperson = chair_user
            team.save()

            # Ensure Chairperson + selected members are registered cleanly
            ReviewTeamMember.objects.get_or_create(
                team=team,
                user=chair_user,
                defaults={'role_in_team': ReviewTeamMember.PanelRole.CHAIRPERSON}
            )
            for m_user in valid_members:
                ReviewTeamMember.objects.get_or_create(
                    team=team,
                    user=m_user,
                    defaults={
                        'role_in_team': request.POST.get(f'role_{m_user.id}', ReviewTeamMember.PanelRole.QUALITY_EXPERT),
                    }
                )

            if application.status != ApplicationStatus.PANEL_ASSIGNED:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.PANEL_ASSIGNED,
                    user=request.user,
                    reason=f"اختيار وتكليف فريق التقييم الخارجي برئاسة ({chair_user.get_full_name() or chair_user.username})",
                    request=request
                )

            record_audit_log(
                user=request.user,
                action='REVIEW_TEAM_ASSIGNED',
                target_model='ReviewTeam',
                target_id=team.pk,
                details=f"تشكيل فريق التقييم الخارجي للطلب ({application.application_number}) برئاسة ({chair_user.get_full_name() or chair_user.username}) وعدد ({len(valid_members)}) أعضاء",
                request=request
            )

            # Build rich institution & team details for notifications
            eff_college = application.effective_college
            target_desc = f"{application.institution.name}"
            if eff_college:
                target_desc += f" — {eff_college.name}"
            if application.program:
                target_desc += f" — برنامج ({application.program.name})"
            location_desc = f"{application.institution.governorate or 'الجمهورية اليمنية'} ({application.institution.address or 'المقر الرئيسي'})"

            members_details_lines = []
            for idx, m_obj in enumerate(team.members.select_related('user').exclude(user=chair_user), start=1):
                mu = m_obj.user
                spec = f" | التخصص: {mu.specialization}" if mu.specialization else ""
                phone = f" | هاتف: {mu.phone}" if mu.phone else ""
                members_details_lines.append(
                    f"{idx}) {mu.get_full_name() or mu.username} ({m_obj.get_role_in_team_display()}){spec}{phone}"
                )
            members_summary = " | ".join(members_details_lines) if members_details_lines else "لا يوجد أعضاء إضافيون مسجلون بعد"

            # Secretariat Central Hub (القسم 4): Notify Unified Secretariat with full Team Roster Report
            # so Secretariat dispatches the official assignment & guidance to the Chairperson and Team Members.
            hub = SecretariatHubState.for_app(application)
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
            hub.team_assigned_notified_at = timezone.now()
            hub.save(update_fields=['desk_status', 'team_assigned_notified_at', 'updated_at'])

            from .phase2_views import get_council_secretary_users
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"تم تحديد وتكليف رئيس وفريق التقييم الخارجي: {application.institution.name}",
                    message=(
                        f"حدد مدير عام التقييم والمراجعة الخارجية رئيس وفريق التقييم الخارجي لزيارة ({target_desc}) "
                        f"برقم ({application.application_number}). رئيس الفريق: ({chair_user.get_full_name() or chair_user.username}) | "
                        f"الأعضاء: [{members_summary}]. اضغط في القسم الرابع لإرسال التكليف والتوجيه رسمياً إليهم."
                    ),
                    url="/accreditation/secretariat-hub/?section=4",
                )

        messages.success(
            request,
            f"تم تحديد وتكليف رئيس وأعضاء فريق التقييم الخارجي للطلب ({application.application_number}) وإرسال تقرير أسماء وبيانات الفريق إلى سكرتارية الأمانة العامة لإرسال التكليف والتوجيه إليهم."
        )
        if request.POST.get('from_hub'):
            return redirect('/accreditation/dg-evaluation-hub/?section=1')
        return redirect('accreditation:assign_review_team', pk=application.pk)

    team = getattr(application, 'review_team', None)
    evaluators = User.objects.filter(role=User.Roles.EXTERNAL_REVIEWER, is_active=True)
    coi_signed_ids = set(
        ConflictOfInterestDeclaration.objects.filter(
            application=application, is_conflict_acknowledged=False
        ).values_list('reviewer_id', flat=True)
    )
    return render(request, 'accreditation/review_team_form.html', {
        'app': application,
        'team': team,
        'evaluators': evaluators,
        'coi_signed_ids': coi_signed_ids,
    })

@login_required
def coi_declare(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY the assigned Chairperson & Team Members of this application's ReviewTeam can sign COI & accept.
    Upon clean COI acceptance, notifies EXCLUSIVELY DG_EVALUATION ONLY (does NOT prematurely leak SSR/Evidences
    until DG_EVALUATION creates Visit Plan and dispatches them).
    """
    from .phase2_views import is_assigned_team_member, get_dg_evaluation_users

    application = get_object_or_404(AccreditationApplication, pk=pk)

    if not is_assigned_team_member(request.user, application) or not _verify_reviewer_access(request, application):
        return HttpResponseForbidden(
            "غير مصرح لك: إقرار النزاهة والموافقة مخصص حصراً لرئيس وأعضاء فريق التقييم الخارجي المكلفين بهذا الطلب بعد توجيه التكليف من سكرتارية الأمانة العامة."
        )

    # SECURITY: Never auto-create a clean COI declaration on GET! Only create/update on explicit POST.
    coi = ConflictOfInterestDeclaration.objects.filter(
        application=application,
        reviewer=request.user
    ).first()

    if request.method == 'POST':
        action = request.POST.get('action')
        reviewer_name = request.user.get_full_name() or request.user.username
        is_chair = (application.review_team.chairperson_id == request.user.id)
        role_desc = "رئيس فريق التقييم الخارجي" if is_chair else "عضو فريق التقييم الخارجي"

        if action == 'decline' or 'decline_assignment' in request.POST:
            decline_reason = request.POST.get('decline_reason', '').strip()
            record_audit_log(
                user=request.user,
                action='REVIEWER_ASSIGNMENT_DECLINED',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"اعتذار {role_desc} ({reviewer_name}) عن مهمة التحكيم. السبب: {decline_reason}",
                request=request
            )
            for dg_eval in get_dg_evaluation_users():
                send_notification(
                    user=dg_eval,
                    title=f"اعتذار {role_desc} عن التكليف ({application.application_number})",
                    message=f"اعتذر {role_desc} ({reviewer_name}) عن مهمة تقييم ({application.institution.name}). السبب: {decline_reason or 'غير محدد'}. يرجى استبداله.",
                    url=f"/accreditation/{application.pk}/review-team/",
                )
            messages.info(request, "تم تسجيل اعتذارك وإشعار مدير عام التقييم والمراجعة الخارجية.")
            return redirect('portal:reviewer_dashboard')

        if coi is None:
            coi = ConflictOfInterestDeclaration(application=application, reviewer=request.user)

        coi.has_taught_in_institution = 'has_taught' in request.POST
        coi.has_relatives_or_graduates = 'has_relatives' in request.POST
        coi.has_financial_or_consulting = 'has_financial' in request.POST
        coi.other_conflict_details = request.POST.get('other_conflict_details', '')
        coi.is_conflict_acknowledged = 'is_conflict_acknowledged' in request.POST

        x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
        coi.ip_address = x_forwarded.split(',')[0].strip() if x_forwarded else request.META.get('REMOTE_ADDR')
        coi.save()

        # Sync ReviewTeamMember flag
        ReviewTeamMember.objects.filter(
            team=application.review_team, user=request.user
        ).update(conflict_of_interest_signed=(not coi.is_conflict_acknowledged))

        record_audit_log(
            user=request.user,
            action='COI_DECLARED',
            target_model='ConflictOfInterestDeclaration',
            target_id=coi.pk,
            details=f"توقيع إقرار النزاهة والموافقة من {role_desc} ({reviewer_name}). تعارض: {coi.is_conflict_acknowledged}",
            request=request
        )

        if coi.is_conflict_acknowledged:
            for dg_eval in get_dg_evaluation_users():
                send_notification(
                    user=dg_eval,
                    title=f"إفصاح تعارض مصالح من {role_desc} ({application.application_number})",
                    message=f"أفصح {role_desc} ({reviewer_name}) عن وجود تعارض مصالح في ملف ({application.institution.name}). يرجى استبداله في الفريق.",
                    url=f"/accreditation/{application.pk}/review-team/",
                )
            messages.warning(request, "تم تسجيل إفادتك بوجود تعارض مصالح وإشعار مدير عام التقييم والمراجعة الخارجية لاستبدالك.")
            return redirect('portal:reviewer_dashboard')
        else:
            # Update Secretariat Central Hub Section 4 -> Ready for Secretariat to send SSR & Evidences to Team
            from .phase2_views import get_council_secretary_users
            hub = SecretariatHubState.for_app(application)
            if hub.desk_status in [
                SecretariatHubState.DeskReviewFlowStatus.NONE,
                SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC,
                SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI,
            ]:
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR
            hub.coi_notified_at = timezone.now()
            hub.save(update_fields=['desk_status', 'coi_notified_at', 'updated_at'])

            # STRICT NOTIFICATION: Notify Unified Council Secretariat (القسم 4) upon COI acceptance
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"تم القبول وإقرار النزاهة من {role_desc}: {reviewer_name}",
                    message=(
                        f"قام {role_desc} ({reviewer_name}) بقبول التكليف وتوقيع إقرار النزاهة وخلو المصلحة (COI) "
                        f"لملف ({application.institution.name}) رقم ({application.application_number}). "
                        f"اضغط في القسم الرابع لإرسال التقييم الذاتي والشواهد الجامعية للفريق."
                    ),
                    url="/accreditation/secretariat-hub/?section=4",
                )
            messages.success(
                request,
                "تم توقيع إقرار النزاهة والموافقة بنجاح وإرسال إشعار إلى سكرتارية الأمانة العامة لإرسال التقييم الذاتي والشواهد وخطة الزيارة."
            )
            return redirect('portal:reviewer_dashboard')

    return render(request, 'accreditation/coi_declare.html', {'app': application, 'coi': coi})

@login_required
def external_rubrics_evaluation(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY assigned Chairperson & Team Members with clean COI AND AFTER DG_EVALUATION has dispatched
    the Visit Plan + Self-Study Report & Evidences (`dossier_dispatched_to_team == True`).
    """
    from .phase2_views import (
        is_assigned_team_member,
        has_clean_coi,
        is_dossier_dispatched,
        is_initial_visit_plan_dispatched_to_chair,
    )

    application = get_object_or_404(AccreditationApplication, pk=pk)

    if not is_assigned_team_member(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك: استمارة التقييم الخارجي مخصصة حصراً لرئيس وأعضاء فريق التقييم الخارجي المكلفين بهذا الطلب."
        )

    if not has_clean_coi(request.user, application):
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة وخلو المصلحة أولاً قبل تعبئة استمارة التقييم الخارجي."
        )

    if not is_dossier_dispatched(application):
        return HttpResponseForbidden(
            "بانتظار إرسال التقييم الذاتي والشواهد من سكرتارية الأمانة العامة أولاً."
        )

    if not is_initial_visit_plan_dispatched_to_chair(application):
        return HttpResponseForbidden(
            "لا يمكن تعبئة استمارة التقييم المعياري ومطابقة الشواهد إلا بعد إرسال أول خطة زيارة (الزيارة الأولية ومطابقة التقييم الذاتي والشواهد) من سكرتارية الأمانة العامة."
        )

    indicators = application.get_applicable_indicators()

    if request.method == 'POST':
        for ind in indicators:
            score_val = request.POST.get(f"score_{ind.id}")
            strengths = request.POST.get(f"strengths_{ind.id}", '')
            weaknesses = request.POST.get(f"weaknesses_{ind.id}", '')
            verif_notes = request.POST.get(f"verif_{ind.id}", '')

            if score_val:
                IndicatorEvaluationScore.objects.update_or_create(
                    application=application,
                    indicator=ind,
                    evaluator=request.user,
                    defaults={
                        'score_level': score_val,
                        'strengths': strengths,
                        'weaknesses': weaknesses,
                        'evidence_verification_notes': verif_notes,
                    }
                )
        record_audit_log(
            user=request.user,
            action='RUBRICS_SCORED',
            target_model='IndicatorEvaluationScore',
            target_id=application.pk,
            details=f"حفظ تقييمات ومطابقة استمارة التقييم الخارجي للطلب ({application.application_number})",
            request=request
        )
        messages.success(request, "تم حفظ ومطابقة تقييمات استمارة التقييم الخارجي بنجاح.")
        if application.review_team.chairperson_id == request.user.id:
            return redirect('accreditation:preliminary_comparison_report', pk=application.pk)
        return redirect('accreditation:external_rubrics_evaluation', pk=application.pk)

    existing_scores = {
        s.indicator_id: s for s in IndicatorEvaluationScore.objects.filter(application=application, evaluator=request.user)
    }

    context = {
        'app': application,
        'indicators': indicators,
        'existing_scores': existing_scores,
        'score_levels': RubricEvaluationLevel.choices,
    }
    return render(request, 'accreditation/rubrics_evaluation.html', context)

@login_required
def external_report_manage(request, pk):
    application = get_object_or_404(AccreditationApplication, pk=pk)
    
    if not _verify_tenant_access(request, application):
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('core_dashboard')

    # Only reviewers assigned to this panel may open the report, and only after
    # Secretariat dispatch + clean conflict-of-interest declaration + dossier dispatch.
    if not _verify_reviewer_access(request, application):
        return HttpResponseForbidden("غير مصرح لك: لست عضواً في لجنة المحكمين المكلفة بهذا الطلب أو لم يتم توجيه التكليف بعد.")
    if not _verify_reviewer_coi_clean(request, application):
        messages.warning(request, "يجب توقيع إقرار النزاهة وخلو تعارض المصالح قبل الاطلاع على تقرير المراجعة الخارجية.")
        return redirect('accreditation:coi_declare', pk=application.pk)
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        from .phase2_views import is_dossier_dispatched
        if not is_dossier_dispatched(application):
            return HttpResponseForbidden("لا يمكن الوصول إلى تقرير المراجعة الخارجية قبل إرسال الملف والشواهد من سكرتارية الأمانة العامة.")

    review_team = getattr(application, 'review_team', None)
    is_report_admin = request.user.is_superuser or request.user.role == User.Roles.ADMIN
    is_panel_reviewer = bool(
        request.user.role == User.Roles.EXTERNAL_REVIEWER and review_team and (
            review_team.chairperson_id == request.user.pk
            or review_team.members.filter(user=request.user).exists()
        )
    )
    is_panel_chair = bool(review_team and review_team.chairperson_id == request.user.pk)

    report, _ = ExternalReviewReport.objects.get_or_create(
        application=application,
        defaults={
            'draft_executive_summary': 'مسودة تقرير المراجعة الخارجية قيد الإعداد...',
            'draft_findings_per_standard': 'نتائج تقييم المعايير التفصيلية...',
        }
    )

    is_locked_final = application.status in [
        ApplicationStatus.FINAL_REPORT_READY,
        ApplicationStatus.IN_COUNCIL_REVIEW,
        ApplicationStatus.FULL_ACCREDITATION,
        ApplicationStatus.CONDITIONAL_ACCREDITATION,
        ApplicationStatus.DENIED,
    ]

    if request.method == 'POST':
        if is_locked_final and not request.user.is_superuser:
            return HttpResponseForbidden("التقرير الخارجي النهائي معتمد ومقفل رسمياً ولا يمكن تعديله.")

        action = request.POST.get('action')
        
        if action in ['save_draft', 'send_modification_report']:
            # STRICT CHAIR-ONLY: regular team members cannot unlock SSR or dispatch official modification reports!
            if not (is_panel_chair or is_report_admin):
                return HttpResponseForbidden("صياغة وإرسال مسودة التقرير وتقرير الملاحظات للمؤسسة محصور برئيس فريق التقييم الخارجي المكلف بهذا الطلب فقط.")
            if is_panel_chair and not is_report_admin:
                from .phase2_views import is_initial_visit_plan_dispatched_to_chair
                if not is_initial_visit_plan_dispatched_to_chair(application):
                    return HttpResponseForbidden("لا يمكن إصدار مسودة تقرير المراجعة قبل إرسال خطة الزيارة الأولية من سكرتارية الأمانة العامة.")

            report.draft_executive_summary = request.POST.get('draft_executive_summary', '')
            report.draft_findings_per_standard = request.POST.get('draft_findings_per_standard', '')
            report.draft_sent_to_institution_date = timezone.now()
            from datetime import timedelta, datetime
            explicit_deadline = request.POST.get('response_deadline', '').strip()
            deadline_days_str = request.POST.get('response_deadline_days', '15').strip()
            if explicit_deadline:
                try:
                    report.response_deadline = datetime.strptime(explicit_deadline, '%Y-%m-%d').date()
                except ValueError:
                    report.response_deadline = (timezone.now() + timedelta(days=15)).date()
            else:
                try:
                    days_val = max(1, int(deadline_days_str))
                except ValueError:
                    days_val = 15
                report.response_deadline = (timezone.now() + timedelta(days=days_val)).date()
            report.save()

            # Preserve a snapshot of the Original Self-Study Report in My Library before unlocking SSR for modification
            try:
                from apps.accounts.models import UserDocument
                ssr_obj = getattr(application, 'self_study_report', None)
                if ssr_obj:
                    orig_title = f"تقرير دراسة التقييم الذاتي (النسخة الأصلية الأولية) - {application.institution.name} [{application.application_number}]"
                    UserDocument.objects.get_or_create(
                        application=application,
                        doc_type=UserDocument.DocumentType.SELF_STUDY,
                        title=orig_title,
                        defaults={
                            'owner': application.applicant_user or request.user,
                            'description': f"النسخة الأصلية الأولية لتقرير التقييم الذاتي قبل تعديل المؤسسة بناءً على ملاحظات المقيم الخارجي ({application.application_number}) - الملخص: {(ssr_obj.executive_summary or '')[:200]}",
                            'system_source_url': f"/accreditation/{application.pk}/self-study/report/",
                        }
                    )
                    # Unlock Self-Study Report so the institution can modify its Self-Study Report
                    ssr_obj.is_locked = False
                    ssr_obj.save(update_fields=['is_locked'])
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

            if application.status in [ApplicationStatus.PANEL_ASSIGNED, ApplicationStatus.SITE_VISIT_SCHEDULED]:
                application.status = ApplicationStatus.SITE_VISIT_COMPLETED
                application.save(update_fields=['status'])
            if application.status == ApplicationStatus.SITE_VISIT_COMPLETED:
                try:
                    WorkflowEngine.execute_transition(
                        application=application,
                        target_status=ApplicationStatus.DRAFT_REPORT_ISSUED,
                        user=request.user,
                        reason="إصدار تقرير ملاحظات ومسودة المراجعة الخارجية للمؤسسة لتعديل التقييم الذاتي والرد",
                        request=request
                    )
                except ValidationError:
                    application.status = ApplicationStatus.DRAFT_REPORT_ISSUED
                    application.save(update_fields=['status'])

            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
                    user=request.user,
                    reason="إصدار تقرير ملاحظات المقيم الخارجي وإحالته للمؤسسة لتعديل التقييم الذاتي وممارسة حق الرد",
                    request=request
                )
                messages.success(request, "تم إرسال تقرير ملاحظات المقيم الخارجي ومسودة التقرير إلى المؤسسة وفتح التقييم الذاتي للتعديل وحق الرد.")
            except ValidationError as e:
                messages.warning(request, f"{e.message}")

            # Notify Institution Officers & University President of Modification Report & Right to Reply
            deadline_str = report.response_deadline.strftime('%Y-%m-%d') if report.response_deadline else "خلال المهلة المحددة"
            presidents = User.objects.filter(role=User.Roles.UNIVERSITY_PRESIDENT, institution=application.institution, is_active=True)
            extra_list = [u for u in ([application.applicant_user] + list(presidents)) if u]
            notify_institution(
                institution=application.institution,
                title="تقرير ملاحظات وطلب تعديل التقييم الذاتي من المقيم الخارجي (حق الرد)",
                message=(
                    f"أرسل المقيم الخارجي تقرير ملاحظاته ومسودة تقرير التقييم للطلب "
                    f"({application.application_number}) الخاص بمؤسستكم ({application.institution.name}). "
                    f"تم فتح التقييم الذاتي للتعديل؛ يرجى الاطلاع على تقرير المقيم الخارجي وتعديل التقييم الذاتي أو تسجيل رد المؤسسة قبل تاريخ ({deadline_str})."
                ),
                url=f"/accreditation/{application.pk}/external-report/",
                extra_recipients=extra_list
            )

            # Route Council notification strictly through Unified Secretariat Central Hub (Section 3)
            from .phase2_views import get_council_secretary_users
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"إحالة مسودة تقرير المقيم الخارجي للمؤسسة (المخرج 6): {application.application_number}",
                    message=(
                        f"أحال رئيس فريق التقييم الخارجي مسودة التقرير وطلب التعديل للطلب ({application.application_number}) "
                        f"إلى مؤسسة ({application.institution.name}) لممارسة حق الرد حتى ({deadline_str})."
                    ),
                    url="/accreditation/secretariat-hub/?section=3"
                )
        
        elif action == 'submit_institution_reply':
            if request.user.role in [User.Roles.COUNCIL_SECRETARY, User.Roles.BOARD_MEMBER, User.Roles.EXTERNAL_REVIEWER]:
                return HttpResponseForbidden("غير مصرح لأعضاء المجلس أو الأمانة الفنية أو المحكمين بتقديم رد المؤسسة الرسمي.")

            is_owner_officer = (
                request.user.role in [
                    User.Roles.INSTITUTION_OFFICER,
                    User.Roles.COLLEGE_QUALITY_OFFICER,
                    User.Roles.COLLEGE_DEAN,
                    User.Roles.UNIVERSITY_PRESIDENT,
                ]
                and _verify_tenant_access(request, application)
            )
            is_admin = request.user.is_superuser or request.user.role == User.Roles.ADMIN
            if not (is_owner_officer or is_admin):
                return HttpResponseForbidden("ممارسة حق الرد مخصص لممثل المؤسسة أو الكلية التعليمية المعنية فقط.")

            reply_file = request.FILES.get('institution_reply_file')
            if reply_file:
                is_valid_f, err_f = _validate_uploaded_file(reply_file)
                if not is_valid_f:
                    messages.error(request, err_f)
                    return redirect('accreditation:external_report_manage', pk=application.pk)

            report.institution_reply_text = request.POST.get('institution_reply_text', '')
            if reply_file:
                report.institution_reply_file = reply_file
            report.institution_reply_date = timezone.now()
            report.save()

            # Save Modified Self-Study Report snapshot in My Library alongside Original Self-Study Report
            try:
                from apps.accounts.models import UserDocument
                ssr_obj = getattr(application, 'self_study_report', None)
                if ssr_obj:
                    if request.POST.get('modified_executive_summary'):
                        ssr_obj.executive_summary = request.POST.get('modified_executive_summary')
                    ssr_obj.is_locked = True
                    ssr_obj.save()
                    mod_title = f"تقرير دراسة التقييم الذاتي (النسخة المعدلة بعد ملاحظات المقيم الخارجي) - {application.institution.name} [{application.application_number}]"
                    UserDocument.objects.update_or_create(
                        application=application,
                        doc_type=UserDocument.DocumentType.SELF_STUDY,
                        title=mod_title,
                        defaults={
                            'owner': request.user,
                            'description': f"النسخة المعدلة لتقرير التقييم الذاتي ورد المؤسسة على ملاحظات المقيم الخارجي للطلب ({application.application_number}) - الإيضاحات: {report.institution_reply_text[:200]}",
                            'system_source_url': f"/accreditation/{application.pk}/self-study/report/",
                        }
                    )
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.RESPONSE_SUBMITTED,
                    user=request.user,
                    reason="تسليم مذكرة رد المؤسسة والتقييم الذاتي المعدل حيال ملاحظات المقيم الخارجي",
                    request=request
                )
                messages.success(request, "تم استلام رد المؤسسة واعتماد التقييم الذاتي المعدل وتوجيهه للمقيم الخارجي ومدير عام التقييم.")
            except ValidationError as e:
                messages.warning(request, f"{e.message}")

            # Notify Review Team and Secretariat of Institution Reply
            from apps.site_visits.services import get_panel_reviewers
            for rev in get_panel_reviewers(application):
                send_notification(
                    user=rev,
                    title=f"استلام رد المؤسسة والتقييم الذاتي المعدل: {application.application_number}",
                    message=(
                        f"قدمت مؤسسة ({application.institution.name}) ردها الرسمي وتعديلات التقييم الذاتي "
                        f"بناءً على ملاحظاتكم للطلب ({application.application_number}). "
                        f"يرجى مراجعة الردود واعتماد التقرير النهائي وإرساله لمدير عام التقييم والمراجعة الخارجية."
                    ),
                    url=f"/accreditation/{application.pk}/external-report/"
                )

            # Sync Institution Right-to-Reply into Unified Secretariat Central Hub (Section 2)
            from .phase2_views import get_council_secretary_users
            hub = SecretariatHubState.for_app(application)
            hub.uni_reply_received_at = timezone.now()
            hub.uni_reply_notes = f"[حق الرد الرسمي على مسودة التقرير]: {report.institution_reply_text[:400]}"
            hub.save(update_fields=['uni_reply_received_at', 'uni_reply_notes', 'updated_at'])

            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"استلام رد المؤسسة الرسمي (حق الرد): {application.application_number}",
                    message=(
                        f"قدمت مؤسسة ({application.institution.name}) ردها الرسمي والنسخة المعدلة من التقييم الذاتي "
                        f"على مسودة تقرير المقيم الخارجي للطلب ({application.application_number}). يُعرض في القسم الثاني بالسكرتارية."
                    ),
                    url="/accreditation/secretariat-hub/?section=2"
                )
        
        elif action in ['finalize_report', 'send_to_dg_evaluation']:
            if not (is_panel_chair or is_report_admin):
                return HttpResponseForbidden("اعتماد التقرير النهائي ورفعه للمجلس من صلاحية رئيس لجنة المحكمين المكلفة بهذا الطلب حصراً.")

            report.team_response_to_reply = request.POST.get('team_response_to_reply', '')
            report.final_report_text = request.POST.get('final_report_text', '')
            report.final_recommendation = request.POST.get('final_recommendation', ExternalReviewReport.FinalRecommendation.FULL_ACCREDITATION)
            report.final_submitted_to_council_date = timezone.now()
            report.save()

            # Sync with Deliverable 7 (12-section FinalExternalEvaluationReport) & Unified Secretariat Hub (Section 3)
            from .models import FinalExternalEvaluationReport
            from .phase2_views import get_council_secretary_users
            rec_map = {
                ExternalReviewReport.FinalRecommendation.FULL_ACCREDITATION: FinalExternalEvaluationReport.RecommendationType.FULL_ACCREDITATION,
                ExternalReviewReport.FinalRecommendation.CONDITIONAL_ACCREDITATION: FinalExternalEvaluationReport.RecommendationType.CONDITIONAL_ACCREDITATION,
                ExternalReviewReport.FinalRecommendation.POSTPONE_OR_DENY: FinalExternalEvaluationReport.RecommendationType.DENIAL_OR_POSTPONEMENT,
            }
            final_12, _ = FinalExternalEvaluationReport.objects.get_or_create(
                application=application,
                defaults={
                    'cover_title': f"التقرير النهائي للتقييم الخارجي — {application.institution.name} ({application.application_number})",
                    'academic_year': application.academic_year or '2025/2026',
                    'executive_summary': report.final_report_text or report.draft_executive_summary,
                    'team_composition_and_expertise': 'فريق المراجعين الخارجيين المعتمد',
                    'evaluation_methodology': 'المراجعة المكتبية، الزيارة الميدانية، وحق الرد المؤسسي.',
                    'standards_evaluation_results': report.draft_findings_per_standard or 'مراجعة المعايير والمؤشرات المعتمدة.',
                    'evidence_analysis': f"تم تدقيق ({application.evidences.count()}) شاهد.",
                    'key_strengths': report.preliminary_strengths or 'نقاط القوة المرصودة في التقرير.',
                    'deficiencies_and_gaps': report.preliminary_gaps or 'الفجوات المرصودة.',
                    'actionable_recommendations': report.team_response_to_reply or 'التوصيات التحسينية.',
                    'technical_opinion': report.final_report_text,
                },
            )
            final_12.executive_summary = report.final_report_text or final_12.executive_summary
            final_12.technical_opinion = report.final_report_text or final_12.technical_opinion
            final_12.final_recommendation = rec_map.get(report.final_recommendation, final_12.final_recommendation)
            final_12.is_signed_by_chair = True
            final_12.chair_signature_date = timezone.now()
            final_12.team_concurrence_confirmed = True
            if final_12.workflow_stage == FinalExternalEvaluationReport.WorkflowStep.DRAFT:
                final_12.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG
                final_12.submitted_to_dg_at = timezone.now()
            final_12.save()

            hub = SecretariatHubState.for_app(application)
            hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['final_report_status', 'updated_at'])

            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.FINAL_REPORT_READY,
                    user=request.user,
                    reason=f"اعتماد وإرسال تقرير التقييم الخارجي النهائي إلى سكرتارية الأمانة العامة (القسم 3) بتوصية: {report.get_final_recommendation_display()}",
                    request=request
                )
                messages.success(request, "تم حفظ وإرسال تقرير التقييم الخارجي النهائي ومزامنته مع الوثيقة ذات الـ 12 قسماً إلى سكرتارية الأمانة العامة (القسم الثالث).")
            except ValidationError as e:
                messages.warning(request, f"{e.message}")

            try:
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

            # Route strictly through Unified Secretariat Central Hub (Section 3)
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول التقرير النهائي للتقييم الخارجي (المخرج 7): {application.application_number}",
                    message=(
                        f"اعتمد رئيس فريق التقييم الخارجي وأرسل التقرير النهائي للطلب ({application.application_number}) "
                        f"الخاص بـ ({application.institution.name}) بتوصية ({report.get_final_recommendation_display()}). "
                        f"يُعرض التقرير في القسم الثالث بسكرتارية الأمانة لحفظه أو إرساله لمدير عام التقييم."
                    ),
                    url="/accreditation/secretariat-hub/?section=3"
                )

        return redirect('accreditation:application_detail', pk=application.pk)

    return render(request, 'accreditation/external_report.html', {
        'app': application,
        'report': report,
        'is_locked_final': is_locked_final,
        'is_panel_chair': is_panel_chair,
        'is_panel_reviewer': is_panel_reviewer,
        'can_edit_external_report': bool(is_panel_chair or is_report_admin),
    })

@login_required
def grievance_create(request, pk):
    """Submit a formal grievance/appeal within the regulatory window."""
    application = get_object_or_404(AccreditationApplication, pk=pk)

    # Council Board, Secretariat, Reviewers, and Minister cannot submit grievances on behalf of institutions
    if request.user.is_council or request.user.is_board or request.user.is_minister or request.user.role == User.Roles.EXTERNAL_REVIEWER:
        return HttpResponseForbidden("غير مصرح لأعضاء المجلس أو الأمانة الفنية أو المحكمين بتقديم تظلم رسمي نيابة عن المؤسسة.")

    if not _verify_tenant_access(request, application):
        messages.error(request, "غير مصرح لك بتقديم تظلم على هذا الطلب.")
        return redirect('core_dashboard')

    is_owner_officer = (
        request.user.role in [
            User.Roles.INSTITUTION_OFFICER,
            User.Roles.COLLEGE_QUALITY_OFFICER,
            User.Roles.COLLEGE_DEAN,
            User.Roles.UNIVERSITY_PRESIDENT,
        ]
        and _verify_tenant_access(request, application)
    )
    is_admin = request.user.is_superuser or request.user.role == User.Roles.ADMIN
    if not (is_owner_officer or is_admin):
        return HttpResponseForbidden("تقديم التظلمات الرسمية متاح فقط لرئيس الجامعة أو عميد الكلية وممثل الجودة المعتمد للمؤسسة.")

    if request.method == 'POST':
        grounds = request.POST.get('grounds_of_appeal', '').strip()
        doc_file = request.FILES.get('supporting_document')
        if doc_file:
            is_valid_f, err_f = _validate_uploaded_file(doc_file)
            if not is_valid_f:
                messages.error(request, err_f)
                return redirect('accreditation:grievance_create', pk=application.pk)
        appeal_num = f"GRV-2026-{GrievanceAppeal.objects.count()+1:03d}"

        with transaction.atomic():
            appeal = GrievanceAppeal.objects.create(
                application=application,
                appellant_user=request.user,
                appeal_number=appeal_num,
                grounds_of_appeal=grounds,
                supporting_document=doc_file,
                status=GrievanceAppeal.AppealStatus.SUBMITTED
            )

            # Central Sovereign Transaction Engine
            from apps.decisions.models import SovereignTransaction
            SovereignTransaction.objects.create(
                reference_number=appeal.appeal_number,
                transaction_type=SovereignTransaction.TransactionType.GRIEVANCE_APPEAL,
                sender=request.user,
                sending_authority=application.institution.name,
                receiving_authority="لجنة التظلمات والطعون المستقلة",
                subject=f"تظلم رسمي مقدم من {application.institution.name} على الطلب {application.application_number}",
                description=grounds[:500],
                status=SovereignTransaction.TransactionStatus.SUBMITTED,
                application=application,
                official_document=doc_file
            )

            record_audit_log(
                user=request.user,
                action='GRIEVANCE_SUBMITTED',
                target_model='GrievanceAppeal',
                target_id=appeal.pk,
                details=f"قيد تظلم رسمي رقم ({appeal.appeal_number}) على الطلب ({application.application_number})",
                request=request
            )

        # Notify Grievance Committee, Legal Directorate & Council Leadership
        legal_officers = User.objects.filter(
            role__in=[
                User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
                User.Roles.LEGAL_DIRECTOR,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.ADMIN
            ],
            is_active=True
        )
        for officer in legal_officers:
            send_notification(
                user=officer,
                title=f"قيد تظلم رسمي جديد: {appeal.appeal_number}",
                message=(
                    f"قيدت مؤسسة ({application.institution.name}) تظلماً رسمياً برقم ({appeal.appeal_number}) "
                    f"على طلب الاعتماد ({application.application_number}). يرجى فحص الشروط الشكلية وإعداد المطالعة القانونية."
                ),
                url=f"/accreditation/grievances/{appeal.pk}/review/"
            )

        # Notify University President & Institution Officer
        notify_institution(
            institution=application.institution,
            title=f"تم قيد التظلم الرسمي: {appeal.appeal_number}",
            message=f"تم بنجاح قيد تظلم المؤسسة برقم ({appeal.appeal_number}) وإحالته إلى لجنة التظلمات المستقلة لدراسته.",
            url=f"/accreditation/{application.pk}/"
        )

        try:
            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()
        except Exception:
            pass

        # Dispatch instant SMS notification to Legal Directorate
        try:
            from apps.accounts.sms_service import notify_grievance_sms
            notify_grievance_sms(appeal)
        except Exception:
            pass

        messages.success(request, f"تم قيد تظلمك رسمياً برقم ({appeal.appeal_number}) وإحالته إلى لجنة التظلمات المستقلة لدراسته والبت فيه.")
        return redirect('accreditation:application_detail', pk=application.pk)

    return render(request, 'accreditation/grievance_form.html', {'app': application})

@login_required
def grievance_review(request, pk):
    """
    Review and process formal grievance:
    - Legal Director / Grievance Committee Member conducts examination and submits report.
    - Council Board / Committee issues final resolution on the appeal.
    """
    grievance = get_object_or_404(GrievanceAppeal.objects.select_related('application__institution', 'appellant_user'), pk=pk)
    
    can_review_legal = (
        request.user.role in [
            User.Roles.LEGAL_DIRECTOR,
            User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.ADMIN
        ]
        or request.user.has_perm_code('can_review_grievance_legal_terms')
        or request.user.is_superuser
    )
    can_resolve_board = (
        request.user.role in [
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.ADMIN
        ]
        or request.user.is_superuser
    )

    if not (can_review_legal or can_resolve_board):
        return HttpResponseForbidden("غير مصرح لك: فحص ونظر التظلمات مقتصر على لجنة التظلمات المستقلة ورئاسة مجلس الاعتماد.")

    # Committee Independence Guard: Any reviewer who participated in the original evaluation cannot review/adjudicate the grievance
    if hasattr(grievance.application, 'review_team') and not request.user.is_superuser:
        rt = grievance.application.review_team
        if rt.chairperson_id == request.user.id or rt.members.filter(user=request.user).exists():
            return HttpResponseForbidden("غير مصرح لك: يمتنع قانوناً على من شارك في تقييم الطلب الأصلي المشاركة في فحص أو البت في التظلم المرفوع ضده (مبدأ حياد واستقلالية لجنة التظلمات).")

    # CB-2: Terminal lock on already resolved grievances
    resolved_statuses = {
        GrievanceAppeal.AppealStatus.ACCEPTED_RECONSIDERATION,
        GrievanceAppeal.AppealStatus.DECISION_MODIFIED,
        GrievanceAppeal.AppealStatus.REJECTED_DECISION_UPHELD,
    }

    if request.method == 'POST':
        if grievance.status in resolved_statuses and not request.user.is_superuser:
            return HttpResponseForbidden("صدر قرار مجلس الإدارة النهائي في هذا التظلم ولا يمكن تعديله.")

        action = request.POST.get('action')
        from apps.decisions.models import SovereignTransaction

        if action == 'save_legal_report' and can_review_legal:
            legal_report = request.POST.get('committee_report', '').strip()
            chair_report_file = request.FILES.get('committee_chair_report')

            if chair_report_file:
                ok_f, err_f = _validate_uploaded_file(chair_report_file)
                if not ok_f:
                    messages.error(request, err_f)
                    return redirect('accreditation:grievance_review', pk=grievance.pk)

            grievance.committee_report = legal_report
            if chair_report_file:
                grievance.committee_chair_report = chair_report_file
            grievance.status = GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_REVIEW
            grievance.save()

            # Update Sovereign Transaction
            sov_trx = SovereignTransaction.objects.filter(reference_number=grievance.appeal_number).first()
            if sov_trx:
                sov_trx.transition_to(
                    SovereignTransaction.TransactionStatus.UNDER_REVIEW,
                    request.user,
                    reason=f"إعداد تقرير فحص التظلم والمطالعة القانونية بواسطة {request.user.get_full_name()}"
                )

            record_audit_log(
                user=request.user,
                action='GRIEVANCE_LEGAL_REVIEWED',
                target_model='GrievanceAppeal',
                target_id=grievance.pk,
                details=f"تسجيل تقرير فحص التظلم والمطالعة القانونية للتظلم رقم ({grievance.appeal_number})",
                request=request
            )

            # Notify Council Chairman, Vice Chairman, Board Members & Secretary General
            board_users = User.objects.filter(
                role__in=[
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.BOARD_MEMBER,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                ],
                is_active=True
            )
            for b_u in board_users:
                send_notification(
                    user=b_u,
                    title=f"إحالة تقرير لجنة فحص التظلمات والمطالعة القانونية: {grievance.appeal_number}",
                    message=f"رفعت الشؤون القانونية ولجنة التظلمات تقرير فحص التظلم رقم ({grievance.appeal_number}) للطلب ({grievance.application.application_number}) للعرض والبت من مجلس الإدارة.",
                    url=f"/accreditation/grievances/{grievance.pk}/review/"
                )

            try:
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

            messages.success(request, "تم تسجيل تقرير فحص التظلم والمطالعة القانونية وإحالته لمجلس الإدارة للبت فيه.")
            return redirect('accreditation:application_detail', pk=grievance.application_id)

        elif action == 'resolve_board' and can_resolve_board:
            resolution = request.POST.get('final_resolution', '')
            notes = request.POST.get('final_resolution_notes', '').strip()

            if resolution == 'accept':
                grievance.status = GrievanceAppeal.AppealStatus.ACCEPTED_RECONSIDERATION
                trx_status = SovereignTransaction.TransactionStatus.APPROVED
            elif resolution == 'modify':
                grievance.status = GrievanceAppeal.AppealStatus.DECISION_MODIFIED
                trx_status = SovereignTransaction.TransactionStatus.APPROVED
            elif resolution == 'return_review':
                grievance.status = GrievanceAppeal.AppealStatus.RETURNED_ADDITIONAL_REVIEW
                trx_status = SovereignTransaction.TransactionStatus.RETURNED_FOR_COMPLETION
            else:
                grievance.status = GrievanceAppeal.AppealStatus.REJECTED_DECISION_UPHELD
                trx_status = SovereignTransaction.TransactionStatus.REJECTED

            grievance.final_resolution_notes = notes
            grievance.resolved_by = request.user
            grievance.resolved_at = timezone.now()
            grievance.save()

            # Update Sovereign Transaction
            sov_trx = SovereignTransaction.objects.filter(reference_number=grievance.appeal_number).first()
            if sov_trx:
                sov_trx.transition_to(
                    trx_status,
                    request.user,
                    reason=f"صدور قرار البت في التظلم: {grievance.get_status_display()}"
                )

            record_audit_log(
                user=request.user,
                action='GRIEVANCE_RESOLVED',
                target_model='GrievanceAppeal',
                target_id=grievance.pk,
                details=f"صدور قرار البت في التظلم ({grievance.appeal_number}): {grievance.get_status_display()}",
                request=request
            )

            # Direct notification to Institution Officer & University President
            notify_institution(
                institution=grievance.application.institution,
                title=f"قرار البت في التظلم: {grievance.appeal_number}",
                message=(
                    f"أصدر مجلس الإدارة قراره النهائي حيال التظلم رقم ({grievance.appeal_number}): "
                    f"[{grievance.get_status_display()}]. ملاحظات القرار: {notes[:200]}"
                ),
                url=f"/accreditation/applications/{grievance.application_id}/"
            )

            if grievance.appellant_user:
                send_notification(
                    user=grievance.appellant_user,
                    title=f"قرار البت في التظلم: {grievance.appeal_number}",
                    message=f"أصدر مجلس الإدارة قراره النهائي حيال تظلمكم: [{grievance.get_status_display()}].",
                    url=f"/accreditation/applications/{grievance.application_id}/"
                )

            messages.success(request, f"تم بنجاح اعتماد قرار المجلس حيال التظلم ({grievance.get_status_display()}).")
            return redirect('accreditation:application_detail', pk=grievance.application_id)

    return render(request, 'accreditation/grievance_review.html', {
        'grievance': grievance,
        'app': grievance.application,
        'can_review_legal': can_review_legal,
        'can_resolve_board': can_resolve_board,
    })

@login_required
def grievances_list(request):
    """
    Central Legal Docket & Grievance Registry:
    Authorized for Legal Director, Secretariat Leadership, and Council Board Members.
    Institutions can view their own grievances.
    """
    is_staff_or_council = (
        request.user.role in [
            User.Roles.LEGAL_DIRECTOR,
            User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.BOARD_MEMBER,
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.ADMIN
        ]
        or request.user.has_perm_code('can_review_grievance_legal_terms')
        or request.user.is_superuser
    )

    if is_staff_or_council:
        grievances = GrievanceAppeal.objects.select_related(
            'application__institution', 'application__program', 'appellant_user'
        ).order_by('-submission_date')
    elif request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT] and request.user.institution_id:
        grievances = GrievanceAppeal.objects.filter(
            application__institution_id=request.user.institution_id
        ).select_related('application__institution', 'application__program', 'appellant_user').order_by('-submission_date')
    else:
        messages.error(request, "غير مصرح لك باستعراض سجل التظلمات والطعون القانونية.")
        return redirect('core_dashboard')

    status_filter = request.GET.get('status')
    if status_filter:
        grievances = grievances.filter(status=status_filter)

    total_count = grievances.count()
    submitted_count = grievances.filter(status=GrievanceAppeal.AppealStatus.SUBMITTED).count()
    under_review_count = grievances.filter(status=GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_REVIEW).count()
    resolved_count = grievances.filter(status__in=[
        GrievanceAppeal.AppealStatus.ACCEPTED_RECONSIDERATION,
        GrievanceAppeal.AppealStatus.REJECTED_DECISION_UPHELD
    ]).count()

    return render(request, 'accreditation/grievances_list.html', {
        'grievances': grievances,
        'total_count': total_count,
        'submitted_count': submitted_count,
        'under_review_count': under_review_count,
        'resolved_count': resolved_count,
        'statuses': GrievanceAppeal.AppealStatus.choices,
        'is_legal_or_board': is_staff_or_council,
        'current_status': status_filter or '',
    })

@login_required
def application_timeline(request, pk):
    """View full status transition history & audit trail for an application."""
    application = get_object_or_404(AccreditationApplication, pk=pk)
    
    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك بالوصول لهذا السجل.")
    if not _verify_reviewer_access(request, application):
        return HttpResponseForbidden("غير مصرح لك: لست عضواً في لجنة المحكمين المكلفة بهذا الملف.")

    history = application.status_history.select_related('changed_by').all().order_by('-created_at')
    return render(request, 'accreditation/timeline.html', {'app': application, 'history': history})


@login_required
def application_submit_draft(request, pk):
    """
    Phase 1 - Submit Draft:
    STRICTLY restricted to Quality Officers (COLLEGE_QUALITY_OFFICER or INSTITUTION_OFFICER) of that institution/college.
    Routes the application report to College Dean (if multi-college with college) or directly to University President (if single-college).
    """
    from .phase1_views import is_authorized_quality_officer, dispatch_quality_officer_submission

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_quality_officer(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك: إرسال تقرير مسودة طلب الاعتماد مخصص حصراً لمسؤول الجودة المعني بالكلية أو الجامعة."
        )

    if application.status != ApplicationStatus.DRAFT:
        messages.info(request, "الطلب تم إرساله مسبقاً وهو قيد المعالجة في المرحلة الأولى.")
        return redirect('accreditation:application_report', pk=application.pk)

    try:
        _, dispatch_msg = dispatch_quality_officer_submission(application, request.user, request=request)
        messages.success(request, dispatch_msg)
    except ValidationError as e:
        messages.error(request, f"تعذر إرسال الطلب: {e.message}")

    return redirect('accreditation:application_report', pk=application.pk)

@login_required
def university_president_endorse(request, pk):
    """
    Empowers the University President (رئيس الجامعة / المفوض القانوني)
    to formally review, endorse, and sign the accreditation application.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)

    can_endorse = (
        request.user.is_superuser or
        request.user.role == User.Roles.ADMIN or
        (
            request.user.role == User.Roles.UNIVERSITY_PRESIDENT and
            (not request.user.institution_id or request.user.institution_id == application.institution_id)
        )
    )
    if not can_endorse:
        if request.method == 'POST':
            return HttpResponseForbidden("غير مصرح لك: اعتماد وتفويض طلب الاعتماد مخصص حصراً لرئيس الجامعة أو المفوض القانوني.")
        messages.error(request, "غير مصرح لك: اعتماد وتفويض طلب الاعتماد مخصص لرئيس الجامعة أو المفوض القانوني.")
        return redirect('accreditation:application_detail', pk=pk)

    if request.method == 'POST':
        decree_ref = request.POST.get('president_decree_ref', '').strip()
        notes = request.POST.get('president_notes', '').strip()

        with transaction.atomic():
            application.president_endorsed = True
            application.president_endorsed_by = request.user
            application.president_endorsed_at = timezone.now()
            if decree_ref:
                application.president_decree_ref = decree_ref
            if notes:
                application.notes = (application.notes or '') + f"\n[توقيع واعتماد رئيس الجامعة {timezone.now().strftime('%Y-%m-%d')}]: {notes}"
            application.save()

            ApplicationStatusHistory.objects.create(
                application=application,
                from_stage=application.current_stage,
                to_stage=application.current_stage,
                from_status=application.status,
                to_status=ApplicationStatus.PRESIDENT_ENDORSED,
                changed_by=request.user,
                reason=f"توقيع ومصادقة رئيس الجامعة ({decree_ref or 'مباشر'})"
            )

            try:
                from apps.decisions.models import SovereignTransaction
                SovereignTransaction.record_lifecycle_movement(
                    transaction_type=SovereignTransaction.TransactionType.PRESIDENT_ENDORSEMENT,
                    subject=f"مصادقة وتوقيع رئيس الجامعة على طلب الاعتماد ({application.application_number})",
                    description=f"مصادقة رئيس جامعة ({application.institution.name}) على طلب الاعتماد رقم ({application.application_number}). مرجع القرار: {decree_ref or 'مباشر'}",
                    sender=request.user,
                    sending_authority=f"رئاسة {application.institution.name}",
                    receiving_authority="الإدارة العامة للاعتماد والتراخيص - الأمانة العامة",
                    status=SovereignTransaction.TransactionStatus.APPROVED,
                    action_reason=notes or "توقيع ومصادقة رئيس الجامعة الرسمية",
                    from_status=application.status,
                    application=application,
                    prefix='END',
                )
            except Exception:
                pass

            record_audit_log(
                user=request.user,
                action='APPLICATION_PRESIDENTIAL_ENDORSEMENT',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"توقيع واعتماد طلب الاعتماد الرسمي ({application.application_number}) من قِبل رئيس الجامعة ({request.user.get_full_name()}) بقرار تفويض ({decree_ref or 'مباشر'})",
                request=request
            )

            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()

            # Dispatch notification to DG of Accreditation and CAQA Secretariat
            dg_users = User.objects.filter(
                role__in=[
                    User.Roles.DG_ACCREDITATION,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED
            )
            for dg in dg_users:
                send_notification(
                    user=dg,
                    title="تم توقيع واعتماد تقرير طلب الاعتماد من رئيس الجامعة",
                    message=f"قام رئيس جامعة ({application.institution.name})، ({request.user.get_full_name()})، بتوقيع واعتماد تقرير طلب الاعتماد رقم ({application.application_number}) رسمياً (مرجع التفويض: {decree_ref or 'مباشر'}). الطلب مكتمل وجاهز للدراسة وتحديد التكلفة وطلب التقييم الذاتي.",
                    url=f"/accreditation/board-review/{application.pk}/"
                )

            # Also notify institution officers
            notify_institution(
                institution=application.institution,
                title="تم اعتماد وتوقيع طلب الاعتماد من رئيس الجامعة",
                message=f"قام رئيس الجامعة بتوقيع واعتماد طلب الاعتماد رقم ({application.application_number}) رسمياً. الطلب معروض الآن على مدير عام الاعتماد والتراخيص بالأمانة العامة للموافقة وتحديد التكلفة.",
                url=f"/accreditation/{application.pk}/",
                extra_recipients=application.applicant_user
            )

        messages.success(request, f"تم توقيع واعتماد طلب الاعتماد ({application.application_number}) رسمياً من قِبل رئيس الجامعة بنجاح.")
        return redirect('accreditation:application_detail', pk=pk)

    return redirect('accreditation:application_detail', pk=pk)


@login_required
def board_applications_list(request):
    """Central CAQA Dashboard page to list and manage all applications from institutions."""
    if not (request.user.is_council or request.user.is_board or request.user.is_staff):
        messages.error(request, "غير مصرح لك: إدارة ومراجعة طلبات الاعتماد مخصصة لمسؤولي وأعضاء المجلس.")
        return redirect('core_dashboard')

    status_filter = request.GET.get('status', '')
    track_filter = request.GET.get('track', '')
    search_q = request.GET.get('q', '').strip()

    applications = AccreditationApplication.objects.select_related(
        'institution', 'program', 'applicant_user', 'standard_version'
    ).exclude(status=ApplicationStatus.DRAFT).order_by('-created_at')

    if status_filter:
        applications = applications.filter(status=status_filter)
    if track_filter:
        applications = applications.filter(track=track_filter)
    if search_q:
        from django.db.models import Q
        applications = applications.filter(
            Q(application_number__icontains=search_q) |
            Q(institution__name__icontains=search_q) |
            Q(program__name__icontains=search_q)
        )

    pending_review_count = AccreditationApplication.objects.filter(status=ApplicationStatus.PENDING_REVIEW).count()
    accepted_pending_ssr_count = AccreditationApplication.objects.filter(status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION).count()
    rejected_count = AccreditationApplication.objects.filter(status=ApplicationStatus.REJECTED).count()

    context = {
        'applications': applications,
        'status_filter': status_filter,
        'track_filter': track_filter,
        'search_q': search_q,
        'pending_review_count': pending_review_count,
        'accepted_pending_ssr_count': accepted_pending_ssr_count,
        'rejected_count': rejected_count,
        'status_choices': ApplicationStatus.choices,
        'track_choices': AccreditationTrackType.choices,
    }
    return render(request, 'accreditation/board_applications_list.html', context)


@login_required
def board_application_review(request, pk):
    """
    Phase 1 Strict Guard:
    Only DG_ACCREDITATION may review and decide on Phase 1 applications, and all Phase 1
    actions (verification -> referral to finance -> approve/reject) are governed strictly
    through the Application Report workflow so Finance cost determination cannot be bypassed.
    """
    from .phase1_views import is_authorized_dg_accreditation

    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'college', 'program__college', 'applicant_user',
            'standard_version', 'dean_endorsed_by', 'president_endorsed_by', 'finance_estimated_by'
        ),
        pk=pk
    )

    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: مراجعة وإحالة واعتماد طلبات الاعتماد في المرحلة الأولى مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    # Redirect DG Accreditation directly to the unified Phase 1 Application Report action screen
    return redirect('accreditation:application_report', pk=application.pk)


@login_required
def application_report(request, pk):
    """
    Renders the Official Accreditation Application Report (تقرير طلب الاعتماد الرسمي)
    with strict Phase 1 RBAC access control and role-specific action controls.
    """
    from .phase1_views import (
        verify_phase1_report_access,
        is_authorized_quality_officer,
        is_authorized_college_dean,
        is_authorized_university_president,
        is_authorized_dg_accreditation,
        is_authorized_dg_finance,
    )

    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'college', 'program__college', 'applicant_user',
            'standard_version', 'dean_endorsed_by', 'president_endorsed_by',
            'referred_to_finance_by', 'finance_estimated_by', 'reviewed_by'
        ),
        pk=pk
    )

    if not verify_phase1_report_access(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك بالاطلاع على تقرير هذا الطلب في مرحلته الحالية؛ الصلاحية محصورة بالمستهدفين المعنيين فقط."
        )

    decree_or_license = ""
    if getattr(application, 'establishment_decree_number', None):
        decree_or_license = application.establishment_decree_number
    elif application.institution and application.institution.decree_number:
        decree_or_license = application.institution.decree_number
    else:
        decree_or_license = "غير مسجل"

    history = application.status_history.select_related('changed_by').all().order_by('-created_at')
    latest_invoice = application.invoices.order_by('-issued_at').first()

    # Exact Phase 1 Role-Step Action Flags (STRICT)
    user = request.user
    can_quality_submit_draft = (
        application.status == ApplicationStatus.DRAFT and
        is_authorized_quality_officer(user, application)
    )
    can_dean_sign = (
        application.status == ApplicationStatus.PENDING_DEAN_APPROVAL and
        application.requires_dean_approval and
        is_authorized_college_dean(user, application)
    )
    can_president_sign = (
        application.status == ApplicationStatus.PENDING_PRESIDENT_APPROVAL and
        is_authorized_university_president(user, application) and
        (not application.requires_dean_approval or application.dean_endorsed)
    )
    can_dg_refer_finance = (
        application.status == ApplicationStatus.PENDING_REVIEW and
        is_authorized_dg_accreditation(user)
    )
    can_finance_determine_cost = (
        application.status == ApplicationStatus.PENDING_FINANCE_ESTIMATION and
        is_authorized_dg_finance(user)
    )
    can_dg_final_decision = (
        application.status == ApplicationStatus.PENDING_DG_FINAL_DECISION and
        application.finance_cost_determined and
        bool(application.cost_amount) and
        is_authorized_dg_accreditation(user)
    )
    can_dg_reject_early = (
        application.status == ApplicationStatus.PENDING_REVIEW and
        is_authorized_dg_accreditation(user)
    )
    can_quality_resubmit = (
        application.status == ApplicationStatus.REJECTED and
        is_authorized_quality_officer(user, application)
    )

    context = {
        'app': application,
        'eff_college': application.effective_college,
        'requires_dean': application.requires_dean_approval,
        'establishment_decree_or_license': decree_or_license,
        'history': history,
        'latest_invoice': latest_invoice,
        'now': timezone.now(),
        # Strict Phase 1 action flags
        'can_quality_submit_draft': can_quality_submit_draft,
        'can_dean_sign': can_dean_sign,
        'can_president_sign': can_president_sign,
        'can_dg_refer_finance': can_dg_refer_finance,
        'can_finance_determine_cost': can_finance_determine_cost,
        'can_dg_final_decision': can_dg_final_decision,
        'can_dg_reject_early': can_dg_reject_early,
        'can_quality_resubmit': can_quality_resubmit,
    }
    return render(request, 'accreditation/application_report.html', context)


@login_required
def application_resubmit(request, pk):
    """
    Allows ONLY the authorized Quality Officer (COLLEGE_QUALITY_OFFICER / INSTITUTION_OFFICER)
    to modify a rejected application and re-initiate Phase 1 from the beginning
    (Dean -> President -> DG Accreditation -> Finance -> DG Accreditation, or President directly for single-college).
    """
    from .phase1_views import is_authorized_quality_officer, dispatch_quality_officer_submission

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_quality_officer(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك: تعديل وإعادة إرسال طلب الاعتماد المرفوض مخصص حصراً لمسؤول الجودة المعني."
        )

    if application.status != ApplicationStatus.REJECTED:
        messages.warning(request, "هذا الطلب ليس في حالة مرفوض للتعديل وإعادة التقديم.")
        return redirect('accreditation:application_report', pk=application.pk)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        license_file = request.FILES.get('initial_license_document')
        contact_name = request.POST.get('contact_person_name', '').strip()
        contact_phone = request.POST.get('contact_phone', '').strip()
        contact_email = request.POST.get('contact_email', '').strip()
        decree_num = request.POST.get('establishment_decree_number', '').strip()
        academic_year = request.POST.get('academic_year', '').strip()

        with transaction.atomic():
            if notes:
                application.notes = (application.notes or '') + f"\n[تعديل وإعادة إرسال {timezone.now().strftime('%Y-%m-%d')}]: {notes}"
            if contact_name:
                application.contact_person_name = contact_name
            if contact_phone:
                application.contact_phone = contact_phone
            if contact_email:
                application.contact_email = contact_email
            if decree_num and application.institution:
                application.institution.decree_number = decree_num
                application.institution.save(update_fields=['decree_number'])
            if academic_year:
                application.academic_year = academic_year
            if license_file:
                application.initial_license_document = license_file

            # Reset previous Phase 1 signatures & finance cost so the updated report goes through full official sign-off
            application.dean_endorsed = False
            application.dean_endorsed_by = None
            application.dean_endorsed_at = None
            application.president_endorsed = False
            application.president_endorsed_by = None
            application.president_endorsed_at = None
            application.dg_verified_signatures = False
            application.finance_cost_determined = False
            application.save()

            _, dispatch_msg = dispatch_quality_officer_submission(application, request.user, request=request)

            record_audit_log(
                user=request.user,
                action='APPLICATION_RESUBMITTED_AFTER_REJECTION',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"تعديل وإعادة إرسال تقرير طلب الاعتماد ({application.application_number}) لبدء دورة التوقيعات من جديد",
                request=request
            )

            messages.success(request, f"تم تعديل الطلب بنجاح. {dispatch_msg}")
            return redirect('accreditation:application_report', pk=application.pk)

    return render(request, 'accreditation/application_resubmit.html', {'app': application})


@login_required
def self_study_indicators_edit(request, pk):
    """
    Detailed Self-Study (SSR) entry form for each standard & indicator.
    Phase 2 Strict Rule: ONLY Quality Officers (COLLEGE_QUALITY_OFFICER or INSTITUTION_OFFICER) of that institution/college.
    """
    from .phase1_views import is_authorized_quality_officer, get_dg_accreditation_users
    from .phase2_views import get_council_secretary_users

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college', 'standard_version'),
        pk=pk
    )

    if not is_authorized_quality_officer(request.user, application):
        if request.method == 'POST':
            return HttpResponseForbidden("غير مصرح لك: تعبئة وإرسال مؤشرات التقييم الذاتي مخصص حصراً لمسؤول جودة الكلية أو الجامعة.")
        return redirect('accreditation:self_study_report_view', pk=application.pk)

    if not application.can_start_self_study and application.status not in [
        ApplicationStatus.SITE_VISIT_SCHEDULED,
        ApplicationStatus.SITE_VISIT_COMPLETED,
        ApplicationStatus.DRAFT_REPORT_ISSUED,
        ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
    ]:
        messages.warning(request, "لا يمكن البدء في إعداد التقييم الذاتي قبل موافقة مدير عام الاعتماد والتراخيص وتحديد التكلفة.")
        return redirect('accreditation:application_detail', pk=application.pk)

    ssr, _ = SelfStudyReport.objects.get_or_create(application=application)

    # Determine indicators strictly by application's bound StandardVersion & academic sector
    categories = application.get_applicable_categories()

    all_indicators = []
    for cat in categories:
        for ind in cat.indicators.all().order_by('order'):
            all_indicators.append(ind)

    total_indicators_count = len(all_indicators)

    if request.method == 'POST':
        if ssr.is_locked and not request.user.is_superuser:
            messages.error(request, "تقرير التقييم الذاتي مغلق رسمياً بعد الإرسال ولا يمكن تعديله.")
            return redirect('accreditation:self_study_report_view', pk=application.pk)

        # Process each indicator response
        for ind in all_indicators:
            compliance = request.POST.get(f"compliance_{ind.id}")
            justification = request.POST.get(f"justification_{ind.id}", '').strip()
            strengths = request.POST.get(f"strengths_{ind.id}", '').strip()
            gaps = request.POST.get(f"gaps_{ind.id}", '').strip()
            corrective = request.POST.get(f"corrective_{ind.id}", '').strip()
            responsible = request.POST.get(f"responsible_{ind.id}", '').strip()
            target_date = request.POST.get(f"target_date_{ind.id}") or None

            if compliance:
                SelfStudyIndicatorResponse.objects.update_or_create(
                    report=ssr,
                    indicator=ind,
                    defaults={
                        'compliance_level': compliance,
                        'justification': justification,
                        'strengths': strengths,
                        'gaps_and_weaknesses': gaps,
                        'corrective_actions': corrective,
                        'responsible_party': responsible,
                        'target_completion_date': target_date,
                    }
                )

        # Update overall SSR general fields
        ssr.executive_summary = request.POST.get('executive_summary', ssr.executive_summary)
        ssr.internal_committee_names = request.POST.get('internal_committee_names', ssr.internal_committee_names)
        ssr.methodology = request.POST.get('methodology', ssr.methodology)
        ssr.strengths_overview = request.POST.get('strengths_overview', ssr.strengths_overview)
        ssr.weaknesses_and_challenges = request.POST.get('weaknesses_and_challenges', ssr.weaknesses_and_challenges)
        ssr.save()

        if 'submit_self_study_official' in request.POST:
            # Check completeness
            answered_count = SelfStudyIndicatorResponse.objects.filter(report=ssr).count()
            if answered_count < total_indicators_count and total_indicators_count > 0:
                messages.warning(request, f"تنبيه: لقد قمت بتقييم ({answered_count}) من أصل ({total_indicators_count}) مؤشراً. يجب استكمال جميع المؤشرات قبل التسليم النهائي.")
                return redirect('accreditation:self_study_indicators_edit', pk=application.pk)

            ssr.is_locked = True
            ssr.save()

            is_external_mod = application.status in [
                ApplicationStatus.SITE_VISIT_SCHEDULED,
                ApplicationStatus.DRAFT_REPORT_ISSUED,
                ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
                ApplicationStatus.RESPONSE_SUBMITTED,
                ApplicationStatus.SITE_VISIT_COMPLETED,
            ]
            if is_external_mod:
                try:
                    from apps.accounts.models import UserDocument
                    mod_title = f"تقرير دراسة التقييم الذاتي (النسخة المعدلة بعد ملاحظات المقيم الخارجي) - {application.institution.name} [{application.application_number}]"
                    UserDocument.objects.update_or_create(
                        application=application,
                        doc_type=UserDocument.DocumentType.SELF_STUDY,
                        title=mod_title,
                        defaults={
                            'owner': request.user,
                            'description': f"النسخة المعدلة لتقرير التقييم الذاتي والمؤشرات استجابةً لملاحظات المقيم الخارجي ({application.application_number})",
                            'system_source_url': f"/accreditation/{application.pk}/self-study/report/",
                        }
                    )
                    from apps.accounts.library_service import sync_system_assets_to_library
                    sync_system_assets_to_library()
                except Exception:
                    pass

                # Route modified SSR through Unified Secretariat Hub (القسم 2: تقارير وردود الجامعات)
                hub = SecretariatHubState.for_app(application)
                hub.uni_reply_received_at = timezone.now()
                hub.uni_reply_notes = f"تم تعديل وإعادة إرسال التقييم الذاتي استجابةً لملاحظات المقيم الخارجي ({application.evidences.count()} شاهد)."
                hub.save(update_fields=['uni_reply_received_at', 'uni_reply_notes', 'updated_at'])

                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"وصول النسخة المعدلة للتقييم الذاتي والشواهد من جامعة ({application.institution.name})",
                        message=(
                            f"أرسل مسؤول جودة ({application.institution.name}) النسخة المعدلة من تقرير التقييم الذاتي "
                            f"وبنك الشواهد ({application.evidences.count()} شاهد) للطلب ({application.application_number}) "
                            f"استجابةً لملاحظات التقييم الخارجي. يُعرض في القسم الثاني (إدارة تقارير الجامعات)."
                        ),
                        url="/accreditation/secretariat-hub/?section=2",
                    )
                messages.success(request, "تم بنجاح حفظ وإرسال النسخة المعدلة من تقرير التقييم الذاتي والشواهد إلى سكرتارية الأمانة العامة (القسم الثاني).")
                return redirect('accreditation:self_study_report_view', pk=application.pk)

            if application.status != ApplicationStatus.SELF_EVALUATION_SUBMITTED:
                prev_status = application.status
                application.status = ApplicationStatus.SELF_EVALUATION_SUBMITTED
                application.current_stage = StageChoices.STAGE_2
                application.save()

                ApplicationStatusHistory.objects.create(
                    application=application,
                    from_stage=StageChoices.STAGE_1,
                    to_stage=StageChoices.STAGE_2,
                    from_status=prev_status,
                    to_status=ApplicationStatus.SELF_EVALUATION_SUBMITTED,
                    changed_by=request.user,
                    reason="تسليم التقييم الذاتي المكتمل والأدلة والشواهد رسمياً إلى سكرتارية الأمانة العامة"
                )

                record_audit_log(
                    user=request.user,
                    action='SELF_EVALUATION_SUBMITTED',
                    target_model='SelfStudyReport',
                    target_id=ssr.pk,
                    details=f"تسليم تقرير الدراسة والتقييم الذاتي والشواهد للطلب ({application.application_number})",
                    request=request
                )

                try:
                    from apps.accounts.library_service import sync_system_assets_to_library
                    sync_system_assets_to_library()
                except Exception:
                    pass

            # ALWAYS Update Unified Secretariat Central Hub (القسم 2: إدارة تقارير الجامعات)
            hub = SecretariatHubState.for_app(application)
            hub.uni_report_status = SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI
            hub.ssr_received_at = timezone.now()
            hub.save(update_fields=['uni_report_status', 'ssr_received_at', 'updated_at'])

            try:
                from .secretariat_hub_views import _log_sec_action
                _log_sec_action(
                    section_number=2,
                    action_code='UNI_SSR_SUBMITTED',
                    title=f"وصول تقرير التقييم الذاتي والشواهد ({application.evidences.count()} شاهد) من ({application.institution.name})",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                )
            except Exception:
                pass

            # STRICT Hub & Spoke Notification: EXCLUSIVELY to Unified Council Secretariat (القسم 2) ONLY
            eff_college = application.effective_college
            college_part = f" - {eff_college.name}" if eff_college else ""
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول تقرير التقييم الذاتي والشواهد من جامعة: {application.institution.name}",
                    message=(
                        f"أرسل مسؤول جودة ({application.institution.name}){college_part} التقييم الذاتي (SSR) "
                        f"وبنك الأدلة والشواهد ({application.evidences.count()} شاهد) للطلب رقم ({application.application_number}). "
                        f"يُعرض التقرير والشواهد في القسم الثاني (إدارة تقارير الجامعات) لإحالته إلى الفحص المكتبي."
                    ),
                    url="/accreditation/secretariat-hub/?section=2",
                )

            try:
                from apps.decisions.models import SovereignTransaction
                SovereignTransaction.record_lifecycle_movement(
                    transaction_type=SovereignTransaction.TransactionType.SELF_STUDY_SUBMISSION,
                    subject=f"تسليم تقرير التقييم الذاتي والشواهد ({application.application_number})",
                    description=f"تسليم تقرير التقييم الذاتي المكتمل وبنك الشواهد ({application.evidences.count()} شاهد) لطلب ({application.application_number}) من مؤسسة ({application.institution.name}).",
                    sender=request.user,
                    sending_authority=application.institution.name,
                    receiving_authority="سكرتارية الأمانة العامة الموحدة - القسم الثاني",
                    status=SovereignTransaction.TransactionStatus.SUBMITTED,
                    action_reason="تسليم رسمي لتقرير الدراسة الذاتية وبنك الشواهد",
                    from_status=ApplicationStatus.SELF_EVALUATION_IN_PROGRESS,
                    application=application,
                    prefix='SSR',
                )
            except Exception:
                pass

            messages.success(request, "تم بنجاح إرسال تقرير التقييم الذاتي والأدلة والشواهد رسمياً إلى سكرتارية الأمانة العامة (القسم الثاني: إدارة تقارير الجامعات)، وتم قفل التعديل.")
            return redirect('accreditation:self_study_report_view', pk=application.pk)

        else:
            # Save Draft
            if application.status == ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION:
                application.status = ApplicationStatus.SELF_EVALUATION_IN_PROGRESS
                application.save()

            messages.success(request, "تم حفظ مسودة بيانات التقييم الذاتي بنجاح. يمكنك استكمال بقية المؤشرات في أي وقت.")
            return redirect('accreditation:self_study_indicators_edit', pk=application.pk)

    # Load existing responses
    existing_responses = {
        r.indicator_id: r for r in SelfStudyIndicatorResponse.objects.filter(report=ssr)
    }
    completed_count = len(existing_responses)
    progress_percentage = int((completed_count / total_indicators_count * 100)) if total_indicators_count > 0 else 100

    context = {
        'app': application,
        'ssr': ssr,
        'categories': categories,
        'all_indicators': all_indicators,
        'existing_responses': existing_responses,
        'completed_count': completed_count,
        'total_indicators_count': total_indicators_count,
        'progress_percentage': progress_percentage,
        'compliance_choices': SelfStudyIndicatorResponse.ComplianceLevel.choices,
    }
    return render(request, 'accreditation/self_study_indicators_form.html', context)


@login_required
def self_study_report_view(request, pk):
    """Formatted, comprehensive Self-Study Report (SSR) View."""
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'program', 'standard_version'),
        pk=pk
    )

    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك باستعراض هذا التقرير.")

    if request.user.role == User.Roles.EXTERNAL_REVIEWER:
        from .phase2_views import is_assigned_team_member, has_clean_coi, is_dossier_dispatched
        if not is_assigned_team_member(request.user, application):
            return HttpResponseForbidden("غير مصرح لك: لست عضواً مكلفاً بتحكيم هذا الطلب.")
        if not has_clean_coi(request.user, application):
            return HttpResponseForbidden("يجب توقيع إقرار النزاهة وخلو المصلحة أولاً قبل الاطلاع على التقييم الذاتي والشواهد.")
        if not is_dossier_dispatched(application):
            return HttpResponseForbidden("بانتظار اعتماد خطة الزيارة وإرسال التقييم الذاتي والشواهد من مدير عام التقييم والمراجعة الخارجية أولاً.")

    ssr = get_object_or_404(SelfStudyReport, application=application)

    if request.user.role == User.Roles.EXTERNAL_REVIEWER:
        record_audit_log(
            user=request.user,
            action='SSR_DOSSIER_ACCESSED',
            target_model='SelfStudyReport',
            target_id=ssr.pk,
            details=f"اطلاع المحكم الخارجي على تقرير الدراسة الذاتية للطلب ({application.application_number})",
            request=request
        )

    categories = application.get_applicable_categories()

    responses = {
        r.indicator_id: r for r in SelfStudyIndicatorResponse.objects.filter(report=ssr).select_related('indicator')
    }

    evidences_by_indicator = {}
    for ev in application.evidences.select_related('indicator').all():
        evidences_by_indicator.setdefault(ev.indicator_id, []).append(ev)

    can_dg_refer_to_evaluation = (
        request.user.role == User.Roles.DG_ACCREDITATION and
        application.status in [
            ApplicationStatus.SELF_EVALUATION_SUBMITTED,
            ApplicationStatus.DESK_UNDER_REVIEW,
            ApplicationStatus.DESK_ACCEPTED,
            ApplicationStatus.FINANCIAL_CLEARED,
        ]
    )
    can_dg_assign_team = (
        request.user.role == User.Roles.DG_EVALUATION and
        application.status in [
            ApplicationStatus.REFERRED_TO_EVALUATION,
            ApplicationStatus.DESK_ACCEPTED,
            ApplicationStatus.FINANCIAL_CLEARED,
            ApplicationStatus.PANEL_ASSIGNED,
        ]
    )
    can_sec_desk_review = (
        request.user.role == User.Roles.COUNCIL_SECRETARY and
        application.status in [
            ApplicationStatus.SELF_EVALUATION_SUBMITTED,
            ApplicationStatus.DESK_UNDER_REVIEW,
        ]
    )

    from .phase2_views import (
        is_assigned_chairperson,
        is_assigned_team_member,
        is_initial_visit_plan_dispatched_to_chair,
    )
    from apps.site_visits.models import SiteVisitSchedule
    is_panel_chair = is_assigned_chairperson(request.user, application)
    is_panel_member = is_assigned_team_member(request.user, application) and not is_panel_chair
    visit_plan_ready = is_initial_visit_plan_dispatched_to_chair(application)
    visit_schedule = SiteVisitSchedule.objects.filter(application=application).first()
    my_assigned_tasks = application.reviewer_tasks.filter(assigned_to=request.user) if is_panel_member else []

    context = {
        'app': application,
        'ssr': ssr,
        'categories': categories,
        'responses': responses,
        'evidences_by_indicator': evidences_by_indicator,
        'can_dg_refer_to_evaluation': can_dg_refer_to_evaluation,
        'can_dg_assign_team': can_dg_assign_team,
        'can_sec_desk_review': can_sec_desk_review,
        'is_panel_chair': is_panel_chair,
        'is_panel_member': is_panel_member,
        'visit_plan_ready': visit_plan_ready,
        'visit_schedule': visit_schedule,
        'my_assigned_tasks': my_assigned_tasks,
    }
    return render(request, 'accreditation/self_study_report_view.html', context)


# Numerical scale mapping for valid mathematical comparisons
COMPLIANCE_SCORE_MAP = {
    'MET': 3.0,
    'PARTIALLY_MET': 1.5,
    'NOT_MET': 0.0,
    'INSUFFICIENT_EVIDENCE': 0.0,
}

RUBRIC_SCORE_MAP = {
    'FULLY_MET': 3.0,
    'SUBSTANTIALLY_MET': 2.0,
    'PARTIALLY_MET': 1.0,
    'NOT_MET': 0.0,
}

@login_required
def secretariat_comparison_dashboard(request, pk):
    """
    Compares Institution Self-Assessment vs. External Review Team Assessment side-by-side.
    Accessible to Secretariat (COUNCIL_SECRETARY), Board Members, and Admins.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'program', 'standard_version'),
        pk=pk
    )

    if not (request.user.is_council or request.user.is_board or request.user.is_staff):
        messages.error(request, "غير مصرح لك: مقارنة التقييم الذاتي بالمراجعة الخارجية مخصصة للأمانة الفنية وأعضاء المجلس.")
        return redirect('core_dashboard')

    ssr = getattr(application, 'self_study_report', None)
    categories = application.get_applicable_categories()

    ssr_responses = {}
    if ssr:
        ssr_responses = {
            r.indicator_id: r for r in SelfStudyIndicatorResponse.objects.filter(report=ssr).select_related('indicator')
        }

    # External evaluation scores: average score per indicator if multiple evaluators
    raw_external_scores = IndicatorEvaluationScore.objects.filter(application=application).select_related('indicator', 'evaluator')
    external_by_indicator = {}
    for s in raw_external_scores:
        external_by_indicator.setdefault(s.indicator_id, []).append(s)

    # Evidences per indicator and all application evidences
    all_evidences = application.evidences.select_related('indicator').all()
    evidences_by_indicator = {}
    for ev in all_evidences:
        evidences_by_indicator.setdefault(ev.indicator_id, []).append(ev)

    # Build comparison matrix per standard and per indicator
    comparison_table = []
    category_summary = []
    chart_categories = []
    chart_ssr_averages = []
    chart_ext_averages = []

    for cat in categories:
        cat_ssr_scores = []
        cat_ext_scores = []

        cat_indicators_rows = []
        for ind in cat.indicators.all():
            ssr_resp = ssr_responses.get(ind.id)
            ext_list = external_by_indicator.get(ind.id, [])
            ind_evidences = evidences_by_indicator.get(ind.id, [])

            ssr_score_val = None
            ssr_level_display = "لم يُقيّم"
            if ssr_resp:
                ssr_level_display = ssr_resp.get_compliance_level_display()
                ssr_score_val = COMPLIANCE_SCORE_MAP.get(ssr_resp.compliance_level)
                if ssr_score_val is not None:
                    cat_ssr_scores.append(ssr_score_val)

            ext_score_val = None
            ext_level_display = "لم يُقيّم"
            ext_notes = ""
            if ext_list:
                # Calculate numeric mean
                num_scores = [RUBRIC_SCORE_MAP.get(e.score_level, 0.0) for e in ext_list]
                ext_score_val = round(sum(num_scores) / len(num_scores), 2)
                cat_ext_scores.append(ext_score_val)
                ext_level_display = ext_list[0].get_score_level_display() if len(ext_list) == 1 else f"{ext_score_val:.2f} (متوسط {len(ext_list)} مقيمين)"
                ext_notes = "; ".join([e.strengths or e.weaknesses for e in ext_list if e.strengths or e.weaknesses])

            diff_val = None
            diff_label = "غير متاح"
            if ssr_score_val is not None and ext_score_val is not None:
                diff_val = round(ssr_score_val - ext_score_val, 2)
                diff_label = f"{diff_val:+0.2f}"

            cat_indicators_rows.append({
                'indicator': ind,
                'ssr_response': ssr_resp,
                'ssr_display': ssr_level_display,
                'ssr_numeric': ssr_score_val,
                'external_scores': ext_list,
                'external_display': ext_level_display,
                'external_numeric': ext_score_val,
                'diff_val': diff_val,
                'diff_label': diff_label,
                'ext_notes': ext_notes,
                'evidences': ind_evidences,
            })

        avg_ssr = round(sum(cat_ssr_scores) / len(cat_ssr_scores), 2) if cat_ssr_scores else None
        avg_ext = round(sum(cat_ext_scores) / len(cat_ext_scores), 2) if cat_ext_scores else None

        category_summary.append({
            'category': cat,
            'indicators_count': cat.indicators.count(),
            'avg_ssr': avg_ssr,
            'avg_ext': avg_ext,
            'avg_diff': round(avg_ssr - avg_ext, 2) if (avg_ssr is not None and avg_ext is not None) else None,
            'indicators_rows': cat_indicators_rows,
        })

        chart_categories.append(f"{cat.code}: {cat.title[:20]}...")
        chart_ssr_averages.append(avg_ssr if avg_ssr is not None else 0.0)
        chart_ext_averages.append(avg_ext if avg_ext is not None else 0.0)

    from apps.accreditation.ai_analyzer import AIQualityAnalyzer
    ai_analysis = AIQualityAnalyzer.analyze_application(application)

    # Save comparison report and send to Council if requested by POST
    if request.method == 'POST' and ('save_comparison_report' in request.POST or 'send_to_council' in request.POST or 'ai_generate_draft' in request.POST):
        is_ai_draft = 'ai_generate_draft' in request.POST
        title = request.POST.get('comparison_title', '').strip() or (
            ai_analysis['draft_comparison_title'] if is_ai_draft else f"تقرير مطابقة ومقارنة التقييم الذاتي والخارجي مع الشواهد - {application.application_number}"
        )
        notes = request.POST.get('secretariat_analytical_summary', '').strip() or ai_analysis['draft_analytical_summary']

        comp_report = SecretariatAssessmentComparisonReport.objects.create(
            application=application,
            generated_by=request.user,
            title=title,
            secretariat_analytical_summary=notes,
            comparison_data_json={
                'ai_readiness_score': ai_analysis['readiness_score'],
                'ai_alignment_index': ai_analysis['alignment_index'],
                'ai_recommendation_code': ai_analysis['ai_recommendation_code'],
                'ai_recommendation_label': ai_analysis['ai_recommendation_label'],
                'ai_detected_gaps_count': ai_analysis['total_gaps_count'],
                'chart_categories': chart_categories,
                'chart_ssr_averages': chart_ssr_averages,
                'chart_ext_averages': chart_ext_averages,
                'total_categories': len(category_summary),
                'total_evidences_count': all_evidences.count(),
                'evidences_summary': [
                    {
                        'code': ev.code,
                        'title': ev.title,
                        'indicator_code': ev.indicator.code if ev.indicator else 'عام',
                        'file_url': ev.document_file.url if ev.document_file else '',
                    }
                    for ev in all_evidences
                ],
                'category_summary': [
                    {
                        'category_code': cs['category'].code,
                        'category_name': cs['category'].title,
                        'indicators_count': cs['indicators_count'],
                        'avg_ssr': cs['avg_ssr'],
                        'avg_ext': cs['avg_ext'],
                        'avg_diff': cs['avg_diff'],
                        'indicators': [
                            {
                                'code': ir['indicator'].code,
                                'title': ir['indicator'].title,
                                'ssr_display': ir['ssr_display'],
                                'ssr_numeric': ir['ssr_numeric'],
                                'ext_display': ir['external_display'],
                                'ext_numeric': ir['external_numeric'],
                                'diff_label': ir['diff_label'],
                                'ext_notes': ir['ext_notes'],
                                'evidences': [
                                    {'code': ev.code, 'title': ev.title}
                                    for ev in ir['evidences']
                                ],
                            }
                            for ir in cs['indicators_rows']
                        ]
                    }
                    for cs in category_summary
                ]
            },
            attached_to_council_briefing=not is_ai_draft
        )

        if is_ai_draft:
            record_audit_log(
                user=request.user,
                action='AI_COMPARISON_DRAFT_GENERATED',
                target_model='SecretariatAssessmentComparisonReport',
                target_id=comp_report.pk,
                details=f"توليد مسودة تقرير المقارنة التحليلي بالمساعد الذكي (AI Quality Analyzer) للطلب ({application.application_number}) بمؤشر جاهزية ({ai_analysis['readiness_score']}%)",
                request=request
            )
            try:
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass
            messages.success(
                request,
                f"تم توليد مسودة تقرير المقارنة التحليلي واكتشاف ({ai_analysis['total_gaps_count']}) فجوة بواسطة المساعد الذكي (مؤشر الجاهزية: {ai_analysis['readiness_score']}%) وحفظها في مكتبتي. يمكنك الآن مراجعتها وإحالتها إلى مجلس الإدارة."
            )
            return redirect('accreditation:secretariat_comparison_dashboard', pk=application.pk)

        # Transition application to IN_COUNCIL_REVIEW when comparison report is saved & sent to Council
        if application.status == ApplicationStatus.FINAL_REPORT_READY:
            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.IN_COUNCIL_REVIEW,
                    user=request.user,
                    reason=f"إعداد واعتماد تقرير المقارنة التحليلية مع الشواهد وإحالته لمجلس الإدارة: {title}",
                    request=request
                )
            except ValidationError:
                application.status = ApplicationStatus.IN_COUNCIL_REVIEW
                application.current_stage = StageChoices.STAGE_6
                application.save(update_fields=['status', 'current_stage'])

        record_audit_log(
            user=request.user,
            action='ASSESSMENT_COMPARISON_SAVED',
            target_model='SecretariatAssessmentComparisonReport',
            target_id=comp_report.pk,
            details=f"حفظ وإرسال تقرير مقارنة التقييم الذاتي بالمراجعة الخارجية مع الشواهد ({all_evidences.count()} شاهد) إلى مجلس الإدارة للطلب ({application.application_number})",
            request=request
        )

        # Dispatch notification to Council Board members, Chairman, Vice Chairman, and Secretariat
        board_users = User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.BOARD_MEMBER,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.DG_ACCREDITATION,
                User.Roles.ADMIN,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED
        )
        for b_user in board_users:
            send_notification(
                user=b_user,
                title=f"إحالة تقرير المقارنة التحليلي (التقييم الذاتي والخارجي مع الشواهد) إلى المجلس: {application.application_number}",
                message=(
                    f"تم إعداد واعتماد تقرير المقارنة التحليلية بين التقييم الذاتي "
                    f"والتقييم الخارجي مرفقاً بالشواهد ({all_evidences.count()} وثيقة شاهد) لطلب مؤسسة ({application.institution.name}) "
                    f"رقم ({application.application_number}) وإرساله رسمياً إلى مجلس الإدارة للعرض والتصويت واتخاذ القرار."
                ),
                url=f"/accreditation/{application.pk}/comparison-dashboard/"
            )
            send_notification(
                user=b_user,
                title=f"إحالة ملف الاعتماد المتكامل (17 قسماً) وتقرير المقارنة التحليلي لرئيس وأعضاء مجلس الإدارة: {application.application_number}",
                message=(
                    f"أحال الأمين العام للمجلس تقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) (IN_COUNCIL_REVIEW) "
                    f"لطلب مؤسسة ({application.institution.name}) رقم ({application.application_number}) إلى رئيس وأعضاء مجلس الإدارة "
                    f"للدراسة والتداول والتصويت. اضغط لفتح ملف الاعتماد المتكامل (17 قسماً)."
                ),
                url=f"/accreditation/{application.pk}/dossier-17/"
            )

        try:
            from apps.decisions.models import SovereignTransaction
            SovereignTransaction.record_lifecycle_movement(
                transaction_type=SovereignTransaction.TransactionType.COMMITTEE_REPORT,
                subject=f"إحالة تقرير المقارنة التحليلي وملف الاعتماد المتكامل (17 قسماً) للمجلس ({application.application_number})",
                description=f"اعتماد وإحالة تقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) لطلب ({application.application_number}) إلى رئيس وأعضاء مجلس الإدارة.",
                sender=request.user,
                sending_authority="الأمانة العامة للمجلس - الإدارة العامة للتقييم والمراجعة الخارجية",
                receiving_authority="رئيس وأعضاء مجلس إدارة مجلس الاعتماد الأكاديمي",
                status=SovereignTransaction.TransactionStatus.SUBMITTED,
                action_reason=notes or title,
                from_status=ApplicationStatus.FINAL_REPORT_READY,
                application=application,
                prefix='DOS17',
            )
        except Exception:
            pass

        # Also notify institution that their comparison report has been compiled and referred
        notify_institution(
            institution=application.institution,
            title="اكتمال إعداد التقرير المقارن مع الشواهد وإحالته لمجلس الإدارة",
            message=(
                f"أنهت الأمانة العامة والإدارة العامة للتقييم والمراجعة الخارجية إعداد التقرير المقارن التحليلي الشامل وملف الاعتماد المتكامل (17 قسماً) لطلبكم "
                f"({application.application_number}) وأحالته رسمياً إلى رئيس وأعضاء مجلس الإدارة للعرض والبت النهائي."
            ),
            url=f"/accreditation/{application.pk}/",
            extra_recipients=application.applicant_user
        )

        # Synchronize generated comparison report, 17-section dossier, and evidences into My Library (مكتبتي)
        try:
            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()
        except Exception:
            pass

        messages.success(request, "تم بنجاح اعتماد وحفظ تقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) وإرسالهما رسمياً إلى رئيس وأعضاء مجلس الإدارة وحفظهما في المكتبة.")
        return redirect('accreditation:secretariat_comparison_dashboard', pk=application.pk)

    saved_reports = application.comparison_reports.select_related('generated_by').all().order_by('-created_at')
    from apps.accounts.models import UserDocument
    library_ssr_docs = UserDocument.objects.filter(application=application, doc_type=UserDocument.DocumentType.SELF_STUDY).order_by('created_at')
    library_ext_docs = UserDocument.objects.filter(application=application, doc_type=UserDocument.DocumentType.EXTERNAL_REPORT).order_by('-created_at')

    context = {
        'app': application,
        'ai_analysis': ai_analysis,
        'category_summary': category_summary,
        'chart_categories_json': chart_categories,
        'chart_ssr_averages_json': chart_ssr_averages,
        'chart_ext_averages_json': chart_ext_averages,
        'saved_reports': saved_reports,
        'all_evidences': all_evidences,
        'library_ssr_docs': library_ssr_docs,
        'library_ext_docs': library_ext_docs,
    }
    return render(request, 'accreditation/secretariat_comparison_dashboard.html', context)


@login_required
def secretariat_comparison_export(request, pk):
    """Print / PDF export friendly view of the comparison report."""
    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'program'), pk=pk)

    if not (request.user.is_council or request.user.is_board or request.user.is_staff):
        messages.error(request, "غير مصرح لك باستعراض وثيقة المقارنة الرسمية.")
        return redirect('core_dashboard')

    latest_report = application.comparison_reports.order_by('-created_at').first()
    return render(request, 'accreditation/secretariat_comparison_export.html', {
        'app': application,
        'report': latest_report,
    })


@login_required
def application_dossier_17_view(request, pk):
    """
    Renders and manages the Integrated 17-Section Accreditation Dossier (ملف الاعتماد المتكامل - 17 قسماً)
    alongside the Analytical Comparison Report (تقرير المقارنة التحليلي).
    Allows the Secretary General (COUNCIL_SECRETARY_GENERAL) to endorse and refer the 17-section dossier
    + comparison report (IN_COUNCIL_REVIEW) directly to the Council Chairman and Board Members.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'program', 'standard_version', 'applicant_user', 'reviewed_by', 'president_endorsed_by'
        ),
        pk=pk
    )

    if not (request.user.is_council or request.user.is_board or request.user.is_staff or request.user.is_minister or request.user.is_prime_minister):
        messages.error(request, "غير مصرح لك بالاطلاع على ملف الاعتماد المتكامل (17 قسماً) المعروض على مجلس الإدارة.")
        return redirect('core_dashboard')

    from apps.decisions.models import AccreditationDecision, CouncilMeeting, CouncilAgendaItem, SovereignTransaction

    if request.method == 'POST' and ('refer_dossier_17_to_council' in request.POST or 'send_to_council' in request.POST):
        summary_notes = request.POST.get(
            'secretariat_analytical_summary',
            f"إحالة رسمية من الأمين العام للمجلس لتقرير المقارنة التحليلي وملف الاعتماد المتكامل (17 قسماً) للطلب ({application.application_number}) إلى رئيس وأعضاء مجلس الإدارة."
        ).strip()
        comp_title = request.POST.get(
            'comparison_title',
            f"تقرير المقارنة التحليلي المعتمد وملف الاعتماد المتكامل (17 قسماً) - {application.application_number}"
        ).strip()

        comp_report = application.comparison_reports.order_by('-created_at').first()
        if not comp_report:
            comp_report = SecretariatAssessmentComparisonReport.objects.create(
                application=application,
                generated_by=request.user,
                title=comp_title,
                secretariat_analytical_summary=summary_notes,
                comparison_data_json={'total_evidences_count': application.evidences.count()},
                attached_to_council_briefing=True,
            )
        else:
            if summary_notes:
                comp_report.secretariat_analytical_summary = summary_notes
            comp_report.attached_to_council_briefing = True
            comp_report.save()

        if application.status != ApplicationStatus.IN_COUNCIL_REVIEW:
            try:
                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.IN_COUNCIL_REVIEW,
                    user=request.user,
                    reason=f"إحالة الأمين العام للمجلس لتقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) إلى رئيس وأعضاء مجلس الإدارة",
                    request=request
                )
            except ValidationError:
                application.status = ApplicationStatus.IN_COUNCIL_REVIEW
                application.current_stage = StageChoices.STAGE_6
                application.save(update_fields=['status', 'current_stage'])

        # Optional: Link to a Council Meeting agenda item if meeting_id is provided
        meeting_id = request.POST.get('meeting_id')
        if meeting_id:
            meeting = CouncilMeeting.objects.filter(pk=meeting_id).first()
            if meeting and not CouncilAgendaItem.objects.filter(meeting=meeting, application=application).exists():
                pos = meeting.agenda_items.count() + 1
                CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    position=pos,
                    item_number=f"بند ({pos})",
                    title=f"النظر في ملف الاعتماد المتكامل (17 قسماً): {application.institution.name} ({application.application_number})",
                    item_category=(
                        CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION
                        if application.track == AccreditationTrackType.INSTITUTIONAL
                        else CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION
                    ),
                    referring_entity="الأمين العام للمجلس",
                    presenter_name=request.user.get_full_name() or request.user.username,
                    presenter_user=request.user,
                    description=summary_notes,
                    initial_recommendation=getattr(getattr(application, 'external_report', None), 'get_final_recommendation_display', lambda: 'للدراسة والتصويت')(),
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    application=application,
                )

        record_audit_log(
            user=request.user,
            action='DOSSIER_17_REFERRED_TO_COUNCIL_BOARD',
            target_model='AccreditationApplication',
            target_id=application.pk,
            details=f"اعتماد وإحالة الأمين العام لتقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) للطلب ({application.application_number}) إلى رئيس وأعضاء مجلس الإدارة",
            request=request
        )

        try:
            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()
        except Exception:
            pass

        board_users = User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.BOARD_MEMBER,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.DG_ACCREDITATION,
                User.Roles.ADMIN,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED
        )
        for b_user in board_users:
            send_notification(
                user=b_user,
                title=f"إحالة ملف الاعتماد المتكامل (17 قسماً) وتقرير المقارنة التحليلي لرئيس وأعضاء مجلس الإدارة: {application.application_number}",
                message=(
                    f"أحال الأمين العام للمجلس تقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) (IN_COUNCIL_REVIEW) "
                    f"لطلب مؤسسة ({application.institution.name}) رقم ({application.application_number}) إلى رئيس وأعضاء مجلس الإدارة "
                    f"للدراسة والتداول والتصويت السري واتخاذ القرار."
                ),
                url=f"/accreditation/{application.pk}/dossier-17/"
            )

        messages.success(request, "تم بنجاح اعتماد وإرسال تقرير المقارنة التحليلي + ملف الاعتماد المتكامل (17 قسماً) (IN_COUNCIL_REVIEW) إلى رئيس وأعضاء مجلس الإدارة وحفظهما في مكتبتهم.")
        return redirect('accreditation:application_dossier_17_view', pk=application.pk)

    self_study = getattr(application, 'self_study_report', None)
    external_report = getattr(application, 'external_report', None)
    review_team = getattr(application, 'review_team', None)
    site_visit = getattr(application, 'site_visit', None)
    std_version = application.standard_version
    agenda_item = CouncilAgendaItem.objects.filter(application=application).select_related('meeting').order_by('-id').first()

    dossier = {
        'part_1_institution': application.institution,
        'part_2_program': application.program,
        'part_3_application': application,
        'part_4_self_study_report': self_study,
        'part_5_standards': std_version,
        'part_5_categories': std_version.categories.prefetch_related('indicators').all() if std_version else [],
        'part_6_evidences': application.evidences.select_related('indicator').all(),
        'part_7_self_eval_results': self_study.indicator_responses.select_related('indicator').all() if self_study else [],
        'part_8_desk_reviews': application.desk_reviews.select_related('reviewer').prefetch_related('checklist_items').all(),
        'part_9_site_visit': site_visit,
        'part_9_facilities': site_visit.facility_inspections.all() if site_visit else [],
        'part_9_interviews': site_visit.interviews.all() if site_visit else [],
        'part_10_external_scores': application.indicator_scores.select_related('indicator', 'evaluator').all(),
        'part_11_review_team': review_team,
        'part_11_team_members': review_team.members.select_related('user').all() if review_team else [],
        'part_11_draft_report': external_report,
        'part_12_institution_reply': {
            'text': external_report.institution_reply_text if external_report else '',
            'file': external_report.institution_reply_file if external_report else None,
            'date': external_report.institution_reply_date if external_report else None,
        },
        'part_13_final_external_report': external_report,
        'part_14_comparison_reports': application.comparison_reports.select_related('generated_by').all().order_by('-created_at'),
        'part_15_committee_recommendation': {
            'panel_recommendation': external_report.get_final_recommendation_display() if external_report else 'لم تُحدد بعد',
            'agenda_initial_recommendation': agenda_item.initial_recommendation if agenda_item else 'إحالة لمجلس الإدارة للتصويت والقرار',
        },
        'part_16_previous_decisions': AccreditationDecision.objects.filter(
            application__institution=application.institution
        ).exclude(application=application).select_related('meeting', 'application'),
        'part_16_status_history': application.status_history.select_related('changed_by').all().order_by('-created_at'),
        'part_17_attachments': agenda_item.attachments.all() if agenda_item else [],
    }

    meetings = CouncilMeeting.objects.order_by('-meeting_date')[:15]
    return render(request, 'accreditation/dossier_17_view.html', {
        'app': application,
        'dossier': dossier,
        'agenda_item': agenda_item,
        'meetings': meetings,
        'latest_comparison': dossier['part_14_comparison_reports'].first(),
    })


@login_required
def ai_quality_analyzer_view(request, pk):
    """
    AI Quality Analyzer Dashboard (المساعد الذكي لتحليل الدراسة الذاتية واكتشاف الفجوات واقتراح مسودة تقرير المقارنة التحليلي).
    Analyzes Self-Study narratives, Digital Evidences (SHA-256), External Reviewer Rubrics,
    Site Visit Inspections, and Institution Replies, and allows 1-click generation of the
    Secretariat Analytical Comparison Report draft.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'program', 'standard_version'),
        pk=pk
    )

    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك بالوصول لتحليل هذا الطلب.")
    if not _verify_reviewer_access(request, application):
        return HttpResponseForbidden("غير مصرح لك: لست عضواً في لجنة المحكمين المكلفة بهذا الملف.")
    if not _verify_reviewer_coi_clean(request, application):
        return HttpResponseForbidden("يجب توقيع إقرار النزاهة وخلو المصلحة أولاً قبل الوصول للمساعد الذكي لتحليل الفجوات.")
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_staff:
        from .phase2_views import is_dossier_dispatched
        if not is_dossier_dispatched(application):
            return HttpResponseForbidden("لا يمكن الاطلاع على تحليل الفجوات قبل إرسال الملف والشواهد من سكرتارية الأمانة العامة.")

    from apps.accreditation.ai_analyzer import AIQualityAnalyzer
    ai_analysis = AIQualityAnalyzer.analyze_application(application)

    if request.method == 'POST' and ('generate_comparison_draft' in request.POST or 'ai_generate_draft' in request.POST):
        if not (request.user.is_council or request.user.is_board or request.user.is_staff):
            messages.error(request, "غير مصرح لك: توليد واعتماد مسودة تقرير المقارنة التحليلي مخصص للأمانة العامة والإدارات المختصة.")
            return redirect('accreditation:ai_quality_analyzer', pk=application.pk)

        custom_title = request.POST.get('comparison_title', '').strip() or ai_analysis['draft_comparison_title']
        custom_summary = request.POST.get('secretariat_analytical_summary', '').strip() or ai_analysis['draft_analytical_summary']
        refer_to_council = 'refer_to_council' in request.POST

        comp_report = SecretariatAssessmentComparisonReport.objects.create(
            application=application,
            generated_by=request.user,
            title=custom_title,
            secretariat_analytical_summary=custom_summary,
            comparison_data_json={
                'ai_readiness_score': ai_analysis['readiness_score'],
                'ai_alignment_index': ai_analysis['alignment_index'],
                'ai_evidence_coverage_pct': ai_analysis['evidence_coverage_pct'],
                'ai_recommendation_code': ai_analysis['ai_recommendation_code'],
                'ai_recommendation_label': ai_analysis['ai_recommendation_label'],
                'ai_detected_gaps_count': ai_analysis['total_gaps_count'],
                'total_evidences_count': ai_analysis['total_evidences_count'],
            },
            attached_to_council_briefing=refer_to_council,
        )

        record_audit_log(
            user=request.user,
            action='AI_QUALITY_ANALYSIS_DRAFT_SAVED',
            target_model='SecretariatAssessmentComparisonReport',
            target_id=comp_report.pk,
            details=f"توليد وحفظ مسودة تقرير المقارنة التحليلي عبر المساعد الذكي للطلب ({application.application_number}) بمؤشر جاهزية ({ai_analysis['readiness_score']}%)",
            request=request
        )

        try:
            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()
        except Exception:
            pass

        if refer_to_council:
            if application.status == ApplicationStatus.FINAL_REPORT_READY:
                try:
                    WorkflowEngine.execute_transition(
                        application=application,
                        target_status=ApplicationStatus.IN_COUNCIL_REVIEW,
                        user=request.user,
                        reason=f"إحالة تقرير المقارنة التحليلي المولد بالمساعد الذكي إلى مجلس الإدارة: {custom_title}",
                        request=request
                    )
                except ValidationError:
                    application.status = ApplicationStatus.IN_COUNCIL_REVIEW
                    application.current_stage = StageChoices.STAGE_6
                    application.save(update_fields=['status', 'current_stage'])

            board_users = User.objects.filter(
                role__in=[
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.BOARD_MEMBER,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.DG_EVALUATION,
                    User.Roles.DG_ACCREDITATION,
                ],
                is_active=True
            )
            for b_u in board_users:
                send_notification(
                    user=b_u,
                    title=f"إحالة تقرير التحليل الذكي والمقارنة التحليلية للمجلس: {application.application_number}",
                    message=(
                        f"تم توليد واعتماد تقرير المقارنة التحليلي المدعوم بالمساعد الذكي (مؤشر الجاهزية: {ai_analysis['readiness_score']}%) "
                        f"للطلب ({application.application_number}) وإحالته مع ملف الاعتماد المتكامل (17 قسماً) إلى مجلس الإدارة."
                    ),
                    url=f"/accreditation/{application.pk}/comparison-dashboard/"
                )
            messages.success(request, "تم توليد واعتماد مسودة تقرير المقارنة التحليلي بالمساعد الذكي وإحالته رسمياً إلى مجلس الإدارة وحفظه في مكتبتي.")
            return redirect('accreditation:secretariat_comparison_dashboard', pk=application.pk)

        messages.success(request, "تم توليد وحفظ مسودة تقرير المقارنة التحليلي بالمساعد الذكي بنجاح ومزامنتها في مكتبتي.")
        return redirect('accreditation:secretariat_comparison_dashboard', pk=application.pk)

    return render(request, 'accreditation/ai_quality_analyzer.html', {
        'app': application,
        'ai': ai_analysis,
        'can_generate_draft': (request.user.is_council or request.user.is_board or request.user.is_staff),
    })

