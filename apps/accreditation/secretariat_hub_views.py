"""
Unified Secretariat Central Hub Views (بوابة سكرتارية الأمانة العامة الموحدة — 9 أقسام)
========================================================================================
سكرتارية واحدة موحدة (COUNCIL_SECRETARY) تعمل كوسيط مركزي وحيد بين:
  - الجامعات (طلبات الاعتماد، التقييم الذاتي والشواهد، ردود الجامعة، التظلمات، التسديد)
  - فريق المقيمين الخارجيين (التكليفات، إقرارات النزاهة، خطط الزيارة، التقارير الأولية والنهائية)
  - مدراء عموم الأمانة العامة (الاعتماد والتراخيص، التقييم والمراجعة الخارجية، الشؤون المالية)
  - لجان التظلمات والإدارات العليا وأمين عام الأمانة العامة.

الأقسام التسعة:
  1. إدارة طلبات الاعتماد من الجامعات
  2. إدارة تقارير الجامعات (التقييم الذاتي والشواهد وردود الجامعة)
  3. إدارة تقارير فريق المقيم الخارجي (التقييم الأولي، شواهد الزيارة الميدانية، التقييم النهائي، خطط الزيارات)
  4. إدارة الفحص المكتبي (الفحص -> توقيع مدير الاعتماد -> مدير التقييم -> تكليف الفريق -> إقرار النزاهة -> إرسال التقييم الذاتي -> إرسال خطة الزيارة)
  5. التقارير الجاهزة والنهائية
  6. طلبات التظلم (استقبال التظلمات -> رئيس لجنة التظلمات | قرارات المجلس النهائية -> المؤسسة المتظلمة)
  7. لوائح وترشيحات وسياسات الإدارات العليا
  8. إدارة التكليفات المالية والإخلاءات
  9. الملفات الجاهزة لإرسالها إلى أمين عام الأمانة
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.operations.models import Invoice
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal
from apps.decisions.models import (
    CouncilPolicy,
    BoardNomination,
    CouncilEvaluationDossier,
)
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    StageChoices,
    SecretariatHubState,
    SecretariatItemDispatch,
    SecretariatActionLog,
    FinalExternalEvaluationReport,
    ReviewerClarificationRequest,
)
from .workflow import WorkflowEngine
from .phase1_views import (
    _dedupe_users,
    is_authorized_dg_accreditation,
    is_authorized_dg_finance,
    get_dg_accreditation_users,
    get_dg_finance_users,
    get_university_decision_trio,
    get_university_presidents_for_app,
    get_quality_officers_for_app,
)
from .phase2_views import (
    get_council_secretary_users,
    get_dg_evaluation_users,
    is_authorized_council_secretary,
    get_clean_team_users,
)


# ==============================================================================
# HELPERS
# ==============================================================================

def _is_secretariat_operator(user):
    """Strictly ONLY the unified COUNCIL_SECRETARY (or system superuser/admin)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.COUNCIL_SECRETARY or user.is_superuser
        )
    )


def _get_secgen_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.COUNCIL_SECRETARY_GENERAL,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _get_grievance_chair_users():
    return _dedupe_users(
        User.objects.filter(
            role__in=[User.Roles.GRIEVANCE_COMMITTEE_MEMBER, User.Roles.LEGAL_DIRECTOR],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _get_users_by_role(role_code):
    return _dedupe_users(
        User.objects.filter(
            role=role_code,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _log_sec_action(section_number, action_code, title, actor, application=None, target_role='', notes=''):
    SecretariatActionLog.objects.create(
        section_number=section_number,
        application=application,
        action_code=action_code,
        title=title,
        actor=actor,
        target_role=target_role,
        notes=notes,
    )


def _hub_redirect(section_number):
    return redirect(f"/accreditation/secretariat-hub/?section={section_number}")


def _sync_legacy_applications_into_hub():
    """
    Ensures any pre-existing applications in active statuses automatically have a
    SecretariatHubState row so the 9-section hub immediately displays real live data.
    """
    active_apps = AccreditationApplication.objects.filter(
        secretariat_hub__isnull=True
    ).exclude(
        status__in=[
            ApplicationStatus.DRAFT,
            ApplicationStatus.PENDING_DEAN_APPROVAL,
            ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
        ]
    )[:100]
    for app in active_apps:
        hub = SecretariatHubState.for_app(app)
        changed = False
        if app.status == ApplicationStatus.PENDING_REVIEW:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI
            hub.app_received_at = app.president_endorsed_at or app.updated_at
            changed = True
        elif app.status == ApplicationStatus.PENDING_FINANCE_ESTIMATION:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.finance_status = SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE
            changed = True
        elif app.status == ApplicationStatus.PENDING_DG_FINAL_DECISION:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.finance_status = SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE
            changed = True
        elif app.status in [ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION, ApplicationStatus.SELF_EVALUATION_IN_PROGRESS]:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            inv = app.invoices.order_by('-issued_at').first()
            hub.finance_status = (
                SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED
                if (inv and inv.status == 'PAID')
                else SecretariatHubState.FinanceStatus.SENT_COST_TO_UNI
            )
            changed = True
        elif app.status == ApplicationStatus.SELF_EVALUATION_SUBMITTED:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI
            hub.ssr_received_at = app.updated_at
            changed = True
        elif app.status in [ApplicationStatus.DESK_UNDER_REVIEW, ApplicationStatus.DESK_DEFICIENCY]:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.PENDING_DESK_REVIEW
            changed = True
        elif app.status == ApplicationStatus.DESK_ACCEPTED:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.DESK_COMPLETED
            changed = True
        elif app.status == ApplicationStatus.REFERRED_TO_EVALUATION:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
            changed = True
        elif app.status in [ApplicationStatus.PANEL_ASSIGNED, ApplicationStatus.SITE_VISIT_SCHEDULED]:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            team = getattr(app, 'review_team', None)
            if team and team.dossier_dispatched_to_team:
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
            else:
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
            changed = True
        elif app.status in [ApplicationStatus.FINAL_REPORT_READY, ApplicationStatus.IN_COUNCIL_REVIEW]:
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
            hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.archived_in_ready_reports = True
            hub.ready_for_secgen = True
            changed = True
        if changed:
            hub.save()

    # Reconcile any existing SecretariatHubState rows whose application already submitted SSR
    # via the indicators form or legacy endpoints while uni_report_status remained NONE
    stale_ssr_hubs = SecretariatHubState.objects.filter(
        uni_report_status=SecretariatHubState.UniReportStatus.NONE,
        application__status__in=[
            ApplicationStatus.SELF_EVALUATION_SUBMITTED,
            ApplicationStatus.DESK_UNDER_REVIEW,
            ApplicationStatus.DESK_DEFICIENCY,
            ApplicationStatus.DESK_ACCEPTED,
            ApplicationStatus.REFERRED_TO_EVALUATION,
            ApplicationStatus.PANEL_ASSIGNED,
            ApplicationStatus.SITE_VISIT_SCHEDULED,
        ],
    ).select_related('application')[:50]
    for hub in stale_ssr_hubs:
        app_status = hub.application.status
        if app_status == ApplicationStatus.SELF_EVALUATION_SUBMITTED:
            hub.uni_report_status = SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI
            hub.ssr_received_at = hub.ssr_received_at or hub.application.updated_at
            hub.save(update_fields=['uni_report_status', 'ssr_received_at', 'updated_at'])
        else:
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.ssr_received_at = hub.ssr_received_at or hub.application.updated_at
            if hub.desk_status == SecretariatHubState.DeskReviewFlowStatus.NONE:
                if app_status in [ApplicationStatus.DESK_UNDER_REVIEW, ApplicationStatus.DESK_DEFICIENCY]:
                    hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.PENDING_DESK_REVIEW
                elif app_status == ApplicationStatus.DESK_ACCEPTED:
                    hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.DESK_COMPLETED
                elif app_status == ApplicationStatus.REFERRED_TO_EVALUATION:
                    hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
                else:
                    hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
            hub.save(update_fields=['uni_report_status', 'ssr_received_at', 'desk_status', 'updated_at'])


# ==============================================================================
# MAIN 9-SECTION SECRETARIAT CENTRAL HUB DASHBOARD
# ==============================================================================

@login_required
def secretariat_hub_dashboard(request):
    """
    غرفة عمليات سكرتارية الأمانة العامة الموحدة (9 أقسام).
    حصرية لسكرتارية الأمانة العامة (COUNCIL_SECRETARY) أو مدير النظام.
    """
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة سكرتارية الأمانة العامة الموحدة (9 أقسام) مخصصة حصراً لسكرتارية الأمانة العامة."
        )

    _sync_legacy_applications_into_hub()

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 10:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    base_hub_qs = SecretariatHubState.objects.select_related(
        'application__institution',
        'application__college',
        'application__program__college',
        'application__review_team__chairperson',
        'application__site_visit',
        'dg_acc_app_signed_by',
        'dg_acc_ssr_signed_by',
        'clearance_confirmed_by',
        'sent_to_secgen_by',
    ).prefetch_related(
        'application__invoices',
        'application__evidences',
        'application__review_team__members__user',
        'application__coi_declarations',
    )

    # 1. القسم الأول: إدارة طلبات الاعتماد من الجامعات
    sec1_items = base_hub_qs.exclude(
        app_intake_status=SecretariatHubState.AppIntakeStatus.NONE
    ).order_by('-updated_at')
    sec1_pending_count = sec1_items.filter(
        app_intake_status__in=[
            SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI,
            SecretariatHubState.AppIntakeStatus.DG_ACC_REJECTED,
        ]
    ).count()

    # 2. القسم الثاني: إدارة تقارير الجامعات (التقييم الذاتي والشواهد + ردود وملاحظات الجامعة)
    sec2_items = base_hub_qs.filter(
        Q(uni_report_status__in=[
            SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI,
            SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW,
        ]) | Q(uni_reply_received_at__isnull=False)
    ).order_by('-updated_at')
    sec2_pending_count = sec2_items.filter(
        uni_report_status=SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI
    ).count()
    sec2_clarifications = ReviewerClarificationRequest.objects.select_related(
        'application__institution', 'requested_by'
    ).order_by('-created_at')[:30]

    # 3. القسم الثالث: إدارة تقارير فريق المقيم الخارجي
    sec3_items = base_hub_qs.filter(
        Q(prelim_report_status__in=[
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
            SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
            SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        ]) |
        Q(site_visit_evidence_status__in=[
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
            SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
            SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        ]) |
        Q(final_report_status__in=[
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
            SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
            SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        ]) |
        Q(visit_plan_received_at__isnull=False)
    ).order_by('-updated_at')
    sec3_pending_count = sec3_items.filter(
        Q(prelim_report_status=SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR) |
        Q(site_visit_evidence_status=SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR) |
        Q(final_report_status=SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR) |
        Q(desk_status=SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL)
    ).count()

    # 4. القسم الرابع: إدارة الفحص المكتبي والتنسيق مع فريق التقييم
    sec4_items = base_hub_qs.exclude(
        desk_status=SecretariatHubState.DeskReviewFlowStatus.NONE
    ).order_by('-updated_at')
    sec4_pending_count = sec4_items.filter(
        desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.PENDING_DESK_REVIEW,
            SecretariatHubState.DeskReviewFlowStatus.DESK_COMPLETED,
            SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR,
            SecretariatHubState.DeskReviewFlowStatus.DG_ACC_REJECTED_SSR,
            SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC,
            SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL,
        ]
    ).count()

    # 5. القسم الخامس: التقارير الجاهزة والنهائية
    sec5_items = base_hub_qs.filter(
        Q(archived_in_ready_reports=True) |
        Q(app_intake_status=SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED) |
        Q(desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR,
        ]) |
        Q(final_report_status__in=[
            SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
            SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        ])
    ).order_by('-updated_at')
    sec5_count = sec5_items.count()

    # 6. القسم السادس: طلبات التظلم (الوسيط المركزي: استقبال -> القانونية -> عودة للسكرتارية -> الأمين العام)
    sec6_grievances = RegistryGrievanceAppeal.objects.select_related(
        'institution', 'decision__application', 'submitted_by', 'resolved_by', 'finance_cleared_by'
    ).prefetch_related('secretariat_dispatches').order_by('-submission_date')
    sec6_incoming_grievances = sec6_grievances.filter(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_LEGAL,
            RegistryGrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
            RegistryGrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_SECGEN,
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN,
            RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED,
            RegistryGrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER,
            RegistryGrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL,
            RegistryGrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN,
        ]
    )
    sec6_final_decisions = sec6_grievances.filter(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.FINAL_UPHELD,
            RegistryGrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
            RegistryGrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
            RegistryGrievanceAppeal.AppealStatus.FORMALLY_REJECTED,
        ]
    )
    sec6_pending_count = sec6_incoming_grievances.filter(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
            RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
        ]
    ).count() + sec6_final_decisions.exclude(
        secretariat_dispatches__item_kind=SecretariatItemDispatch.ItemKind.GRIEVANCE_RULING_TO_UNI
    ).count()

    # 7. القسم السابع: لوائح وترشيحات وسياسات الإدارات العليا
    sec7_policies = CouncilPolicy.objects.prefetch_related('secretariat_dispatches').order_by('-updated_at')
    sec7_nominations = BoardNomination.objects.prefetch_related('secretariat_dispatches').order_by('-updated_at')
    sec7_count = sec7_policies.count() + sec7_nominations.count()

    # 8. القسم الثامن: إدارة التكليفات المالية والإخلاءات
    sec8_items = base_hub_qs.exclude(
        finance_status=SecretariatHubState.FinanceStatus.NONE
    ).order_by('-updated_at')
    sec8_pending_count = sec8_items.filter(
        finance_status__in=[
            SecretariatHubState.FinanceStatus.READY_FOR_FINANCE,
            SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE,
            SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE,
        ]
    ).count()
    sec8_invoices = Invoice.objects.select_related('application__institution').order_by('-issued_at')[:30]

    # 9. القسم التاسع: الملفات الجاهزة لإرسالها إلى أمين عام الأمانة
    sec9_items = base_hub_qs.filter(
        Q(ready_for_secgen=True) |
        Q(sent_to_secgen=True) |
        Q(final_report_status__in=[
            SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
            SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        ])
    ).order_by('-updated_at')
    sec9_pending_count = sec9_items.filter(sent_to_secgen=False).count()

    recent_logs = SecretariatActionLog.objects.filter(
        section_number=active_section
    ).select_related('actor', 'application__institution')[:20]

    # 10. القسم العاشر: طلبات افتتاح الكليات والأقسام والبرامج ودورات التحسين المستمر
    from apps.institutions.models import OpeningRequest, HigherEducationLicense
    from apps.surveillance.models import ImprovementSurveillanceCycle

    sec10_opening_action_required = OpeningRequest.objects.filter(
        stage__in=[
            OpeningRequest.Stage.STAGE_3_DESK_REVIEW,
            OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO,
            OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION,
        ]
    ).select_related('institution', 'target_college').order_by('-updated_at')
    sec10_opening_all = OpeningRequest.objects.exclude(
        stage=OpeningRequest.Stage.STAGE_1_DRAFT
    ).select_related('institution', 'target_college').order_by('-updated_at')[:30]
    sec10_cycles_action_required = ImprovementSurveillanceCycle.objects.filter(
        current_stage__in=[
            ImprovementSurveillanceCycle.Stage.STAGE_1_OPENED,
            ImprovementSurveillanceCycle.Stage.STAGE_2_PLAN_REVIEW,
            ImprovementSurveillanceCycle.Stage.STAGE_3_DESK_REVIEW,
            ImprovementSurveillanceCycle.Stage.STAGE_5_COMPARATIVE_ANALYSIS,
        ]
    ).select_related('decision__application__institution', 'decision__application__program').order_by('-updated_at')
    sec10_cycles_all = ImprovementSurveillanceCycle.objects.select_related(
        'decision__application__institution', 'decision__application__program'
    ).order_by('-updated_at')[:25]
    sec10_licenses_count = HigherEducationLicense.objects.count()
    sec10_pending_count = sec10_opening_action_required.count() + sec10_cycles_action_required.count()

    sections_meta = [
        {'num': 1, 'title': '1. إدارة طلبات الاعتماد من الجامعات', 'icon': 'fa-inbox', 'badge': sec1_pending_count, 'total': sec1_items.count()},
        {'num': 2, 'title': '2. إدارة تقارير الجامعات', 'icon': 'fa-file-lines', 'badge': sec2_pending_count, 'total': sec2_items.count()},
        {'num': 3, 'title': '3. إدارة تقارير فريق المقيم الخارجي', 'icon': 'fa-user-tie', 'badge': sec3_pending_count, 'total': sec3_items.count()},
        {'num': 4, 'title': '4. إدارة الفحص المكتبي', 'icon': 'fa-magnifying-glass-chart', 'badge': sec4_pending_count, 'total': sec4_items.count()},
        {'num': 5, 'title': '5. التقارير الجاهزة والنهائية', 'icon': 'fa-folder-check', 'badge': 0, 'total': sec5_count},
        {'num': 6, 'title': '6. طلبات التظلم', 'icon': 'fa-scale-balanced', 'badge': sec6_pending_count, 'total': sec6_grievances.count()},
        {'num': 7, 'title': '7. لوائح وترشيحات وسياسات الإدارات العليا', 'icon': 'fa-landmark-flag', 'badge': 0, 'total': sec7_count},
        {'num': 8, 'title': '8. إدارة التكليفات المالية والإخلاءات', 'icon': 'fa-file-invoice-dollar', 'badge': sec8_pending_count, 'total': sec8_items.count()},
        {'num': 9, 'title': '9. الملفات الجاهزة لأمين عام الأمانة', 'icon': 'fa-paper-plane', 'badge': sec9_pending_count, 'total': sec9_items.count()},
        {'num': 10, 'title': '10. طلبات الافتتاح ودورات التحسين', 'icon': 'fa-door-open', 'badge': sec10_pending_count, 'total': sec10_opening_all.count() + sec10_cycles_all.count()},
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'sec1_items': sec1_items,
        'sec2_items': sec2_items,
        'sec2_clarifications': sec2_clarifications,
        'sec3_items': sec3_items,
        'sec4_items': sec4_items,
        'sec5_items': sec5_items,
        'sec6_incoming_grievances': sec6_incoming_grievances,
        'sec6_final_decisions': sec6_final_decisions,
        'sec7_policies': sec7_policies,
        'sec7_nominations': sec7_nominations,
        'sec8_items': sec8_items,
        'sec8_invoices': sec8_invoices,
        'sec9_items': sec9_items,
        'sec10_opening_action_required': sec10_opening_action_required,
        'sec10_opening_all': sec10_opening_all,
        'sec10_cycles_action_required': sec10_cycles_action_required,
        'sec10_cycles_all': sec10_cycles_all,
        'sec10_licenses_count': sec10_licenses_count,
        'recent_logs': recent_logs,
        'total_pending_all': (
            sec1_pending_count + sec2_pending_count + sec3_pending_count +
            sec4_pending_count + sec6_pending_count + sec8_pending_count +
            sec9_pending_count + sec10_pending_count
        ),
        'higher_authority_targets': [
            (User.Roles.LEGAL_DIRECTOR, 'مدير الشؤون القانونية والطعون (للمراجعة القانونية)'),
            (User.Roles.COUNCIL_SECRETARY_GENERAL, 'أمين عام المجلس'),
            (User.Roles.COUNCIL_CHAIRMAN, 'رئيس مجلس الاعتماد الأكاديمي'),
            (User.Roles.MINISTER, 'معالي وزير التعليم العالي والبحث العلمي'),
            (User.Roles.PRIME_MINISTER, 'دولة رئيس مجلس الوزراء'),
            (User.Roles.BOARD_MEMBER, 'أعضاء مجلس إدارة الاعتماد'),
        ],
    }
    return render(request, 'dashboard/roles/secretariat_hub.html', context)


# ==============================================================================
# SECTION 1 ACTIONS: إدارة طلبات الاعتماد من الجامعات
# ==============================================================================

TERMINAL_APP_STATUSES = {
    ApplicationStatus.FULL_ACCREDITATION,
    ApplicationStatus.CONDITIONAL_ACCREDITATION,
    ApplicationStatus.DENIED,
    ApplicationStatus.REJECTED,
}

ALLOWED_SEC7_TARGETS = {
    User.Roles.LEGAL_DIRECTOR,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.MINISTER,
    User.Roles.PRIME_MINISTER,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_FINANCE_ADMIN,
    User.Roles.DG_QUALITY,
}


@login_required
def sec1_reject_application(request, pk):
    """القسم 1: رفض طلب الاعتماد من سكرتارية الأمانة وإشعار الجامعة بالسبب."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: هذا الإجراء مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'college', 'program__college'), pk=pk)
    if application.status in TERMINAL_APP_STATUSES or application.status == ApplicationStatus.IN_COUNCIL_REVIEW:
        return HttpResponseForbidden("لا يمكن رفض طلب صدر فيه قرار نهائي أو محال لمجلس الإدارة.")
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        reason = request.POST.get('rejection_reason', '').strip()
        if not reason:
            messages.error(request, "يجب كتابة سبب رفض طلب الاعتماد.")
            return _hub_redirect(1)

        with transaction.atomic():
            application.rejection_reason = reason
            application.reviewed_by = request.user
            application.reviewed_at = timezone.now()
            application.save(update_fields=['rejection_reason', 'reviewed_by', 'reviewed_at', 'updated_at'])

            if application.status != ApplicationStatus.REJECTED:
                application.status = ApplicationStatus.REJECTED
                application.save(update_fields=['status'])

            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.REJECTED_BY_SEC
            hub.save(update_fields=['app_intake_status', 'updated_at'])

            _log_sec_action(
                section_number=1,
                action_code='SEC1_REJECT_APP',
                title=f"رفض طلب الاعتماد ({application.application_number}) من سكرتارية الأمانة",
                actor=request.user,
                application=application,
                target_role='UNIVERSITY',
                notes=reason,
            )
            record_audit_log(
                user=request.user,
                action='SEC1_APPLICATION_REJECTED',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"رفض الطلب ({application.application_number}) في القسم 1 للسكرتارية: {reason}",
                request=request,
            )

            for recipient in get_university_decision_trio(application):
                send_notification(
                    user=recipient,
                    title=f"إشعار رفض طلب الاعتماد رقم ({application.application_number})",
                    message=(
                        f"قررت سكرتارية الأمانة العامة عدم استيفاء/رفض طلب الاعتماد رقم ({application.application_number}) "
                        f"لمؤسسة ({application.institution.name}). السبب: {reason}"
                    ),
                    url=f"/accreditation/{application.pk}/report/",
                )

        messages.warning(request, f"تم رفض الطلب ({application.application_number}) وإشعار الجامعة بالسبب.")
    return _hub_redirect(1)


@login_required
def sec1_send_app_to_dg_accreditation(request, pk):
    """القسم 1: إرسال تقرير طلب الاعتماد إلى مدير عام الاعتماد والتراخيص للتوقيع أو الرفض."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال الطلب لمدير عام الاعتماد مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'college', 'program__college'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC
            hub.app_sent_to_dg_acc_at = timezone.now()
            hub.save(update_fields=['app_intake_status', 'app_sent_to_dg_acc_at', 'updated_at'])

            _log_sec_action(
                section_number=1,
                action_code='SEC1_SEND_TO_DG_ACC',
                title=f"إرسال تقرير الطلب ({application.application_number}) إلى مدير عام الاعتماد والتراخيص للتوقيع",
                actor=request.user,
                application=application,
                target_role=User.Roles.DG_ACCREDITATION,
                notes=notes,
            )
            record_audit_log(
                user=request.user,
                action='SEC1_SENT_APP_TO_DG_ACC',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"إرسال الطلب ({application.application_number}) من القسم 1 بالسكرتارية إلى مدير عام الاعتماد والتراخيص للتوقيع.",
                request=request,
            )

            # إشعار حصري لمدير عام الاعتماد والتراخيص فقط
            for dg_acc in get_dg_accreditation_users():
                send_notification(
                    user=dg_acc,
                    title=f"تقرير طلب اعتماد للتوقيع من سكرتارية الأمانة: {application.institution.name}",
                    message=(
                        f"أرسلت سكرتارية الأمانة العامة تقرير طلب الاعتماد رقم ({application.application_number}) "
                        f"الوارد من ({application.institution.name}) للتوقيع والاعتماد أو الرفض. "
                        f"بعد التوقيع يعود الملف تلقائياً للسكرتارية."
                    ),
                    url="/accreditation/dg-accreditation-hub/?section=1",
                )

        messages.success(request, f"تم إرسال تقرير الطلب ({application.application_number}) إلى مدير عام الاعتماد والتراخيص للتوقيع.")
    return _hub_redirect(1)


@login_required
def dg_acc_sign_application_return_to_sec(request, pk):
    """
    إجراء مدير عام الاعتماد والتراخيص فقط (DG_ACCREDITATION):
    التوقيع على تقرير الطلب أو رفض التوقيع -> يرجع تلقائياً إلى سكرتارية الأمانة العامة:
    - عند التوقيع: يُحفظ تلقائياً في القسم الثامن (إدارة التكليفات المالية والإخلاءات) جاهزاً لتحديد التكلفة + إشعار حصري للسكرتارية.
    - عند الرفض: يرجع للقسم الأول بالسكرتارية بحالة مرفوض + إشعار حصري للسكرتارية.
    """
    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: التوقيع على طلب الاعتماد أو رفضه مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'college', 'program__college'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        decision = request.POST.get('sign_decision', 'SIGN').strip().upper()
        notes = request.POST.get('notes', '').strip()

        with transaction.atomic():
            hub.dg_acc_app_signed_by = request.user
            hub.dg_acc_app_signed_at = timezone.now()
            hub.dg_acc_app_notes = notes

            if decision == 'SIGN':
                application.dg_verified_signatures = True
                application.reviewed_by = request.user
                application.reviewed_at = timezone.now()
                application.save(update_fields=['dg_verified_signatures', 'reviewed_by', 'reviewed_at', 'updated_at'])

                hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
                # الحفظ التلقائي في القسم الثامن (إدارة التكليفات المالية والإخلاءات) جاهز لتحديد التكلفة
                hub.finance_status = SecretariatHubState.FinanceStatus.READY_FOR_FINANCE
                hub.save(update_fields=[
                    'dg_acc_app_signed_by', 'dg_acc_app_signed_at', 'dg_acc_app_notes',
                    'app_intake_status', 'finance_status', 'updated_at',
                ])

                _log_sec_action(
                    section_number=8,
                    action_code='DG_ACC_SIGNED_APP_TO_SEC8',
                    title=f"توقيع مدير عام الاعتماد على الطلب ({application.application_number}) وحفظه تلقائياً بقسم التكليفات المالية",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=notes,
                )
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"تم توقيع مدير عام الاعتماد للطلب ({application.application_number}) — جاهز للتكلفة المالية",
                        message=(
                            f"وقّع مدير عام الاعتماد والتراخيص على تقرير طلب الاعتماد رقم ({application.application_number}) "
                            f"لمؤسسة ({application.institution.name}). "
                            f"تم حفظ الملف تلقائياً في القسم الثامن (إدارة التكليفات المالية والإخلاءات) لإرساله للمدير المالي."
                        ),
                        url="/accreditation/secretariat-hub/?section=8",
                    )
                messages.success(request, "تم توقيع الطلب وإعادته تلقائياً إلى سكرتارية الأمانة العامة (القسم الثامن: إدارة التكليفات المالية والإخلاءات).")
            else:
                if not notes:
                    messages.error(request, "يجب كتابة سبب رفض التوقيع على طلب الاعتماد.")
                    if request.POST.get('from_hub'):
                        return redirect('/accreditation/dg-accreditation-hub/?section=1')
                    return redirect('accreditation:application_report', pk=pk)

                application.rejection_reason = notes
                application.reviewed_by = request.user
                application.reviewed_at = timezone.now()
                application.save(update_fields=['rejection_reason', 'reviewed_by', 'reviewed_at', 'updated_at'])

                hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_REJECTED
                hub.save(update_fields=[
                    'dg_acc_app_signed_by', 'dg_acc_app_signed_at', 'dg_acc_app_notes',
                    'app_intake_status', 'updated_at',
                ])

                _log_sec_action(
                    section_number=1,
                    action_code='DG_ACC_REJECTED_APP_RETURN_SEC1',
                    title=f"رفض توقيع مدير عام الاعتماد للطلب ({application.application_number}) وعودته تلقائياً للسكرتارية",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=notes,
                )
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"رفض توقيع مدير عام الاعتماد للطلب ({application.application_number})",
                        message=(
                            f"رفض مدير عام الاعتماد والتراخيص التوقيع على طلب ({application.institution.name}) "
                            f"رقم ({application.application_number}). السبب: {notes}"
                        ),
                        url="/accreditation/secretariat-hub/?section=1",
                    )
                messages.warning(request, "تم رفض التوقيع وإعادة الطلب تلقائياً إلى سكرتارية الأمانة العامة مع إشعار بالسبب.")

    if request.POST.get('from_hub'):
        return redirect('/accreditation/dg-accreditation-hub/?section=1')
    return redirect('accreditation:application_report', pk=pk)


@login_required
def sec1_forward_dg_rejection_to_uni(request, pk):
    """القسم 1: إرسال تقرير رفض مدير عام الاعتماد إلى الجامعة رسمياً."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: هذا الإجراء مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        with transaction.atomic():
            application.status = ApplicationStatus.REJECTED
            application.save(update_fields=['status'])
            hub.app_intake_status = SecretariatHubState.AppIntakeStatus.REJECTION_SENT_TO_UNI
            hub.save(update_fields=['app_intake_status', 'updated_at'])

            _log_sec_action(
                section_number=1,
                action_code='SEC1_SEND_DG_REJECTION_UNI',
                title=f"إرسال تقرير رفض مدير عام الاعتماد للطلب ({application.application_number}) للجامعة",
                actor=request.user,
                application=application,
                target_role='UNIVERSITY',
                notes=hub.dg_acc_app_notes or application.rejection_reason,
            )
            for recipient in get_university_decision_trio(application):
                send_notification(
                    user=recipient,
                    title=f"تقرير رفض طلب الاعتماد رقم ({application.application_number})",
                    message=(
                        f"تُشعركم سكرتارية الأمانة العامة برفض طلب الاعتماد رقم ({application.application_number}). "
                        f"السبب: {hub.dg_acc_app_notes or application.rejection_reason}"
                    ),
                    url=f"/accreditation/{application.pk}/report/",
                )
        messages.info(request, f"تم إبلاغ الجامعة رسمياً برفض الطلب ({application.application_number}).")
    return _hub_redirect(1)


# ==============================================================================
# SECTION 8 ACTIONS: إدارة التكليفات المالية والإخلاءات
# ==============================================================================

@login_required
def sec8_send_to_dg_finance(request, pk):
    """القسم 8: إرسال الطلب الموقع من مدير عام الاعتماد إلى مدير عام الشؤون المالية لتحديد التكلفة."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: الإحالة للشؤون المالية مخصصة حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    if application.status in TERMINAL_APP_STATUSES or application.status == ApplicationStatus.IN_COUNCIL_REVIEW:
        return HttpResponseForbidden("الطلب في مرحلة نهائية أو محال للمجلس ولا يمكن إعادته لتحديد التكلفة.")
    hub = SecretariatHubState.for_app(application)
    if hub.finance_status == SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED:
        return HttpResponseForbidden("تم تسديد الرسوم واعتماد الإخلاء المالي لهذا الطلب مسبقاً.")

    if hub.app_intake_status != SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED:
        messages.error(request, "لا يمكن إرسال الطلب للشؤون المالية قبل توقيع مدير عام الاعتماد والتراخيص.")
        return _hub_redirect(8)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            application.referred_to_finance_by = request.user
            application.referred_to_finance_at = timezone.now()
            application.dg_finance_referral_notes = notes
            application.status = ApplicationStatus.PENDING_FINANCE_ESTIMATION
            application.save(update_fields=[
                'referred_to_finance_by', 'referred_to_finance_at',
                'dg_finance_referral_notes', 'status', 'updated_at',
            ])

            hub.finance_status = SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE
            hub.sent_to_finance_at = timezone.now()
            hub.save(update_fields=['finance_status', 'sent_to_finance_at', 'updated_at'])

            _log_sec_action(
                section_number=8,
                action_code='SEC8_SEND_TO_DG_FINANCE',
                title=f"إرسال الطلب الموقع ({application.application_number}) لمدير عام الشؤون المالية لتحديد التكلفة",
                actor=request.user,
                application=application,
                target_role=User.Roles.DG_FINANCE_ADMIN,
                notes=notes,
            )
            for dg_fin in get_dg_finance_users():
                send_notification(
                    user=dg_fin,
                    title=f"طلب تحديد تكلفة اعتماد من سكرتارية الأمانة: {application.institution.name}",
                    message=(
                        f"أحالت سكرتارية الأمانة العامة (قسم التكليفات المالية والإخلاءات) ملف الطلب الموقع "
                        f"رقم ({application.application_number}) لمؤسسة ({application.institution.name}) "
                        f"لتحديد التكلفة المالية وإصدار الفاتورة ثم إعادته للسكرتارية."
                    ),
                    url="/accreditation/dg-finance-hub/?section=1",
                )
        messages.success(request, f"تم إرسال الطلب ({application.application_number}) إلى مدير عام الشؤون المالية والإدارية لتحديد التكلفة.")
    return _hub_redirect(8)


@login_required
def sec8_send_cost_to_institution(request, pk):
    """القسم 8: بعد تحديد المدير المالي للتكلفة، تقوم السكرتارية بإرسال التكلفة والموافقة للمؤسسة للتسديد."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال التكلفة للمؤسسة مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    if application.status in TERMINAL_APP_STATUSES or application.status == ApplicationStatus.IN_COUNCIL_REVIEW:
        return HttpResponseForbidden("الطلب في مرحلة نهائية أو محال للمجلس ولا يمكن إعادته لإرسال التكلفة.")
    hub = SecretariatHubState.for_app(application)
    if hub.finance_status == SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED:
        return HttpResponseForbidden("تم تسديد الرسوم واعتماد الإخلاء المالي لهذا الطلب مسبقاً.")

    if not application.finance_cost_determined:
        messages.error(request, "لم يتم تحديد التكلفة من مدير عام الشؤون المالية والإدارية بعد.")
        return _hub_redirect(8)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            application.council_approval_notes = notes or application.council_approval_notes
            application.status = ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION
            application.save(update_fields=['council_approval_notes', 'status', 'updated_at'])

            hub.finance_status = SecretariatHubState.FinanceStatus.SENT_COST_TO_UNI
            hub.cost_sent_to_uni_at = timezone.now()
            hub.save(update_fields=['finance_status', 'cost_sent_to_uni_at', 'updated_at'])

            _log_sec_action(
                section_number=8,
                action_code='SEC8_SEND_COST_TO_UNI',
                title=f"إرسال التكلفة ({application.cost_amount} {application.cost_currency}) والموافقة لمؤسسة ({application.institution.name})",
                actor=request.user,
                application=application,
                target_role='UNIVERSITY',
                notes=notes,
            )
            inv = application.invoices.order_by('-issued_at').first()
            pay_url = f"/operations/invoices/{inv.pk}/" if inv else f"/accreditation/{application.pk}/report/"
            for recipient in get_university_decision_trio(application):
                send_notification(
                    user=recipient,
                    title=f"إشعار قبول الطلب وتكلفة الاعتماد ({application.application_number})",
                    message=(
                        f"أرسلت سكرتارية الأمانة العامة قرار القبول المبدئي وتكلفة الاعتماد المعتمدة "
                        f"({application.cost_amount} {application.cost_currency}) للطلب ({application.application_number}). "
                        f"يرجى من رئيس الجامعة تسديد الرسوم ثم البدء في إعداد التقييم الذاتي والشواهد."
                    ),
                    url=pay_url if recipient.role == User.Roles.UNIVERSITY_PRESIDENT else f"/accreditation/{application.pk}/report/",
                )
        messages.success(request, f"تم إرسال التكلفة وإشعار القبول إلى مؤسسة ({application.institution.name}) بنجاح.")
    return _hub_redirect(8)


@login_required
def dg_finance_confirm_clearance(request, pk):
    """مدير عام الشؤون المالية والإدارية فقط: اعتماد الإخلاء المالي ليظهر في القسم 8 (تم التسديد واعتماده)."""
    if not is_authorized_dg_finance(request.user):
        return HttpResponseForbidden("غير مصرح لك: اعتماد الإخلاء المالي مخصص حصراً لمدير عام الشؤون المالية والإدارية.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        with transaction.atomic():
            inv = application.invoices.order_by('-issued_at').first()
            if inv and inv.status != 'PAID':
                inv.status = 'PAID'
                inv.paid_at = inv.paid_at or timezone.now()
                inv.save(update_fields=['status', 'paid_at'])

            hub.finance_status = SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED
            hub.clearance_confirmed_at = timezone.now()
            hub.clearance_confirmed_by = request.user
            hub.save(update_fields=['finance_status', 'clearance_confirmed_at', 'clearance_confirmed_by', 'updated_at'])

            _log_sec_action(
                section_number=8,
                action_code='DG_FINANCE_CLEARANCE_CONFIRMED',
                title=f"اعتماد الإخلاء المالي (تم التسديد واعتماده) للطلب ({application.application_number})",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY,
            )
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"تم التسديد واعتماد الإخلاء المالي للطلب ({application.application_number})",
                    message=(
                        f"أكد مدير عام الشؤون المالية والإدارية استلام الرسوم واعتماد الإخلاء المالي "
                        f"لطلب ({application.institution.name}) رقم ({application.application_number})."
                    ),
                    url="/accreditation/secretariat-hub/?section=8",
                )
        messages.success(request, "تم اعتماد الإخلاء المالي (تم التسديد واعتماده) وإشعار سكرتارية الأمانة العامة.")
    if request.POST.get('from_hub'):
        return redirect('/accreditation/dg-finance-hub/?section=2')
    return redirect('accreditation:application_report', pk=pk)


# ==============================================================================
# SECTION 2 ACTIONS: إدارة تقارير الجامعات (إحالة للفحص المكتبي -> القسم 4)
# ==============================================================================

@login_required
def sec2_refer_ssr_to_desk_review(request, pk):
    """القسم 2: إحالة تقرير التقييم الذاتي والشواهد من الجامعة إلى القسم الرابع (إدارة الفحص المكتبي)."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: الإحالة للفحص المكتبي مخصصة حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            hub.uni_report_status = SecretariatHubState.UniReportStatus.REFERRED_TO_DESK_REVIEW
            hub.referred_to_desk_at = timezone.now()
            if hub.desk_status == SecretariatHubState.DeskReviewFlowStatus.NONE:
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.PENDING_DESK_REVIEW
            hub.save(update_fields=['uni_report_status', 'referred_to_desk_at', 'desk_status', 'updated_at'])

            if application.status == ApplicationStatus.SELF_EVALUATION_SUBMITTED:
                application.status = ApplicationStatus.DESK_UNDER_REVIEW
                application.save(update_fields=['status'])

            _log_sec_action(
                section_number=2,
                action_code='SEC2_REFER_TO_DESK',
                title=f"إحالة التقييم الذاتي والشواهد للطلب ({application.application_number}) إلى القسم الرابع (إدارة الفحص المكتبي)",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=notes,
            )
        messages.success(request, f"تمت إحالة التقييم الذاتي والشواهد للطلب ({application.application_number}) وحفظه في القسم الرابع (إدارة الفحص المكتبي).")
    return _hub_redirect(4)


# ==============================================================================
# SECTION 4 ACTIONS: إدارة الفحص المكتبي والتنسيق مع مدير الاعتماد ومدير التقييم والفريق
# ==============================================================================

@login_required
def sec4_send_ssr_to_dg_accreditation(request, pk):
    """القسم 4: بعد إجراء الفحص المكتبي، إرسال التقييم الذاتي والفحص المكتبي إلى مدير عام الاعتماد للتوقيع."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: هذا الإجراء مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_ACC_FOR_SIGN
            hub.save(update_fields=['desk_status', 'updated_at'])

            _log_sec_action(
                section_number=4,
                action_code='SEC4_SEND_SSR_TO_DG_ACC',
                title=f"إرسال تقرير الفحص المكتبي والتقييم الذاتي ({application.application_number}) إلى مدير عام الاعتماد للتوقيع",
                actor=request.user,
                application=application,
                target_role=User.Roles.DG_ACCREDITATION,
                notes=notes,
            )
            for dg_acc in get_dg_accreditation_users():
                send_notification(
                    user=dg_acc,
                    title=f"فحص مكتبي وتقييم ذاتي للتوقيع من سكرتارية الأمانة: {application.institution.name}",
                    message=(
                        f"أنجزت سكرتارية الأمانة العامة الفحص المكتبي لملف ({application.institution.name}) "
                        f"رقم ({application.application_number}) وأرسلته إليكم للتوقيع أو الرفض. "
                        f"بعد التوقيع يعود الملف تلقائياً للسكرتارية."
                    ),
                    url="/accreditation/dg-accreditation-hub/?section=2",
                )
        messages.success(request, f"تم إرسال التقييم الذاتي ونتيجة الفحص المكتبي للطلب ({application.application_number}) إلى مدير عام الاعتماد للتوقيع.")
    return _hub_redirect(4)


@login_required
def dg_acc_sign_ssr_return_to_sec(request, pk):
    """
    مدير عام الاعتماد والتراخيص فقط (DG_ACCREDITATION):
    التوقيع على التقييم الذاتي والفحص المكتبي أو رفض التوقيع -> يعود تلقائياً للقسم الرابع بالسكرتارية.
    """
    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden("غير مصرح لك: التوقيع على التقييم الذاتي والفحص المكتبي مخصص حصراً لمدير عام الاعتماد والتراخيص.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        decision = request.POST.get('sign_decision', 'SIGN').strip().upper()
        notes = request.POST.get('notes', '').strip()

        with transaction.atomic():
            hub.dg_acc_ssr_signed_by = request.user
            hub.dg_acc_ssr_signed_at = timezone.now()
            hub.dg_acc_ssr_notes = notes

            if decision == 'SIGN':
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR
                hub.save(update_fields=[
                    'dg_acc_ssr_signed_by', 'dg_acc_ssr_signed_at', 'dg_acc_ssr_notes',
                    'desk_status', 'updated_at',
                ])
                _log_sec_action(
                    section_number=4,
                    action_code='DG_ACC_SIGNED_SSR_RETURN_SEC4',
                    title=f"توقيع مدير عام الاعتماد على التقييم الذاتي والفحص المكتبي ({application.application_number}) وعودته تلقائياً للسكرتارية",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=notes,
                )
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"تم توقيع مدير عام الاعتماد للتقييم الذاتي والفحص المكتبي ({application.application_number})",
                        message=(
                            f"وقّع مدير عام الاعتماد والتراخيص على الفحص المكتبي والتقييم الذاتي لمؤسسة ({application.institution.name}) "
                            f"وعاد الملف تلقائياً للقسم الرابع بالسكرتارية؛ يمكنك الآن إرساله إلى مدير عام التقييم والمراجعة الخارجية."
                        ),
                        url="/accreditation/secretariat-hub/?section=4",
                    )
                messages.success(request, "تم توقيع التقييم الذاتي والفحص المكتبي وإعادته تلقائياً إلى سكرتارية الأمانة العامة.")
            else:
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.DG_ACC_REJECTED_SSR
                hub.save(update_fields=[
                    'dg_acc_ssr_signed_by', 'dg_acc_ssr_signed_at', 'dg_acc_ssr_notes',
                    'desk_status', 'updated_at',
                ])
                _log_sec_action(
                    section_number=4,
                    action_code='DG_ACC_REJECTED_SSR_RETURN_SEC4',
                    title=f"رفض توقيع مدير عام الاعتماد على التقييم الذاتي ({application.application_number}) وعودته للسكرتارية",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=notes,
                )
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"رفض توقيع مدير عام الاعتماد للتقييم الذاتي ({application.application_number})",
                        message=f"رفض مدير عام الاعتماد التوقيع على ملف ({application.institution.name}). السبب: {notes}",
                        url="/accreditation/secretariat-hub/?section=4",
                    )
                messages.warning(request, "تم رفض التوقيع وإعادة الملف تلقائياً إلى سكرتارية الأمانة العامة.")

    if request.POST.get('from_hub'):
        return redirect('/accreditation/dg-accreditation-hub/?section=2')
    return redirect('accreditation:self_study_report_view', pk=pk)


@login_required
def sec4_send_signed_ssr_to_dg_eval(request, pk):
    """القسم 4: بعد عودة الملف موقعاً من مدير عام الاعتماد، ترسله السكرتارية إلى مدير عام التقييم والمراجعة الخارجية."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: هذا الإجراء مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if hub.desk_status != SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR:
        messages.error(request, "لا يمكن الإرسال لمدير عام التقييم قبل توقيع مدير عام الاعتماد وعودة الملف للسكرتارية.")
        return _hub_redirect(4)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            application.referred_to_evaluation_by = request.user
            application.referred_to_evaluation_at = timezone.now()
            application.dg_evaluation_referral_notes = notes
            application.status = ApplicationStatus.REFERRED_TO_EVALUATION
            application.save(update_fields=[
                'referred_to_evaluation_by', 'referred_to_evaluation_at',
                'dg_evaluation_referral_notes', 'status', 'updated_at',
            ])

            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
            hub.sent_to_dg_eval_at = timezone.now()
            hub.save(update_fields=['desk_status', 'sent_to_dg_eval_at', 'updated_at'])

            _log_sec_action(
                section_number=4,
                action_code='SEC4_SEND_TO_DG_EVAL',
                title=f"إرسال ملف التقييم الذاتي والطلب الموقع ({application.application_number}) لمدير عام التقييم والمراجعة الخارجية",
                actor=request.user,
                application=application,
                target_role=User.Roles.DG_EVALUATION,
                notes=notes,
            )
            for dg_eval in get_dg_evaluation_users():
                send_notification(
                    user=dg_eval,
                    title=f"ملف اعتماد موقع من السكرتارية لتشكيل فريق التقييم الخارجي: {application.institution.name}",
                    message=(
                        f"أرسلت سكرتارية الأمانة العامة ملف التقييم الذاتي والشواهد وتقرير الطلب الموقع "
                        f"لمؤسسة ({application.institution.name}) رقم ({application.application_number}). "
                        f"يرجى تحديد وتكليف رئيس وأعضاء فريق التقييم الخارجي؛ وسيعود التكليف للسكرتارية لإرساله إليهم."
                    ),
                    url="/accreditation/dg-evaluation-hub/?section=1",
                )
        messages.success(request, f"تم إرسال الملف الموقع للطلب ({application.application_number}) إلى مدير عام التقييم والمراجعة الخارجية.")
    return _hub_redirect(4)


@login_required
def sec4_dispatch_team_assignment(request, pk):
    """القسم 4: بعد ورود تقرير أسماء وبيانات الفريق المعين من مدير عام التقييم، السكرتارية ترسل التكليف والتوجيه للفريق."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال التكليف والتوجيه لفريق التقييم مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college', 'review_team__chairperson'),
        pk=pk,
    )
    hub = SecretariatHubState.for_app(application)
    team = getattr(application, 'review_team', None)
    if not team:
        messages.error(request, "لم يتم تعيين فريق تقييم خارجي لهذا الطلب بعد.")
        return _hub_redirect(4)

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        eff_college = application.effective_college
        college_part = f" - {eff_college.name}" if eff_college else ""
        members = list(team.members.select_related('user').all())
        roster_str = "، ".join([
            f"{m.user.get_full_name() or m.user.username} ({m.get_role_in_team_display()}{f' - {m.user.specialization}' if m.user.specialization else ''})"
            for m in members
        ]) or "لا يوجد أعضاء إضافيون"

        with transaction.atomic():
            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI
            hub.team_dispatched_at = timezone.now()
            hub.save(update_fields=['desk_status', 'team_dispatched_at', 'updated_at'])

            _log_sec_action(
                section_number=4,
                action_code='SEC4_DISPATCH_TEAM_COI',
                title=f"إرسال التكليف والتوجيه الرسمي لفريق التقييم الخارجي ({application.application_number})",
                actor=request.user,
                application=application,
                target_role=User.Roles.EXTERNAL_REVIEWER,
                notes=notes,
            )

            # إشعار رئيس الفريق بقائمة الفريق الكاملة
            send_notification(
                user=team.chairperson,
                title=f"تكليف وتوجيه رسمي من سكرتارية الأمانة كرئيس فريق التقييم: {application.institution.name}",
                message=(
                    f"تُبلغكم سكرتارية الأمانة العامة بقرار تكليفكم رئيساً لفريق التقييم الخارجي لـ ({application.institution.name}){college_part} "
                    f"(الطلب {application.application_number}). أعضاء فريقك المكلفون: [{roster_str}]. "
                    f"يرجى فتح التكليف والموافقة وتوقيع إقرار النزاهة وعدم تضارب المصالح (COI)."
                ),
                url=f"/accreditation/{application.pk}/coi/",
            )
            # إشعار كل عضو بالفريق
            for m in members:
                if m.user_id != team.chairperson_id:
                    send_notification(
                        user=m.user,
                        title=f"تكليف وتوجيه رسمي من سكرتارية الأمانة كعضو فريق تقييم: {application.institution.name}",
                        message=(
                            f"تُبلغكم سكرتارية الأمانة العامة بتكليفكم عضواً في فريق التقييم الخارجي لـ ({application.institution.name}){college_part} "
                            f"برئاسة ({team.chairperson.get_full_name() or team.chairperson.username}). "
                            f"يرجى الموافقة أو الرفض وتوقيع إقرار النزاهة (COI)."
                        ),
                        url=f"/accreditation/{application.pk}/coi/",
                    )

        messages.success(request, f"تم إرسال التكليف والتوجيه الرسمي إلى رئيس وأعضاء فريق التقييم للطلب ({application.application_number}).")
    return _hub_redirect(4)


@login_required
def sec4_dispatch_ssr_to_team(request, pk):
    """القسم 4: بعد ورود إشعار قبول الفريق وإقرار النزاهة (COI)، السكرتارية ترسل التقييم الذاتي والشواهد الجامعية للفريق."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال التقييم الذاتي والشواهد للفريق مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'review_team__chairperson'), pk=pk)
    if application.status in TERMINAL_APP_STATUSES:
        return HttpResponseForbidden("صدر قرار نهائي في هذا الطلب ولا يمكن إرسال ملفات التقييم الذاتي مجدداً.")

    hub = SecretariatHubState.for_app(application)
    team = getattr(application, 'review_team', None)
    if not team:
        messages.error(request, "لا يوجد فريق تقييم معين لهذا الطلب.")
        return _hub_redirect(4)

    # GS-2: Strict COI Gate — at least one panel member (chair/member) MUST have signed a CLEAN COI before dispatching SSR
    clean_reviewers = get_clean_team_users(application)
    if not clean_reviewers:
        return HttpResponseForbidden(
            "لا يمكن إرسال التقييم الذاتي والشواهد الجامعية قبل قبول التكليف وتوقيع إقرار النزاهة وخلو المصلحة (COI) من فريق التقييم."
        )

    if request.method == 'POST':
        with transaction.atomic():
            team.dossier_dispatched_to_team = True
            team.dossier_dispatched_at = timezone.now()
            team.dossier_dispatched_by = request.user
            team.save(update_fields=['dossier_dispatched_to_team', 'dossier_dispatched_at', 'dossier_dispatched_by'])

            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
            hub.ssr_sent_to_team_at = timezone.now()
            hub.save(update_fields=['desk_status', 'ssr_sent_to_team_at', 'updated_at'])

            _log_sec_action(
                section_number=4,
                action_code='SEC4_SEND_SSR_TO_TEAM',
                title=f"إرسال التقييم الذاتي والشواهد الجامعية لفريق التقييم الخارجي ({application.application_number})",
                actor=request.user,
                application=application,
                target_role=User.Roles.EXTERNAL_REVIEWER,
            )

            for reviewer in clean_reviewers:
                send_notification(
                    user=reviewer,
                    title=f"وصول التقييم الذاتي والشواهد الجامعية من سكرتارية الأمانة ({application.application_number})",
                    message=(
                        f"أرسلت سكرتارية الأمانة العامة ملف التقييم الذاتي والأدلة والشواهد لمؤسسة ({application.institution.name}) "
                        f"بعد قبولكم وإقرار النزاهة. يمكنك الآن فتح التقييم الذاتي والشواهد وبدء التقييم."
                    ),
                    url=f"/accreditation/{application.pk}/self-study/report/",
                )

        messages.success(request, f"تم إرسال التقييم الذاتي والشواهد الجامعية إلى فريق التقييم للطلب ({application.application_number}).")
    return _hub_redirect(4)


@login_required
def sec_send_visit_plan_to_chair(request, pk):
    """القسم 4 و3: بعد ورود خطة الزيارة من مدير عام التقييم، السكرتارية ترسلها إلى رئيس فريق التقييم الخارجي المكلف."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال خطة الزيارة لرئيس الفريق مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'review_team__chairperson'), pk=pk)
    hub = SecretariatHubState.for_app(application)
    team = getattr(application, 'review_team', None)
    if not team:
        messages.error(request, "لا يوجد رئيس فريق مكلف لهذا الطلب.")
        return _hub_redirect(4)

    next_sec = int(request.POST.get('next_section', 4))
    if request.method == 'POST':
        with transaction.atomic():
            team.dossier_dispatched_to_team = True
            team.dossier_dispatched_at = team.dossier_dispatched_at or timezone.now()
            team.dossier_dispatched_by = team.dossier_dispatched_by or request.user
            team.save(update_fields=['dossier_dispatched_to_team', 'dossier_dispatched_at', 'dossier_dispatched_by'])

            hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
            hub.visit_plan_sent_to_chair_at = timezone.now()
            hub.save(update_fields=['desk_status', 'visit_plan_sent_to_chair_at', 'updated_at'])

            if application.status == ApplicationStatus.PANEL_ASSIGNED:
                application.status = ApplicationStatus.SITE_VISIT_SCHEDULED
                application.save(update_fields=['status'])

            _log_sec_action(
                section_number=next_sec,
                action_code='SEC_SEND_VISIT_PLAN_TO_CHAIR',
                title=f"إرسال تقرير خطة الزيارة الميدانية لرئيس فريق التقييم المكلف ({application.application_number})",
                actor=request.user,
                application=application,
                target_role=User.Roles.EXTERNAL_REVIEWER,
            )

            # إشعار رئيس الفريق المكلف وأعضاء الفريق
            send_notification(
                user=team.chairperson,
                title=f"تقرير خطة الزيارة الميدانية من سكرتارية الأمانة ({application.application_number})",
                message=(
                    f"أرسلت سكرتارية الأمانة العامة تقرير خطة الزيارة الميدانية المعتمدة من مدير عام التقييم والمراجعة الخارجية "
                    f"لمؤسسة ({application.institution.name}) رقم ({application.application_number})."
                ),
                url=f"/site-visits/app/{application.pk}/",
            )
            for member in get_clean_team_users(application):
                if member.pk != team.chairperson_id:
                    send_notification(
                        user=member,
                        title=f"خطة الزيارة الميدانية ({application.application_number})",
                        message=f"تم تعميم خطة الزيارة الميدانية المعتمدة لـ ({application.institution.name}) عبر سكرتارية الأمانة.",
                        url=f"/site-visits/app/{application.pk}/",
                    )

        messages.success(request, f"تم إرسال تقرير خطة الزيارة الميدانية إلى رئيس فريق التقييم المكلف للطلب ({application.application_number}).")
    return _hub_redirect(next_sec)


# ==============================================================================
# SECTION 3 ACTIONS: إدارة تقارير فريق المقيم الخارجي (حفظ / إرسال لمدير عام التقييم)
# ==============================================================================

@login_required
def sec3_handle_external_report(request, pk):
    """
    القسم 3: إدارة تقارير فريق المقيم الخارجي (التقييم الأولي، شواهد الزيارة الميدانية، التقييم النهائي):
    إجراءان حصريان للسكرتارية:
      1. حفظ وتوثيق التقرير في القسم الخامس (التقارير الجاهزة والنهائية)
      2. إرسال إلى مدير عام التقييم والمراجعة الخارجية
    """
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إدارة تقارير فريق المقيم الخارجي مخصصة حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        report_kind = request.POST.get('report_kind', 'final').strip()   # 'prelim' | 'site_visit' | 'final'
        action_mode = request.POST.get('action_mode', 'archive').strip() # 'archive' | 'send_dg_eval'
        notes = request.POST.get('notes', '').strip()

        kind_labels = {
            'prelim': ('prelim_report_status', 'تقرير التقييم الأولي المقارن', f"/accreditation/{application.pk}/preliminary-comparison/"),
            'site_visit': ('site_visit_evidence_status', 'شواهد ومحاضر الزيارة الميدانية (المرحلة 4)', f"/accreditation/{application.pk}/visit-minutes/"),
            'final': ('final_report_status', 'تقرير التقييم الخارجي النهائي', f"/accreditation/{application.pk}/final-report/"),
        }
        field_name, kind_label, target_url = kind_labels.get(report_kind, kind_labels['final'])

        with transaction.atomic():
            if action_mode == 'archive':
                setattr(hub, field_name, SecretariatHubState.ExternalReportBrokerStatus.ARCHIVED_BY_SEC)
                hub.archived_in_ready_reports = True
                hub.archived_at = timezone.now()
                if report_kind == 'final':
                    hub.ready_for_secgen = True
                hub.save()
                _log_sec_action(
                    section_number=3,
                    action_code=f'SEC3_ARCHIVE_{report_kind.upper()}',
                    title=f"حفظ وتوثيق {kind_label} ({application.application_number}) في قسم التقارير الجاهزة",
                    actor=request.user,
                    application=application,
                    notes=notes,
                )
                messages.success(request, f"تم حفظ {kind_label} للطلب ({application.application_number}) وتوثيقه في القسم الخامس (التقارير الجاهزة والنهائية).")
            else:
                setattr(hub, field_name, SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL)
                hub.archived_in_ready_reports = True
                hub.archived_at = hub.archived_at or timezone.now()
                if report_kind == 'final':
                    hub.ready_for_secgen = True
                hub.save()
                _log_sec_action(
                    section_number=3,
                    action_code=f'SEC3_SEND_DG_EVAL_{report_kind.upper()}',
                    title=f"إرسال {kind_label} ({application.application_number}) إلى مدير عام التقييم والمراجعة الخارجية",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.DG_EVALUATION,
                    notes=notes,
                )
                for dg_eval in get_dg_evaluation_users():
                    send_notification(
                        user=dg_eval,
                        title=f"وصول {kind_label} من سكرتارية الأمانة: {application.institution.name}",
                        message=(
                            f"أرسلت سكرتارية الأمانة العامة {kind_label} الوارد من رئيس فريق التقييم الخارجي "
                            f"لمؤسسة ({application.institution.name}) رقم ({application.application_number})."
                        ),
                        url="/accreditation/dg-evaluation-hub/?section=3",
                    )
                messages.success(request, f"تم إرسال {kind_label} للطلب ({application.application_number}) إلى مدير عام التقييم والمراجعة الخارجية.")

    return _hub_redirect(3)


# ==============================================================================
# SECTION 5 & SECTION 9 ACTIONS: التقارير الجاهزة -> الرفع الرسمي لأمين عام الأمانة
# ==============================================================================

@login_required
def sec5_promote_to_secgen_queue(request, pk):
    """القسم 5: ترحيل الملف المكتمل إلى القسم التاسع (الملفات الجاهزة لإرسالها إلى أمين عام الأمانة)."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: هذا الإجراء مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication, pk=pk)
    hub = SecretariatHubState.for_app(application)

    if request.method == 'POST':
        with transaction.atomic():
            hub.archived_in_ready_reports = True
            hub.archived_at = hub.archived_at or timezone.now()
            hub.ready_for_secgen = True
            hub.save(update_fields=['archived_in_ready_reports', 'archived_at', 'ready_for_secgen', 'updated_at'])
            _log_sec_action(
                section_number=5,
                action_code='SEC5_PROMOTE_TO_SEC9',
                title=f"اعتماد جاهزية ملف ({application.application_number}) وترحيله إلى القسم التاسع (جاهز للأمين العام)",
                actor=request.user,
                application=application,
            )
        messages.success(request, f"تم ترحيل ملف ({application.application_number}) إلى القسم التاسع (الملفات الجاهزة لإرسالها إلى أمين عام الأمانة).")
    return _hub_redirect(9)


@login_required
def sec9_dispatch_to_secgen(request, pk):
    """
    القسم 9: إرسال كافة الملفات والتقارير المنجزة والموقعة من سكرتارية الأمانة العامة
    إلى أمين عام الأمانة العامة (COUNCIL_SECRETARY_GENERAL) لإعداد ملف التقييم الجامع.
    """
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع الملفات الجاهزة لأمين عام المجلس مخصص حصراً لسكرتارية الأمانة العامة.")

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution', 'program'), pk=pk)
    if application.status in TERMINAL_APP_STATUSES:
        return HttpResponseForbidden("صدر قرار نهائي في هذا الطلب ولا يمكن إعادة رفعه إلى أمين عام المجلس.")

    hub = SecretariatHubState.for_app(application)
    if hub.sent_to_secgen:
        messages.info(request, f"تم رفع ملف ({application.application_number}) إلى أمين عام المجلس مسبقاً.")
        return _hub_redirect(9)
    if hub.finance_status not in [
        SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED,
        SecretariatHubState.FinanceStatus.NONE,
    ]:
        return HttpResponseForbidden("لا يمكن رفع الملف إلى أمين عام المجلس قبل اعتماد الإخلاء المالي من مدير عام الشؤون المالية.")

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            dossier_num = f"DOSSIER-{timezone.now().year}-{application.pk:04d}"
            dossier, _ = CouncilEvaluationDossier.objects.get_or_create(
                application=application,
                defaults={
                    'dossier_number': dossier_num,
                    'title': f"ملف التقييم الجامع — {application.institution.name} ({application.application_number})",
                }
            )
            now = timezone.now()
            dossier.dg_acc_sent = True
            dossier.dg_acc_sent_at = dossier.dg_acc_sent_at or now
            dossier.dg_acc_notes = dossier.dg_acc_notes or notes
            dossier.dg_eval_sent = True
            dossier.dg_eval_sent_at = dossier.dg_eval_sent_at or now
            dossier.dg_eval_notes = dossier.dg_eval_notes or notes
            if dossier.status == CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS:
                dossier.status = CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION
            dossier.save()

            hub.ready_for_secgen = True
            hub.sent_to_secgen = True
            hub.sent_to_secgen_at = now
            hub.sent_to_secgen_by = request.user
            hub.save(update_fields=['ready_for_secgen', 'sent_to_secgen', 'sent_to_secgen_at', 'sent_to_secgen_by', 'updated_at'])

            _log_sec_action(
                section_number=9,
                action_code='SEC9_DISPATCH_TO_SECGEN',
                title=f"إرسال الملف الكامل والتقارير الجاهزة ({application.application_number}) إلى أمين عام المجلس",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY_GENERAL,
                notes=notes,
            )
            record_audit_log(
                user=request.user,
                action='SEC9_SENT_READY_DOSSIER_TO_SECGEN',
                target_model='CouncilEvaluationDossier',
                target_id=dossier.pk,
                details=f"إرسال كافة التقارير والملفات الجاهزة للطلب ({application.application_number}) من سكرتارية الأمانة إلى أمين عام المجلس.",
                request=request,
            )

            for secgen in _get_secgen_users():
                send_notification(
                    user=secgen,
                    title=f"ملف وتقارير تقييم جاهزة من سكرتارية الأمانة العامة: {application.institution.name}",
                    message=(
                        f"أرسلت سكرتارية الأمانة العامة (القسم التاسع) كافة التقارير المنجزة والموقعة "
                        f"(تقرير الطلب + الإخلاء المالي + التقييم الذاتي والشواهد + التقرير الخارجي النهائي) "
                        f"للطلب رقم ({application.application_number}). اضغط لإنشاء ملف التقييم الجامع ورفعه لرئيس المجلس."
                    ),
                    url="/accreditation/secgen-hub/?section=1",
                )

        messages.success(request, f"تم إرسال الملف الكامل والتقارير الجاهزة للطلب ({application.application_number}) إلى أمين عام الأمانة العامة بنجاح.")
    return _hub_redirect(9)


# ==============================================================================
# SECTION 6 ACTIONS: طلبات التظلم (إرسال لرئيس لجنة التظلمات | إرسال القرار للمؤسسة)
# ==============================================================================

@login_required
def sec6_forward_grievance_to_chair(request, grievance_pk):
    """القسم 6: إرسال طلب وتقرير التظلم الوارد من الجامعة إلى مدير عام الشؤون القانونية للفحص والتوقيع."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إحالة التظلمات لمدير عام الشؤون القانونية مخصصة حصراً لسكرتارية الأمانة العامة.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        from apps.grievances.services import secretariat_forward_grievance_to_legal
        try:
            with transaction.atomic():
                if grievance.status == RegistryGrievanceAppeal.AppealStatus.SUBMITTED:
                    secretariat_forward_grievance_to_legal(
                        grievance=grievance,
                        secretariat_user=request.user,
                        notes=notes,
                    )
                SecretariatItemDispatch.objects.create(
                    section_number=6,
                    item_kind=SecretariatItemDispatch.ItemKind.GRIEVANCE_TO_CHAIR,
                    grievance=grievance,
                    target_role=User.Roles.LEGAL_DIRECTOR,
                    target_label='مدير عام الشؤون القانونية والطعون',
                    dispatched_by=request.user,
                    notes=notes,
                )
                _log_sec_action(
                    section_number=6,
                    action_code='SEC6_FORWARD_GRIEVANCE_TO_LEGAL',
                    title=f"إرسال التظلم رقم ({grievance.grievance_number}) إلى مدير عام الشؤون القانونية للفحص والتوقيع",
                    actor=request.user,
                    application=grievance.decision.application if grievance.decision_id else None,
                    target_role=User.Roles.LEGAL_DIRECTOR,
                    notes=notes,
                )
            messages.success(request, f"تم إرسال طلب التظلم ({grievance.grievance_number}) إلى مدير عام الشؤون القانونية للفحص والتوقيع بنجاح.")
        except (PermissionError, ValueError) as exc:
            messages.error(request, str(exc))
    return _hub_redirect(6)


@login_required
def sec6_forward_grievance_to_secgen(request, grievance_pk):
    """القسم 6: ترحيل طلب التظلم الموقّع من الشؤون القانونية إلى أمين عام الأمانة العامة."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: ترحيل التظلمات للأمين العام مخصص حصراً لسكرتارية الأمانة العامة.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        from apps.grievances.services import secretariat_forward_grievance_to_secgen
        try:
            with transaction.atomic():
                secretariat_forward_grievance_to_secgen(
                    grievance=grievance,
                    secretariat_user=request.user,
                    notes=notes,
                )
                _log_sec_action(
                    section_number=6,
                    action_code='SEC6_FORWARD_GRIEVANCE_TO_SECGEN',
                    title=f"ترحيل التظلم الموقّع قانونياً ({grievance.grievance_number}) إلى أمين عام الأمانة العامة",
                    actor=request.user,
                    application=grievance.decision.application if grievance.decision_id else None,
                    target_role=User.Roles.COUNCIL_SECRETARY_GENERAL,
                    notes=notes,
                )
            messages.success(request, f"تم إرسال التظلم الموقّع ({grievance.grievance_number}) إلى أمين عام الأمانة العامة بنجاح.")
        except (PermissionError, ValueError) as exc:
            messages.error(request, str(exc))
    return _hub_redirect(6)


@login_required
def sec6_send_grievance_ruling_to_institution(request, grievance_pk):
    """القسم 6: إرسال قرار المجلس النهائي في التظلم إلى المؤسسة المتظلمة."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إرسال قرارات التظلم للمؤسسات مخصص حصراً لسكرتارية الأمانة العامة.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            SecretariatItemDispatch.objects.create(
                section_number=6,
                item_kind=SecretariatItemDispatch.ItemKind.GRIEVANCE_RULING_TO_UNI,
                grievance=grievance,
                target_role=User.Roles.UNIVERSITY_PRESIDENT,
                target_label=grievance.institution.name,
                dispatched_by=request.user,
                notes=notes,
            )
            _log_sec_action(
                section_number=6,
                action_code='SEC6_SEND_GRIEVANCE_RULING_UNI',
                title=f"إرسال القرار النهائي للتظلم ({grievance.grievance_number}) إلى ({grievance.institution.name})",
                actor=request.user,
                application=grievance.decision.application if grievance.decision_id else None,
                target_role='UNIVERSITY',
                notes=notes,
            )
            uni_users = _dedupe_users(
                User.objects.filter(
                    institution=grievance.institution,
                    role__in=[User.Roles.UNIVERSITY_PRESIDENT, User.Roles.INSTITUTION_OFFICER],
                    is_active=True,
                )
            )
            for u in uni_users:
                send_notification(
                    user=u,
                    title=f"صدور وإبلاغ القرار النهائي في التظلم ({grievance.grievance_number})",
                    message=(
                        f"تُبلغكم سكرتارية الأمانة العامة بالقرار النهائي لمجلس الاعتماد في التظلم رقم ({grievance.grievance_number}): "
                        f"[{grievance.get_status_display()}]. {grievance.final_resolution_notes or notes}"
                    ),
                    url=f"/grievances/{grievance.pk}/",
                )
        messages.success(request, f"تم إرسال قرار التظلم النهائي ({grievance.grievance_number}) إلى مؤسسة ({grievance.institution.name}).")
    return _hub_redirect(6)


# ==============================================================================
# SECTION 7 ACTIONS: لوائح وترشيحات وسياسات الإدارات العليا
# ==============================================================================

@login_required
def sec7_dispatch_policy(request, policy_pk):
    """القسم 7: توجيه وإرسال لائحة أو سياسة إلى الجهة العليا المختصة."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: توجيه اللوائح والسياسات مخصص حصراً لسكرتارية الأمانة العامة.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if request.method == 'POST':
        target_role = request.POST.get('target_role', User.Roles.COUNCIL_CHAIRMAN).strip()
        if target_role not in ALLOWED_SEC7_TARGETS:
            return HttpResponseForbidden("الجهة المستهدفة غير مصرح بها لإحالة اللوائح والسياسات في القسم السابع.")
        notes = request.POST.get('notes', '').strip()
        role_labels = dict(User.Roles.choices)
        target_label = role_labels.get(target_role, target_role)

        with transaction.atomic():
            if target_role == User.Roles.LEGAL_DIRECTOR and policy.status in [
                CouncilPolicy.RatificationStatus.DRAFT,
                CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION,
                CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS,
            ]:
                policy.status = CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW
                policy.save(update_fields=['status', 'updated_at'])

            SecretariatItemDispatch.objects.create(
                section_number=7,
                item_kind=SecretariatItemDispatch.ItemKind.POLICY_DISPATCH,
                policy=policy,
                target_role=target_role,
                target_label=target_label,
                dispatched_by=request.user,
                notes=notes,
            )
            _log_sec_action(
                section_number=7,
                action_code='SEC7_DISPATCH_POLICY',
                title=f"إرسال اللائحة/السياسة ({policy.title}) إلى ({target_label})",
                actor=request.user,
                target_role=target_role,
                notes=notes,
            )
            target_url = (
                "/accreditation/legal-hub/?section=2" if target_role == User.Roles.LEGAL_DIRECTOR
                else "/accreditation/secgen-hub/?section=2" if target_role == User.Roles.COUNCIL_SECRETARY_GENERAL
                else "/decisions/minister/policies/" if target_role == User.Roles.MINISTER
                else "/decisions/chairman-hub/?section=4"
            )
            for u in _get_users_by_role(target_role):
                send_notification(
                    user=u,
                    title=f"لائحة / سياسة محالة من سكرتارية الأمانة العامة: {policy.title}",
                    message=f"أرسلت سكرتارية الأمانة العامة وثيقة ({policy.title} - الإصدار {policy.version_number}) للاطلاع والتوجيه. {notes}",
                    url=target_url,
                )
        messages.success(request, f"تم إرسال اللائحة ({policy.title}) إلى ({target_label}) بنجاح.")
    return _hub_redirect(7)


@login_required
def sec7_dispatch_nomination(request, nomination_pk):
    """القسم 7: توجيه وإرسال ملف ترشيح عضوية مجلس الإدارة إلى الجهة العليا المختصة."""
    if not _is_secretariat_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: توجيه الترشيحات مخصص حصراً لسكرتارية الأمانة العامة.")

    nomination = get_object_or_404(BoardNomination, pk=nomination_pk)
    if request.method == 'POST':
        target_role = request.POST.get('target_role', User.Roles.MINISTER).strip()
        if target_role not in ALLOWED_SEC7_TARGETS:
            return HttpResponseForbidden("الجهة المستهدفة غير مصرح بها لإحالة ملفات الترشيح في القسم السابع.")
        notes = request.POST.get('notes', '').strip()
        role_labels = dict(User.Roles.choices)
        target_label = role_labels.get(target_role, target_role)

        with transaction.atomic():
            SecretariatItemDispatch.objects.create(
                section_number=7,
                item_kind=SecretariatItemDispatch.ItemKind.NOMINATION_DISPATCH,
                nomination=nomination,
                target_role=target_role,
                target_label=target_label,
                dispatched_by=request.user,
                notes=notes,
            )
            _log_sec_action(
                section_number=7,
                action_code='SEC7_DISPATCH_NOMINATION',
                title=f"إرسال ملف ترشيح ({nomination.nominee_name}) إلى ({target_label})",
                actor=request.user,
                target_role=target_role,
                notes=notes,
            )
            target_url = (
                "/accreditation/legal-hub/?section=2" if target_role == User.Roles.LEGAL_DIRECTOR
                else "/accreditation/secgen-hub/?section=2" if target_role == User.Roles.COUNCIL_SECRETARY_GENERAL
                else "/decisions/minister/nominations/" if target_role in [User.Roles.MINISTER, User.Roles.PRIME_MINISTER]
                else "/decisions/workspace/"
            )
            for u in _get_users_by_role(target_role):
                send_notification(
                    user=u,
                    title=f"ملف ترشيح محال من سكرتارية الأمانة العامة: {nomination.nominee_name}",
                    message=f"أرسلت سكرتارية الأمانة العامة ملف ترشيح ({nomination.nominee_name} — {nomination.get_proposed_position_display()}) للاطلاع والتوجيه. {notes}",
                    url=target_url,
                )
        messages.success(request, f"تم إرسال ملف ترشيح ({nomination.nominee_name}) إلى ({target_label}) بنجاح.")
    return _hub_redirect(7)
