import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.models import User, AuditLog, record_audit_log
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ExternalReviewReport,
    GrievanceAppeal,
    IndicatorEvaluationScore,
    ConflictOfInterestDeclaration,
    SelfStudyIndicatorResponse,
    EvidenceDocument,
    ReviewerDeskReport,
    ReviewerClarificationRequest,
    ReviewerVisitMinutes,
)
from apps.standards.models import AccreditationTrackType, StandardIndicator
from apps.site_visits.models import SiteVisitSchedule
from apps.decisions.models import (
    AccreditationDecision,
    AccreditationCertificate,
    CouncilMeeting,
    CouncilAgendaItem,
    CouncilBallot,
    CouncilMeetingAttendance,
    CouncilMeetingMinutes,
    CouncilResolution,
    CouncilEvaluationDossier,
)
from apps.institutions.models import Institution, AcademicProgram, College
from apps.operations.models import Invoice
from apps.surveillance.models import AnnualMonitoringReport, ContinuousImprovementPlan

logger = logging.getLogger(__name__)

# ==============================================================================
# 1. لوحة تحكم الأمانة العامة وإدارات الاعتماد والتقييم (Secretariat Portal)
# ==============================================================================

SECRETARIAT_ROLES = [
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.ADMIN,
]

@login_required
def secretariat_dashboard(request):
    """
    غرفة العمليات المركزية المخصصة للأمانة العامة والإدارة العامة للاعتماد والتراخيص
    والإدارة العامة للتقييم والمراجعة الخارجية.
    """
    user = request.user
    if not (user.is_superuser or user.role in SECRETARIAT_ROLES):
        raise PermissionDenied("غير مصرح لك بدخول بوابة الأمانة العامة والإدارات الفنية.")

    # Unified Secretariat (COUNCIL_SECRETARY) goes unconditionally into the 9-Section Central Hub
    if user.role == User.Roles.COUNCIL_SECRETARY:
        from apps.accreditation.secretariat_hub_views import secretariat_hub_dashboard
        return secretariat_hub_dashboard(request)

    # DG Accreditation & Licensing goes unconditionally into its dedicated 4-Section Hub
    if user.role == User.Roles.DG_ACCREDITATION:
        from apps.accreditation.dg_accreditation_hub_views import dg_accreditation_hub_dashboard
        return dg_accreditation_hub_dashboard(request)

    # DG Evaluation & External Review goes unconditionally into its dedicated 5-Section Hub
    if user.role == User.Roles.DG_EVALUATION:
        from apps.accreditation.dg_evaluation_hub_views import dg_evaluation_hub_dashboard
        return dg_evaluation_hub_dashboard(request)

    # Secretary General goes unconditionally into his dedicated 4-Section Executive Hub
    if user.role == User.Roles.COUNCIL_SECRETARY_GENERAL:
        from apps.accreditation.secgen_hub_views import secgen_hub_dashboard
        return secgen_hub_dashboard(request)

    directorate = request.GET.get('directorate', 'all')  # 'all', 'accreditation', 'evaluation', 'secretariat'
    active_tab = request.GET.get('tab', 'desk_review')    # 'desk_review', 'teams', 'visits', 'council_ready', 'all_apps'
    is_dg_accreditation = (user.role == User.Roles.DG_ACCREDITATION)
    is_dg_evaluation = (user.role == User.Roles.DG_EVALUATION)
    is_council_secretary = (user.role == User.Roles.COUNCIL_SECRETARY)
    is_secgen = (user.role == User.Roles.COUNCIL_SECRETARY_GENERAL)

    # Phase 1 & 2 Strict Queues (EXCLUSIVELY tailored by role)
    if is_dg_accreditation:
        dg_phase1_incoming_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.PENDING_REVIEW
        ).select_related('institution', 'college', 'program', 'president_endorsed_by', 'dean_endorsed_by').order_by('-updated_at')
        dg_phase1_costed_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.PENDING_DG_FINAL_DECISION
        ).select_related('institution', 'college', 'program', 'finance_estimated_by').order_by('-updated_at')
        dg_phase2_ssr_apps = AccreditationApplication.objects.filter(
            status__in=[ApplicationStatus.SELF_EVALUATION_SUBMITTED, ApplicationStatus.DESK_ACCEPTED]
        ).select_related('institution', 'college', 'program').order_by('-updated_at')
    else:
        dg_phase1_incoming_apps = AccreditationApplication.objects.none()
        dg_phase1_costed_apps = AccreditationApplication.objects.none()
        dg_phase2_ssr_apps = AccreditationApplication.objects.none()

    if is_dg_evaluation:
        dg_eval_team_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.REFERRED_TO_EVALUATION
        ).select_related('institution', 'college', 'program').order_by('-updated_at')
        dg_eval_dispatch_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.PANEL_ASSIGNED
        ).select_related('institution', 'college', 'program', 'review_team__chairperson').order_by('-updated_at')
        dg_eval_final_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.FINAL_REPORT_READY
        ).select_related('institution', 'college', 'program', 'review_team__chairperson').order_by('-updated_at')
    else:
        dg_eval_team_apps = AccreditationApplication.objects.none()
        dg_eval_dispatch_apps = AccreditationApplication.objects.none()
        dg_eval_final_apps = AccreditationApplication.objects.none()

    if is_council_secretary:
        sec_desk_queue_apps = AccreditationApplication.objects.filter(
            status__in=[ApplicationStatus.SELF_EVALUATION_SUBMITTED, ApplicationStatus.DESK_UNDER_REVIEW]
        ).select_related('institution', 'college', 'program').order_by('-updated_at')
    else:
        sec_desk_queue_apps = AccreditationApplication.objects.none()

    # Phase 3 Exclusive Queue for Secretary General ONLY
    if is_secgen:
        secgen_phase3_dossiers = CouncilEvaluationDossier.objects.filter(
            status__in=[
                CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS,
                CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION,
                CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN,
            ]
        ).select_related('application__institution', 'application__program').order_by('-updated_at')
    else:
        secgen_phase3_dossiers = CouncilEvaluationDossier.objects.none()

    # Phase 3 Queue for DG Accreditation to forward App Report + SSR to SecGen
    if is_dg_accreditation:
        dg_acc_phase3_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.FINAL_REPORT_READY
        ).select_related('institution', 'program').order_by('-updated_at')
    else:
        dg_acc_phase3_apps = AccreditationApplication.objects.none()

    # --- 1. الإحصائيات والمؤشرات التنفيذية الدقيقة ---
    intake_pending_count = (
        dg_phase1_incoming_apps.count() + dg_phase1_costed_apps.count()
        if is_dg_accreditation
        else AccreditationApplication.objects.filter(status=ApplicationStatus.SUBMITTED).count()
    )

    desk_review_count = AccreditationApplication.objects.filter(
        status=ApplicationStatus.DESK_UNDER_REVIEW
    ).count()

    deficiency_count = AccreditationApplication.objects.filter(
        status=ApplicationStatus.DESK_DEFICIENCY
    ).count()

    panel_formation_count = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.DESK_ACCEPTED,
            ApplicationStatus.FINANCIAL_CLEARED,
        ]
    ).count()

    active_visits_count = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.PANEL_ASSIGNED,
            ApplicationStatus.SITE_VISIT_SCHEDULED,
            ApplicationStatus.SITE_VISIT_COMPLETED,
        ]
    ).count()

    draft_reports_count = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.DRAFT_REPORT_ISSUED,
            ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
            ApplicationStatus.RESPONSE_SUBMITTED,
        ]
    ).count()

    final_reports_ready_count = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.FINAL_REPORT_READY,
            ApplicationStatus.IN_COUNCIL_REVIEW,
        ]
    ).count()

    certified_evaluators_count = User.objects.filter(
        role=User.Roles.EXTERNAL_REVIEWER,
        is_certified_evaluator=True
    ).count()

    active_grievances_count = GrievanceAppeal.objects.filter(
        status__in=[
            GrievanceAppeal.AppealStatus.SUBMITTED,
            GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_REVIEW,
        ]
    ).count()

    unpaid_invoices_count = Invoice.objects.filter(
        status=Invoice.PaymentStatus.UNPAID
    ).count()

    # --- 2. قوائم الطلبات المصنفة وفق دورة العمل الإجرائية ---
    base_apps = AccreditationApplication.objects.select_related(
        'institution',
        'program',
        'standard_version'
    ).prefetch_related(
        'review_team',
        'review_team__members'
    )

    # أ. طابور الفحص المكتبي واستيفاء النواقص (مع عزل طلبات المرحلة الأولى حصراً لمدير عام الاعتماد)
    desk_statuses = [
        ApplicationStatus.DESK_UNDER_REVIEW,
        ApplicationStatus.DESK_DEFICIENCY,
        ApplicationStatus.SUBMITTED,
        ApplicationStatus.SELF_EVALUATION_SUBMITTED,
    ]
    if is_dg_accreditation:
        desk_statuses.extend([
            ApplicationStatus.PENDING_REVIEW,
            ApplicationStatus.PENDING_DG_FINAL_DECISION,
        ])
    desk_review_apps = base_apps.filter(status__in=desk_statuses).order_by('-updated_at')

    # ب. طابور تشكيل واعتماد فرق التحكيم الخارجي
    panel_assignment_apps = base_apps.filter(
        status__in=[
            ApplicationStatus.DESK_ACCEPTED,
            ApplicationStatus.FINANCIAL_CLEARED,
        ]
    ).order_by('created_at')

    # ج. طابور الزيارات الميدانية ومسودات التقارير
    site_visit_apps = base_apps.filter(
        status__in=[
            ApplicationStatus.PANEL_ASSIGNED,
            ApplicationStatus.SITE_VISIT_SCHEDULED,
            ApplicationStatus.SITE_VISIT_COMPLETED,
            ApplicationStatus.DRAFT_REPORT_ISSUED,
            ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
            ApplicationStatus.RESPONSE_SUBMITTED,
        ]
    ).order_by('-updated_at')

    # د. طابور الإحالة لمجلس الإدارة وقرار الاعتماد
    council_ready_apps = base_apps.filter(
        status__in=[
            ApplicationStatus.FINAL_REPORT_READY,
            ApplicationStatus.IN_COUNCIL_REVIEW,
        ]
    ).order_by('created_at')

    # هـ. سجل كافة الطلبات النشطة (باستثناء مسودات وطلبات الجامعات الداخلية غير المرسلة للأمانة)
    excluded_active = [
        ApplicationStatus.DRAFT,
        ApplicationStatus.PENDING_DEAN_APPROVAL,
        ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
        ApplicationStatus.FULL_ACCREDITATION,
        ApplicationStatus.CONDITIONAL_ACCREDITATION,
        ApplicationStatus.DENIED,
        ApplicationStatus.REJECTED,
    ]
    if not is_dg_accreditation:
        excluded_active.extend([
            ApplicationStatus.PENDING_REVIEW,
            ApplicationStatus.PENDING_FINANCE_ESTIMATION,
            ApplicationStatus.PENDING_DG_FINAL_DECISION,
        ])
    all_active_apps = base_apps.exclude(status__in=excluded_active).order_by('-updated_at')[:25]

    # سجل آخر العمليات التدقيقية الخاصة بالأمانة العامة
    recent_audit_logs = AuditLog.objects.filter(
        action__in=[
            'DESK_REVIEW_COMPLETED',
            'DEFICIENCY_REQUESTED',
            'REVIEW_TEAM_ASSIGNED',
            'SITE_VISIT_SCHEDULED',
            'FINAL_REPORT_SUBMITTED',
            'STATUS_TRANSITION',
        ]
    ).select_related('user').order_by('-created_at')[:10]

    context = {
        'directorate': directorate,
        'active_tab': active_tab,
        'is_dg_accreditation': is_dg_accreditation,
        'is_dg_evaluation': is_dg_evaluation,
        'is_council_secretary': is_council_secretary,
        'is_secgen': is_secgen,
        'dg_phase1_incoming_apps': dg_phase1_incoming_apps,
        'dg_phase1_costed_apps': dg_phase1_costed_apps,
        'dg_phase2_ssr_apps': dg_phase2_ssr_apps,
        'dg_acc_phase3_apps': dg_acc_phase3_apps,
        'dg_eval_team_apps': dg_eval_team_apps,
        'dg_eval_dispatch_apps': dg_eval_dispatch_apps,
        'dg_eval_final_apps': dg_eval_final_apps,
        'sec_desk_queue_apps': sec_desk_queue_apps,
        'secgen_phase3_dossiers': secgen_phase3_dossiers,
        'intake_pending_count': intake_pending_count,
        'desk_review_count': desk_review_count,
        'deficiency_count': deficiency_count,
        'panel_formation_count': panel_formation_count,
        'active_visits_count': active_visits_count,
        'draft_reports_count': draft_reports_count,
        'final_reports_ready_count': final_reports_ready_count,
        'certified_evaluators_count': certified_evaluators_count,
        'active_grievances_count': active_grievances_count,
        'unpaid_invoices_count': unpaid_invoices_count,
        'desk_review_apps': desk_review_apps,
        'panel_assignment_apps': panel_assignment_apps,
        'site_visit_apps': site_visit_apps,
        'council_ready_apps': council_ready_apps,
        'all_active_apps': all_active_apps,
        'recent_audit_logs': recent_audit_logs,
        'user_role': user.role,
    }

    return render(request, 'dashboard/roles/secretariat_dashboard.html', context)


# ==============================================================================
# 2. لوحات التحكم للمستهدفين الآخرين (مع العزل التام لبيانات الدولة)
# ==============================================================================

@login_required
def institution_dashboard(request):
    """
    لوحة تحكم ممثل المؤسسة التعليمية (عميد مركز التطوير وضمان الجودة).
    معزولة 100% لتقتصر حصراً على بيانات جامعته وملفاتها دون أي إحصائيات عامة للدولة.
    تتضمن: إعداد الدراسة الذاتية والشواهد، طوارئ استيفاء النواقص، الزيارات الميدانية،
    ممارسة حق الرد المؤسسي، فواتير ورسوم الاعتماد، الرقابة والتحسين السنوي، والطعون.
    """
    user = request.user
    # Strict college isolation: College Dean / College Quality Officer belong exclusively to College Portal
    if not user.is_superuser and user.role in [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.COLLEGE_DEAN]:
        return redirect('portal:college_dashboard')
    if not (user.is_superuser or user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT]):
        raise PermissionDenied("غير مصرح لك بدخول بوابة ممثل المؤسسة التعليمية.")

    inst = user.institution
    if not inst and not user.is_superuser:
        messages.warning(request, "لم يتم ربط حسابك بأي مؤسسة تعليمية حتى الآن. يرجى مراجعة مدير النظام.")

    active_tab = request.GET.get('tab', 'active_apps')  # 'active_apps', 'deficiencies', 'field_visits', 'finances', 'surveillance', 'grievances'

    apps_qs = AccreditationApplication.objects.filter(institution=inst).select_related(
        'program', 'standard_version', 'review_team__chairperson', 'self_study_report'
    ).prefetch_related(
        'evidences', 'self_study_report__indicator_responses'
    ).order_by('-created_at') if inst else AccreditationApplication.objects.none()

    decisions_qs = AccreditationDecision.objects.filter(application__institution=inst).select_related(
        'certificate', 'application__program'
    ).order_by('-decision_date') if inst else AccreditationDecision.objects.none()

    invoices_qs = Invoice.objects.filter(
        application__institution=inst
    ).select_related('application', 'fee_schedule').order_by('-issued_at') if inst else Invoice.objects.none()

    # مؤشرات المسار الوطني (مع احتساب المسار الطبي fallback إلى البرامجي عند عدم وجود مؤشرات طبية منفصلة)
    prog_ind_count = StandardIndicator.objects.filter(category__track=AccreditationTrackType.PROGRAMMATIC).count()
    med_ind_count = StandardIndicator.objects.filter(category__track=AccreditationTrackType.MEDICAL_PROGRAMMATIC).count()
    track_indicator_counts = {
        AccreditationTrackType.INSTITUTIONAL: StandardIndicator.objects.filter(category__track=AccreditationTrackType.INSTITUTIONAL).count(),
        AccreditationTrackType.PROGRAMMATIC: prog_ind_count,
        AccreditationTrackType.MEDICAL_PROGRAMMATIC: med_ind_count or prog_ind_count,
    }

    # تفصيل ملفات الطلبات النشطة مع نسب الإنجاز الذاتي
    active_apps_data = []
    for app in apps_qs:
        total_inds = track_indicator_counts.get(app.track, 0)
        has_ssr = hasattr(app, 'self_study_report') and app.self_study_report is not None
        answered_inds = app.self_study_report.indicator_responses.count() if has_ssr else 0
        progress_pct = int((answered_inds / total_inds) * 100) if total_inds > 0 else 0
        evidence_count = app.evidences.count()
        visit = getattr(app, 'site_visit', None)
        report = getattr(app, 'external_report', None)

        active_apps_data.append({
            'app': app,
            'total_inds': total_inds,
            'answered_inds': answered_inds,
            'progress_pct': progress_pct,
            'evidence_count': evidence_count,
            'visit': visit,
            'report': report,
        })

    # طوارئ النواقص
    deficiency_apps = [item for item in active_apps_data if item['app'].status == ApplicationStatus.DESK_DEFICIENCY]

    # طلبات الزيارة الميدانية وحق الرد المؤسسي
    field_visits_apps = [
        item for item in active_apps_data if item['app'].status in [
            ApplicationStatus.PANEL_ASSIGNED,
            ApplicationStatus.SITE_VISIT_SCHEDULED,
            ApplicationStatus.SITE_VISIT_COMPLETED,
            ApplicationStatus.DRAFT_REPORT_ISSUED,
            ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
            ApplicationStatus.RESPONSE_SUBMITTED,
        ]
    ]

    # الفواتير
    unpaid_invoices = invoices_qs.filter(status=Invoice.PaymentStatus.UNPAID)
    paid_invoices = invoices_qs.filter(status=Invoice.PaymentStatus.PAID)

    # الرقابة والتحسين السنوي
    cip_plans = ContinuousImprovementPlan.objects.filter(decision__application__institution=inst).order_by('-submitted_at') if inst else ContinuousImprovementPlan.objects.none()
    amr_reports = AnnualMonitoringReport.objects.filter(decision__application__institution=inst).order_by('-submission_date') if inst else AnnualMonitoringReport.objects.none()

    # التظلمات والطعون
    grievances = GrievanceAppeal.objects.filter(application__institution=inst).order_by('-submission_date') if inst else GrievanceAppeal.objects.none()

    # عدادات
    accredited_count = decisions_qs.filter(decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION).count()
    conditional_count = decisions_qs.filter(decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION).count()

    from apps.institutions.license_vault_views import get_scoped_licenses_queryset
    from apps.institutions.models import HigherEducationLicense
    scoped_licenses = get_scoped_licenses_queryset(user)
    vault_final_count = scoped_licenses.filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()
    vault_initial_count = scoped_licenses.filter(
        license_type=HigherEducationLicense.LicenseType.INITIAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()

    context = {
        'institution': inst,
        'active_tab': active_tab,
        'apps_qs': apps_qs,
        'active_apps_data': active_apps_data,
        'deficiency_apps': deficiency_apps,
        'field_visits_apps': field_visits_apps,
        'invoices_qs': invoices_qs,
        'unpaid_invoices': unpaid_invoices,
        'paid_invoices': paid_invoices,
        'cip_plans': cip_plans,
        'amr_reports': amr_reports,
        'grievances': grievances,
        'decisions_qs': decisions_qs,
        # عدادات الأداء
        'active_apps_count': len([x for x in active_apps_data if x['app'].status not in [ApplicationStatus.FULL_ACCREDITATION, ApplicationStatus.CONDITIONAL_ACCREDITATION, ApplicationStatus.DENIED, ApplicationStatus.REJECTED]]),
        'deficiency_count': len(deficiency_apps),
        'unpaid_invoices_count': unpaid_invoices.count(),
        'accredited_count': accredited_count,
        'conditional_count': conditional_count,
        'vault_licenses_count': scoped_licenses.count(),
        'vault_final_count': vault_final_count,
        'vault_initial_count': vault_initial_count,
        'user_role': user.role,
    }
    return render(request, 'dashboard/roles/institution_dashboard.html', context)


@login_required
def president_dashboard(request):
    """
    لوحة تحكم رئيس الجامعة / المفوض القانوني.
    معزولة 100% لاستعراض محفظة الجودة والاعتماد لكليات وبرامج الجامعة حصراً،
    المصادقة والتفويض الرئاسي للطلبات، اعتماد الردود الرسمية، متابعة سريان الشهادات،
    ورفع الطعون والتظلمات.
    """
    user = request.user
    if not (user.is_superuser or user.role == User.Roles.UNIVERSITY_PRESIDENT):
        raise PermissionDenied("غير مصرح لك بدخول بوابة رئيس الجامعة.")

    inst = user.institution
    active_tab = request.GET.get('tab', 'endorsements')  # 'endorsements', 'portfolio', 'certificates', 'responses', 'appeals', 'finances'

    apps_qs = AccreditationApplication.objects.filter(institution=inst).select_related(
        'program', 'standard_version'
    ).order_by('-created_at') if inst else AccreditationApplication.objects.none()

    decisions_qs = AccreditationDecision.objects.filter(application__institution=inst).select_related(
        'certificate', 'application__program'
    ).order_by('-decision_date') if inst else AccreditationDecision.objects.none()

    # 1. طلبات بانتظار توقيع واعتماد رئيس الجامعة الرسمي (بعد توقيع العميد في متعددة الكليات، أو مباشرة في الكلية الواحدة)
    pending_endorsements = apps_qs.filter(
        status=ApplicationStatus.PENDING_PRESIDENT_APPROVAL
    ).select_related('college', 'program__college', 'dean_endorsed_by', 'applicant_user')

    # 2. كليات وبرامج الجامعة
    colleges = College.objects.filter(institution=inst).prefetch_related('departments', 'programs') if inst else College.objects.none()
    total_programs_count = AcademicProgram.objects.filter(college__institution=inst).count() if inst else 0

    # 3. الشهادات والقرارات
    active_certs = decisions_qs.filter(certificate__status=AccreditationCertificate.CertificateStatus.ACTIVE)
    conditional_certs = decisions_qs.filter(decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION)

    # 4. مسودات تقارير بانتظار اعتماد رد الجامعة
    replies_pending_endorsement = apps_qs.filter(
        status__in=[
            ApplicationStatus.DRAFT_REPORT_ISSUED,
            ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
        ]
    )

    # 5. التظلمات الرسمية
    appeals = GrievanceAppeal.objects.filter(application__institution=inst).order_by('-submission_date') if inst else GrievanceAppeal.objects.none()

    # 6. الموقف المالي
    invoices = Invoice.objects.filter(application__institution=inst).select_related('application', 'fee_schedule').order_by('-issued_at') if inst else Invoice.objects.none()
    unpaid_total = sum(inv.total_amount for inv in invoices.filter(status=Invoice.PaymentStatus.UNPAID))

    from apps.institutions.license_vault_views import get_scoped_licenses_queryset
    from apps.institutions.models import HigherEducationLicense
    scoped_licenses = get_scoped_licenses_queryset(user)

    context = {
        'institution': inst,
        'active_tab': active_tab,
        'apps_qs': apps_qs,
        'pending_endorsements': pending_endorsements,
        'colleges': colleges,
        'total_programs_count': total_programs_count,
        'decisions_qs': decisions_qs,
        'active_certs': active_certs,
        'conditional_certs': conditional_certs,
        'replies_pending_endorsement': replies_pending_endorsement,
        'appeals': appeals,
        'invoices': invoices,
        'unpaid_total': unpaid_total,
        # عدادات القيادة
        'pending_endorsements_count': pending_endorsements.count(),
        'active_certs_count': active_certs.count(),
        'conditional_certs_count': conditional_certs.count(),
        'colleges_count': colleges.count(),
        'vault_licenses_count': scoped_licenses.count(),
        'vault_final_count': scoped_licenses.filter(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).count(),
        'vault_initial_count': scoped_licenses.filter(
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).count(),
        'user_role': user.role,
    }
    return render(request, 'dashboard/roles/president_dashboard.html', context)


@login_required
def college_dashboard(request):
    """
    لوحة تحكم عميد الكلية ومسؤول وحدة ضمان الجودة بالكلية (College Portal).
    معزولة 100% لتقتصر حصراً على نطاق الكلية التابع لها (College Scoped Multi-tenancy).
    تتيح إدارة أقسام وبرامج الكلية، متابعة جاهزية البرامج الأكاديمية للاعتماد،
    الإشراف على الدراسة الذاتية الميدانية للبرنامج، استعراض الشواهد والأدلة،
    والتنسيق المباشر مع مركز الجودة ورئاسة الجامعة.
    """
    user = request.user
    
    # 1. Verification of Access
    allowed_roles = [
        User.Roles.COLLEGE_DEAN,
        User.Roles.COLLEGE_QUALITY_OFFICER,
        User.Roles.UNIVERSITY_PRESIDENT,
        User.Roles.INSTITUTION_OFFICER,
        User.Roles.ADMIN,
    ]
    if not (user.is_superuser or user.role in allowed_roles):
        raise PermissionDenied("غير مصرح لك بدخول بوابة عمادة ووحدة جودة الكلية.")

    # 2. Determine College Scope
    target_college_id = request.GET.get('college_id')
    college = None

    if user.is_superuser or user.role in [User.Roles.ADMIN, User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER]:
        if target_college_id:
            qs = College.objects.select_related('institution', 'dean_user', 'quality_officer_user').prefetch_related('departments', 'programs')
            if not user.is_superuser and user.institution:
                qs = qs.filter(institution=user.institution)
            college = qs.filter(pk=target_college_id).first()
        elif user.institution:
            college = College.objects.filter(institution=user.institution).first()
    else:
        # College Dean or College Quality Officer — strict college isolation (never fall back to an unrelated college)
        col_qs = College.objects.select_related(
            'institution', 'dean_user', 'quality_officer_user'
        ).prefetch_related('departments', 'programs')
        if user.college_id:
            college = col_qs.filter(pk=user.college_id).first()
        elif user.role == User.Roles.COLLEGE_DEAN:
            qs = col_qs.filter(dean_user=user)
            if user.institution_id:
                qs = qs.filter(institution_id=user.institution_id)
            college = qs.first()
        elif user.role == User.Roles.COLLEGE_QUALITY_OFFICER:
            qs = col_qs.filter(quality_officer_user=user)
            if user.institution_id:
                qs = qs.filter(institution_id=user.institution_id)
            college = qs.first()

        if college and target_college_id and target_college_id.isdigit() and int(target_college_id) != college.id:
            raise PermissionDenied("محظور: لا تملك صلاحية الاطلاع على بيانات كلية أخرى غير كليتك.")

    if not college:
        messages.warning(request, "لم يتم تحديد أو ربط حسابك بكلية معينة حتى الآن. يرجى مراجعة رئاسة الجامعة أو مدير النظام.")
        return redirect('core_dashboard')

    # Security Check: Ensure scoped access
    if not user.is_superuser and user.institution_id and college.institution_id != user.institution_id:
        raise PermissionDenied("محظور: لا تملك صلاحية الاطلاع على بيانات كليات خارج جامعتك.")

    # 3. College Departments & Programs
    departments = college.departments.all()
    programs = college.programs.select_related('department').all()

    # 4. Applications belonging to this college (both programmatic and college-linked institutional)
    apps_qs = AccreditationApplication.objects.filter(
        Q(program__college=college) | Q(college=college)
    ).distinct().select_related(
        'program', 'college', 'standard_version', 'self_study_report', 'applicant_user', 'dean_endorsed_by', 'president_endorsed_by'
    ).prefetch_related(
        'evidences', 'self_study_report__indicator_responses'
    ).order_by('-created_at')

    # Phase 1 Strict Queue for College Dean ONLY
    pending_dean_apps = (
        apps_qs.filter(status=ApplicationStatus.PENDING_DEAN_APPROVAL)
        if user.role == User.Roles.COLLEGE_DEAN
        else AccreditationApplication.objects.none()
    )
    can_create_app = user.role in [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER]

    # Calculate indicators total for programmatic track
    total_prog_inds = StandardIndicator.objects.filter(category__track=AccreditationTrackType.PROGRAMMATIC).count()

    programs_status_data = []
    for prog in programs:
        app = apps_qs.filter(program=prog).first()
        ssr_done = False
        answered_inds = 0
        progress_pct = 0
        evidence_count = 0
        if app:
            evidence_count = app.evidences.count()
            if hasattr(app, 'self_study_report') and app.self_study_report:
                answered_inds = app.self_study_report.indicator_responses.count()
                progress_pct = int((answered_inds / total_prog_inds) * 100) if total_prog_inds > 0 else 0
                ssr_done = getattr(app.self_study_report, 'is_locked', False) or getattr(app.self_study_report, 'is_submitted', False)

        programs_status_data.append({
            'program': prog,
            'app': app,
            'answered_inds': answered_inds,
            'total_inds': total_prog_inds,
            'progress_pct': progress_pct,
            'evidence_count': evidence_count,
            'ssr_done': ssr_done,
        })

    # Available sister colleges in same institution for switching (if president or institution officer)
    sister_colleges = College.objects.filter(institution=college.institution).exclude(id=college.id) if (user.role in [User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER, User.Roles.ADMIN] or user.is_superuser) else College.objects.none()

    active_tab = request.GET.get('tab', 'programs')  # 'programs', 'departments', 'applications', 'self_study'

    from apps.institutions.license_vault_views import get_scoped_licenses_queryset
    from apps.institutions.models import HigherEducationLicense, AcademicProgram
    from apps.institutions.views import _get_assignable_users_for_institution

    scoped_licenses = get_scoped_licenses_queryset(user, institution=college.institution, college=college)
    usable_final_licenses = scoped_licenses.filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    )

    can_manage_college_dean_ops = (
        user.is_superuser
        or user.role == User.Roles.ADMIN
        or (user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id == college.institution_id)
        or (user.role == User.Roles.COLLEGE_DEAN and (college.dean_user_id == user.id or user.college_id == college.id))
    )
    assignable_qo_users = (
        _get_assignable_users_for_institution(
            college.institution,
            target_role=User.Roles.COLLEGE_QUALITY_OFFICER,
            exclude_user_id=user.pk,
        )
        if can_manage_college_dean_ops
        else User.objects.none()
    )

    context = {
        'college': college,
        'institution': college.institution,
        'departments': departments,
        'programs': programs,
        'programs_status_data': programs_status_data,
        'apps_qs': apps_qs,
        'pending_dean_apps': pending_dean_apps,
        'can_create_app': can_create_app,
        'sister_colleges': sister_colleges,
        'active_tab': active_tab,
        'total_programs_count': programs.count(),
        'total_departments_count': departments.count(),
        'active_apps_count': apps_qs.exclude(status__in=[ApplicationStatus.FULL_ACCREDITATION, ApplicationStatus.DENIED]).count(),
        'accredited_programs_count': apps_qs.filter(status=ApplicationStatus.FULL_ACCREDITATION).count(),
        'vault_licenses_count': scoped_licenses.count(),
        'vault_final_count': usable_final_licenses.count(),
        'vault_initial_count': scoped_licenses.filter(
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).count(),
        'usable_final_licenses': usable_final_licenses,
        'is_dean': user.role == User.Roles.COLLEGE_DEAN or (user.role == User.Roles.UNIVERSITY_PRESIDENT and college.institution.is_single_college),
        'is_quality_officer': user.role == User.Roles.COLLEGE_QUALITY_OFFICER or (user.role == User.Roles.INSTITUTION_OFFICER and college.institution.is_single_college),
        'can_edit': user.is_superuser or user.role in [User.Roles.ADMIN, User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER],
        'can_manage_college_dean_ops': can_manage_college_dean_ops,
        'assignable_qo_users': assignable_qo_users,
        'degree_levels': AcademicProgram.DegreeLevel.choices,
        'study_systems': AcademicProgram.StudySystem.choices,
    }
    return render(request, 'dashboard/roles/college_dashboard.html', context)


@login_required
def reviewer_dashboard(request):
    """
    لوحة تحكم المحكّم والخبير الخارجي المستقل (رئيس الفريق / العضو).
    معزولة 100% عن إحصائيات الدولة وتقتصر حصراً على الطلبات المعين فيها،
    مع إدارة إقرارات النزاهة (COI)، ومصفوفة تقييم المعايير والمؤشرات (Rubrics)،
    وجدولة الزيارات الميدانية، وصياغة مسودات التقارير وحق الرد المؤسسي.
    """
    user = request.user
    if not (user.is_superuser or user.role == User.Roles.EXTERNAL_REVIEWER or user.is_reviewer):
        raise PermissionDenied("غير مصرح لك بدخول بوابة المحكمين والخبراء.")

    if user.role == User.Roles.EXTERNAL_REVIEWER:
        from apps.accreditation.reviewer_hub_views import reviewer_hub_dashboard
        return reviewer_hub_dashboard(request)

    active_tab = request.GET.get('tab', 'active_tasks')  # 'active_tasks', 'coi', 'rubrics', 'visits', 'reports', 'history'

    # جلب كافة الطلبات المعين فيها المحكم سواء كرئيس فريق أو كعضو مشارك
    raw_assigned = AccreditationApplication.objects.filter(
        Q(review_team__members__user=user) | Q(review_team__chairperson=user)
    ).distinct().select_related(
        'institution',
        'program',
        'review_team',
        'review_team__chairperson'
    ).prefetch_related(
        'review_team__members',
        'coi_declarations'
    ).order_by('-updated_at')

    # حساب إجمالي مؤشرات المعايير الوطنية لكل مسار (مؤسسي / برامجي / طبي) مسبقاً
    rev_prog_cnt = StandardIndicator.objects.filter(category__track=AccreditationTrackType.PROGRAMMATIC).count()
    rev_med_cnt = StandardIndicator.objects.filter(category__track=AccreditationTrackType.MEDICAL_PROGRAMMATIC).count()
    track_indicator_counts = {
        AccreditationTrackType.INSTITUTIONAL: StandardIndicator.objects.filter(category__track=AccreditationTrackType.INSTITUTIONAL).count(),
        AccreditationTrackType.PROGRAMMATIC: rev_prog_cnt,
        AccreditationTrackType.MEDICAL_PROGRAMMATIC: rev_med_cnt or rev_prog_cnt,
    }

    # تفصيل ومعالجة بيانات كل طلب مسند للمحكم
    assigned_dossiers = []
    pending_coi_list = []
    clean_active_list = []
    chair_lead_list = []
    visits_list = []
    reports_lead_list = []
    completed_reviews_list = []

    as_chair_count = 0
    as_member_count = 0
    total_evaluated_scores_count = IndicatorEvaluationScore.objects.filter(evaluator=user).count()

    for app in raw_assigned:
        is_chair = (app.review_team and app.review_team.chairperson_id == user.id)
        if is_chair:
            as_chair_count += 1
        else:
            as_member_count += 1

        # 1. فحص إقرار النزاهة وخلو المصلحة (COI)
        coi = app.coi_declarations.filter(reviewer=user).first()
        if not coi or not coi.signed_at:
            coi_status = 'PENDING'
            coi_badge = 'بانتظار التوقيع'
        elif coi.is_conflict_acknowledged:
            coi_status = 'CONFLICT'
            coi_badge = 'يوجد تعارض مصالح'
        else:
            coi_status = 'CLEAN'
            coi_badge = 'معتمد وخالٍ من التعارض'

        # 2. مصفوفة التقييم بالمؤشرات ونسبة الإنجاز للمحكم
        total_inds = track_indicator_counts.get(app.track, 0)
        evaluated_inds = IndicatorEvaluationScore.objects.filter(application=app, evaluator=user).count()
        progress_pct = int((evaluated_inds / total_inds) * 100) if total_inds > 0 else 0

        # 3. بيانات الزيارة الميدانية المرتبطة
        visit = SiteVisitSchedule.objects.filter(application=app).first()

        # 4. بيانات مسودة التقرير الخارجي وحق الرد والتقارير الجديدة
        report = ExternalReviewReport.objects.filter(application=app).first()
        desk_report = ReviewerDeskReport.objects.filter(application=app).first()
        clarifications_count = ReviewerClarificationRequest.objects.filter(application=app).count()
        visit_minutes = ReviewerVisitMinutes.objects.filter(application=app).first()

        dossier = {
            'application': app,
            'is_chair': is_chair,
            'role_in_team': 'رئيس فريق التحكيم' if is_chair else 'عضو خبير مشارك',
            'coi': coi,
            'coi_status': coi_status,
            'coi_badge': coi_badge,
            'total_indicators': total_inds,
            'evaluated_indicators': evaluated_inds,
            'remaining_indicators': max(0, total_inds - evaluated_inds),
            'progress_pct': progress_pct,
            'visit': visit,
            'report': report,
            'desk_report': desk_report,
            'clarifications_count': clarifications_count,
            'visit_minutes': visit_minutes,
        }

        assigned_dossiers.append(dossier)

        # التصنيف في القوائم الإجرائية
        if coi_status == 'PENDING':
            pending_coi_list.append(dossier)
        else:
            if app.status in [
                ApplicationStatus.PANEL_ASSIGNED,
                ApplicationStatus.SITE_VISIT_SCHEDULED,
                ApplicationStatus.SITE_VISIT_COMPLETED,
                ApplicationStatus.DRAFT_REPORT_ISSUED,
                ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
                ApplicationStatus.RESPONSE_SUBMITTED,
            ]:
                clean_active_list.append(dossier)

            if visit:
                visits_list.append(dossier)

            if is_chair:
                chair_lead_list.append(dossier)
                if app.status in [
                    ApplicationStatus.SITE_VISIT_COMPLETED,
                    ApplicationStatus.DRAFT_REPORT_ISSUED,
                    ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
                    ApplicationStatus.RESPONSE_SUBMITTED,
                    ApplicationStatus.FINAL_REPORT_READY,
                ]:
                    reports_lead_list.append(dossier)

            if app.status in [
                ApplicationStatus.FINAL_REPORT_READY,
                ApplicationStatus.IN_COUNCIL_REVIEW,
                ApplicationStatus.FULL_ACCREDITATION,
                ApplicationStatus.CONDITIONAL_ACCREDITATION,
                ApplicationStatus.DENIED,
            ]:
                completed_reviews_list.append(dossier)

    context = {
        'active_tab': active_tab,
        'assigned_dossiers': assigned_dossiers,
        'pending_coi_list': pending_coi_list,
        'clean_active_list': clean_active_list,
        'chair_lead_list': chair_lead_list,
        'visits_list': visits_list,
        'reports_lead_list': reports_lead_list,
        'completed_reviews_list': completed_reviews_list,
        # عدادات الأداء التشغيلية للمحكم
        'total_assigned_count': len(assigned_dossiers),
        'as_chair_count': as_chair_count,
        'as_member_count': as_member_count,
        'pending_coi_count': len(pending_coi_list),
        'active_clean_count': len(clean_active_list),
        'visits_count': len(visits_list),
        'reports_lead_count': len(reports_lead_list),
        'completed_count': len(completed_reviews_list),
        'total_evaluated_scores_count': total_evaluated_scores_count,
        # بيانات السجل الوطني للمحكم
        'is_certified': getattr(user, 'is_certified_evaluator', False),
        'cert_number': getattr(user, 'evaluator_certificate_number', ''),
        'academic_title': getattr(user, 'academic_title', ''),
        'specialization': getattr(user, 'specialization', ''),
    }
    return render(request, 'dashboard/roles/reviewer_dashboard.html', context)


# ==============================================================================
# 3. لوحة تحكم ومداولات مجلس إدارة مجلس الاعتماد الأكاديمي (Council Board Portal)
# ==============================================================================

BOARD_ROLES = [
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.ADMIN,
]

@login_required
def council_dashboard(request):
    """
    غرفة قيادة ومداولات مجلس إدارة مجلس الاعتماد الأكاديمي.
    إدارة الجلسات الرسمية، التحقق من النصاب، التصويت السري الإلكتروني،
    ترجيح كفة التعادل لرئيس المجلس (المادة 6)، إصدار قرارات الاعتماد الرسمية،
    وتوثيق محاضر الجلسات والتكليفات.
    """
    user = request.user
    if not (user.is_superuser or user.role in BOARD_ROLES):
        raise PermissionDenied("غير مصرح لك بدخول منصة مجلس الإدارة وغرفة المداولات.")

    # Phase 8 Dedicated Hubs: Strict separation between Council Chairman (6 sections) and Board Members (4 sections)
    if user.role == User.Roles.COUNCIL_CHAIRMAN:
        from apps.decisions.council_hubs_views import chairman_hub_dashboard
        return chairman_hub_dashboard(request)

    if user.role in [User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN]:
        from apps.decisions.council_hubs_views import board_member_hub_dashboard
        return board_member_hub_dashboard(request)

    active_tab = request.GET.get('tab', 'ballots')  # 'ballots', 'meetings', 'docket', 'decisions', 'minutes', 'resolutions', 'appeals'

    now = timezone.now()
    # 1. الجلسة المنعقدة حالياً أو أقرب جلسة مجدولة
    in_session_meeting = CouncilMeeting.objects.filter(
        status=CouncilMeeting.MeetingStatus.IN_SESSION
    ).select_related('chairperson_user', 'secretary_user').prefetch_related('agenda_items', 'attendances').first()

    upcoming_meeting = None
    if not in_session_meeting:
        upcoming_meeting = CouncilMeeting.objects.filter(
            status__in=[
                CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
                CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
            ],
            meeting_date__gte=now.date()
        ).select_related('chairperson_user', 'secretary_user').order_by('meeting_date', 'meeting_time').first()

    current_focus_meeting = in_session_meeting or upcoming_meeting

    # 2. جلسات الاقتراع والتصويت السري (Open / Tie Ballots)
    open_ballots_qs = CouncilBallot.objects.filter(
        status=CouncilBallot.BallotStatus.OPEN
    ).select_related('meeting', 'agenda_item', 'application__institution', 'application__program')

    open_ballots = []
    for b in open_ballots_qs:
        has_voted = False
        if hasattr(b, 'voter_records'):
            has_voted = b.voter_records.filter(voter=user).exists()
        open_ballots.append({
            'ballot': b,
            'has_voted': has_voted,
        })

    tie_ballots = CouncilBallot.objects.filter(
        tie_occurred=True,
        tie_broken_by_chairperson=False
    ).select_related('meeting', 'agenda_item', 'application__institution', 'application__program')

    # 3. جدول الطلبات والملفات الجاهزة للعرض على مجلس الإدارة للبت
    pending_applications = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.FINAL_REPORT_READY,
            ApplicationStatus.IN_COUNCIL_REVIEW,
        ]
    ).select_related('institution', 'program', 'review_team__chairperson').order_by('created_at')

    # 4. طعون وتظلمات بانتظار قرار المجلس النهائي
    pending_board_grievances = GrievanceAppeal.objects.filter(
        status__in=[
            GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_REVIEW,
            GrievanceAppeal.AppealStatus.SUBMITTED,
        ]
    ).select_related('application__institution', 'application__program').order_by('-submission_date')

    # 5. قرارات الاعتماد والشهادات الرسمية الصادرة
    recent_decisions = AccreditationDecision.objects.select_related(
        'application__institution',
        'application__program',
        'meeting',
        'certificate'
    ).order_by('-decision_date', '-created_at')[:8]

    full_accredited_count = AccreditationDecision.objects.filter(decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION).count()
    conditional_accredited_count = AccreditationDecision.objects.filter(decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION).count()
    denied_count = AccreditationDecision.objects.filter(decision_type=AccreditationDecision.DecisionType.DENIED).count()

    # 6. محاضر الجلسات الرسمية
    all_meetings = CouncilMeeting.objects.select_related('chairperson_user', 'secretary_user').prefetch_related('agenda_items', 'attendances', 'ballots', 'resolutions').order_by('-meeting_date')[:12]
    pending_minutes = CouncilMeetingMinutes.objects.exclude(status=CouncilMeetingMinutes.MinutesStatus.APPROVED).select_related('meeting')
    
    # 7. القرارات والتكليفات الصادرة
    resolutions = CouncilResolution.objects.select_related('meeting', 'agenda_item', 'responsible_user').order_by('-issue_date')[:10]

    # 8. دعوات الحضور الخاصة بالعضو المسجل
    my_invitations = CouncilMeetingAttendance.objects.filter(member=user).select_related('meeting').order_by('-meeting__meeting_date')[:5]

    # صلاحيات خاصة بالرئيس
    is_chairman_user = (user.role == User.Roles.COUNCIL_CHAIRMAN)

    # Phase 3 Queues for Council Chairman & Invited Board Members
    chairman_incoming_dossiers = (
        CouncilEvaluationDossier.objects.filter(
            status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN
        ).select_related('application__institution', 'application__program', 'compiled_by').order_by('-sent_to_chairman_at')
        if is_chairman_user else CouncilEvaluationDossier.objects.none()
    )
    phase3_meetings = (
        CouncilMeeting.objects.prefetch_related('docketed_dossiers', 'attendances').order_by('-created_at')[:10]
        if is_chairman_user
        else CouncilMeeting.objects.filter(attendances__member=user).distinct().prefetch_related('docketed_dossiers').order_by('-created_at')[:10]
    )

    context = {
        'active_tab': active_tab,
        'chairman_incoming_dossiers': chairman_incoming_dossiers,
        'phase3_meetings': phase3_meetings,
        'current_focus_meeting': current_focus_meeting,
        'in_session_meeting': in_session_meeting,
        'upcoming_meeting': upcoming_meeting,
        'open_ballots': open_ballots,
        'tie_ballots': tie_ballots,
        'pending_applications': pending_applications,
        'pending_board_grievances': pending_board_grievances,
        'recent_decisions': recent_decisions,
        'all_meetings': all_meetings,
        'pending_minutes': pending_minutes,
        'resolutions': resolutions,
        'my_invitations': my_invitations,
        'is_chairman_user': is_chairman_user,
        # عدادات الأداء
        'open_ballots_count': len(open_ballots),
        'tie_ballots_count': tie_ballots.count(),
        'pending_apps_count': pending_applications.count(),
        'pending_grievances_count': pending_board_grievances.count(),
        'total_decisions_count': full_accredited_count + conditional_accredited_count + denied_count,
        'full_accredited_count': full_accredited_count,
        'conditional_accredited_count': conditional_accredited_count,
        'denied_count': denied_count,
        'pending_minutes_count': pending_minutes.count(),
        'user_role': user.role,
    }
    return render(request, 'dashboard/roles/council_dashboard.html', context)


# ==============================================================================
# 4. توجيهات سريعة للوحات المتخصصة القائمة في النظام
# ==============================================================================

@login_required
def finance_dashboard(request):
    if request.user.role == User.Roles.DG_FINANCE_ADMIN or request.user.is_superuser:
        from apps.accreditation.dg_finance_hub_views import dg_finance_hub_dashboard
        return dg_finance_hub_dashboard(request)
    return redirect('operations:invoices_list')

@login_required
def legal_dashboard(request):
    if request.user.role == User.Roles.LEGAL_DIRECTOR or request.user.is_superuser:
        from apps.accreditation.legal_director_hub_views import legal_director_hub_dashboard
        return legal_director_hub_dashboard(request)
    return redirect('grievances:list')

@login_required
def surveillance_dashboard(request):
    return redirect('surveillance:dashboard')
