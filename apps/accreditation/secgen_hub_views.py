"""
Secretary General Hub Views (بوابة أمين عام الأمانة العامة — 4 أقسام)
========================================================================
متناسقة بالكامل مع القسم التاسع والقسمين 6 و7 في سكرتارية الأمانة العامة وبوابة رئيس مجلس الاعتماد:
  1. القسم الأول: الملفات والتقارير الجاهزة الواردة من السكرتارية (القسم 9) -> إنشاء ملف التقييم الجامع ورفعه حصراً لرئيس المجلس.
  2. القسم الثاني: التظلمات واللوائح والترشيحات المرفوعة للعرض على المجلس -> رفع بمذكرة الأمين العام لرئيس المجلس.
  3. القسم الثالث: لوحة الرقابة التنفيذية الشاملة على إدارات الأمانة والسكرتارية (مؤشرات الأداء والاختناقات).
  4. القسم الرابع: سجل قرارات المجلس الصادرة ومتابعة تنفيذها.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal
from apps.decisions.models import (
    CouncilEvaluationDossier,
    CouncilPolicy,
    BoardNomination,
    AccreditationDecision,
    CouncilResolution,
    CouncilMeeting,
)
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    SecretariatActionLog,
)
from .phase1_views import _dedupe_users
from .secretariat_hub_views import _sync_legacy_applications_into_hub, _log_sec_action


def _is_secgen_operator(user):
    """Strictly ONLY COUNCIL_SECRETARY_GENERAL (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.COUNCIL_SECRETARY_GENERAL or user.is_superuser
        )
    )


def _get_chairman_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


@login_required
def secgen_hub_dashboard(request):
    """
    غرفة العمليات التنفيذية العليا لأمين عام الأمانة العامة للمجلس (4 أقسام).
    محصورة حصراً بدور COUNCIL_SECRETARY_GENERAL (أو مدير النظام).
    """
    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة أمين عام الأمانة العامة (4 أقسام) مخصصة حصراً لأمين عام مجلس الاعتماد."
        )

    _sync_legacy_applications_into_hub()

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # 1. القسم الأول: الملفات والتقارير الجاهزة الواردة من السكرتارية (القسم 9) + ملفات الافتتاح والتحسين
    from apps.institutions.models import OpeningRequest, HigherEducationLicense
    from apps.surveillance.models import ImprovementSurveillanceCycle
    from apps.standards.models import StandardVersion

    sec1_opening_for_secgen = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_5_SECGEN_REVIEW
    ).select_related('institution', 'target_college').order_by('-updated_at')

    sec1_cycles_for_secgen = ImprovementSurveillanceCycle.objects.filter(
        current_stage__in=[
            ImprovementSurveillanceCycle.Stage.STAGE_1_OPENED,
            ImprovementSurveillanceCycle.Stage.STAGE_5_COMPARATIVE_ANALYSIS,
        ]
    ).select_related('decision__application__institution', 'decision__application__program').order_by('-updated_at')

    sec1_ready_dossiers = CouncilEvaluationDossier.objects.filter(
        status__in=[
            CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION,
            CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS,
        ]
    ).select_related(
        'application__institution',
        'application__college',
        'application__program',
        'application__secretariat_hub',
        'application__final_evaluation_report',
    ).prefetch_related('application__invoices', 'application__evidences').order_by('-updated_at')

    sec1_sent_dossiers = CouncilEvaluationDossier.objects.filter(
        status__in=[
            CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN,
            CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            CouncilEvaluationDossier.DossierStatus.DECIDED,
        ]
    ).select_related(
        'application__institution', 'application__program', 'docketed_meeting'
    ).order_by('-sent_to_chairman_at', '-updated_at')[:30]

    # 2. القسم الثاني: التظلمات واللوائح والترشيحات للعرض على المجلس
    sec2_grievances = RegistryGrievanceAppeal.objects.filter(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_SECGEN,
            RegistryGrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
            RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN,
            RegistryGrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL,
        ]
    ).select_related('institution', 'decision__application', 'finance_cleared_by').order_by('-updated_at')[:30]
    sec2_policies = CouncilPolicy.objects.order_by('-updated_at')[:30]
    sec2_nominations = BoardNomination.objects.order_by('-updated_at')[:30]

    # 3. القسم الثالث: لوحة الرقابة التنفيذية الشاملة (قراءة فقط لمؤشرات الأداء عبر جميع الإدارات)
    hub_qs = SecretariatHubState.objects.all()
    oversight_kpis = [
        {
            'label': 'السكرتارية — القسم 1 (طلبات جامعات بانتظار الإجراء)',
            'count': hub_qs.filter(app_intake_status=SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI).count(),
            'color': 'primary',
        },
        {
            'label': 'مدير عام الاعتماد — بانتظار التوقيع (طلبات + فحص مكتبي)',
            'count': (
                hub_qs.filter(app_intake_status=SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC).count()
                + hub_qs.filter(desk_status=SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_ACC_FOR_SIGN).count()
            ),
            'color': 'success',
        },
        {
            'label': 'مدير عام الشؤون المالية — بانتظار التكلفة أو الإخلاء',
            'count': hub_qs.filter(finance_status__in=[
                SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE,
                SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE,
            ]).count(),
            'color': 'warning',
        },
        {
            'label': 'مدير عام التقييم والمراجعة — تشكيل فرق وخطط وتقارير',
            'count': hub_qs.filter(
                Q(desk_status=SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL) |
                Q(final_report_status=SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL, sent_to_secgen=False)
            ).count(),
            'color': 'info',
        },
        {
            'label': 'الشؤون القانونية — تظلمات قيد الفحص الشكلي',
            'count': RegistryGrievanceAppeal.objects.filter(
                status__in=[
                    RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
                    RegistryGrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
                ]
            ).count(),
            'color': 'danger',
        },
        {
            'label': 'إجمالي الطلبات النشطة في النظام',
            'count': AccreditationApplication.objects.exclude(
                status__in=[ApplicationStatus.FULL_ACCREDITATION, ApplicationStatus.DENIED, ApplicationStatus.REJECTED]
            ).count(),
            'color': 'dark',
        },
        {
            'label': 'طلبات افتتاح الكليات والبرامج النشطة',
            'count': OpeningRequest.objects.exclude(
                stage__in=[OpeningRequest.Stage.STAGE_1_DRAFT, OpeningRequest.Stage.STAGE_6_LICENSED, OpeningRequest.Stage.STAGE_6_DENIED, OpeningRequest.Stage.STAGE_2_MINISTRY_REJECTED]
            ).count(),
            'color': 'primary',
        },
        {
            'label': 'دورات التحسين المستمر النشطة (6 مراحل)',
            'count': ImprovementSurveillanceCycle.objects.exclude(
                current_stage=ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED
            ).count(),
            'color': 'success',
        },
        {
            'label': 'خزينة التراخيص الوزارية المسجلة',
            'count': HigherEducationLicense.objects.count(),
            'color': 'info',
        },
        {
            'label': 'إصدارات المعايير قيد المراجعة والاعتماد',
            'count': StandardVersion.objects.filter(
                status__in=[
                    StandardVersion.VersionStatus.DRAFT,
                    StandardVersion.VersionStatus.UNDER_REVIEW,
                    StandardVersion.VersionStatus.APPROVED,
                ]
            ).count(),
            'color': 'warning',
        },
    ]
    sec3_recent_licenses = HigherEducationLicense.objects.select_related('institution', 'college').order_by('-created_at')[:12]
    sec3_pending_standards = StandardVersion.objects.filter(
        status__in=[
            StandardVersion.VersionStatus.DRAFT,
            StandardVersion.VersionStatus.UNDER_REVIEW,
            StandardVersion.VersionStatus.APPROVED,
        ]
    ).order_by('-updated_at')[:10]
    all_recent_logs = SecretariatActionLog.objects.select_related('actor', 'application__institution').order_by('-created_at')[:35]

    # 4. القسم الرابع: سجل قرارات المجلس الصادرة ومتابعة تنفيذها (النشر بالسجل + مذكرات الإخطار الخارجية)
    from apps.decisions.models import AccreditationCertificate, AccreditationExternalNotice
    recent_decisions = AccreditationDecision.objects.select_related(
        'application__institution', 'application__program', 'meeting', 'certificate'
    ).order_by('-decision_date', '-created_at')[:30]
    pending_registry_certs = AccreditationCertificate.objects.select_related(
        'decision__application__institution', 'decision__application__program'
    ).filter(is_published_in_registry=False).order_by('-issue_date', '-pk')
    external_notices = AccreditationExternalNotice.objects.select_related(
        'decision__application__institution', 'certificate', 'prepared_by', 'signed_by'
    ).order_by('-created_at')[:40]
    draft_notices_count = AccreditationExternalNotice.objects.filter(
        status=AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN
    ).count()
    recent_resolutions = CouncilResolution.objects.select_related(
        'meeting', 'agenda_item', 'responsible_user'
    ).order_by('-issue_date')[:25]
    recent_meetings = CouncilMeeting.objects.order_by('-meeting_date')[:15]

    sec1_badge = (
        sec1_ready_dossiers.filter(
            status=CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION
        ).count()
        + sec1_opening_for_secgen.count()
        + sec1_cycles_for_secgen.count()
    )
    sec2_badge = sec2_grievances.count()
    sec4_badge = pending_registry_certs.count() + draft_notices_count

    sections_meta = [
        {
            'num': 1,
            'title': '1. الملفات الجاهزة (الاعتماد + الافتتاح + التحسين)',
            'icon': 'fa-folder-plus',
            'badge': sec1_badge,
            'total': sec1_ready_dossiers.count() + sec1_sent_dossiers.count() + sec1_opening_for_secgen.count() + sec1_cycles_for_secgen.count(),
        },
        {
            'num': 2,
            'title': '2. التظلمات واللوائح والترشيحات للعرض على المجلس',
            'icon': 'fa-landmark',
            'badge': sec2_badge,
            'total': sec2_grievances.count() + sec2_policies.count() + sec2_nominations.count(),
        },
        {
            'num': 3,
            'title': '3. لوحة الرقابة التنفيذية والتراخيص والمعايير',
            'icon': 'fa-gauge-high',
            'badge': sec3_pending_standards.count(),
            'total': all_recent_logs.count(),
        },
        {
            'num': 4,
            'title': '4. تنفيذ القرارات والنشر بالسجل ومذكرات الإخطار',
            'icon': 'fa-award',
            'badge': sec4_badge,
            'total': recent_decisions.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge + sec4_badge,
        'sec1_ready_dossiers': sec1_ready_dossiers,
        'sec1_sent_dossiers': sec1_sent_dossiers,
        'sec1_opening_for_secgen': sec1_opening_for_secgen,
        'sec1_cycles_for_secgen': sec1_cycles_for_secgen,
        'sec2_grievances': sec2_grievances,
        'sec2_policies': sec2_policies,
        'sec2_nominations': sec2_nominations,
        'oversight_kpis': oversight_kpis,
        'sec3_recent_licenses': sec3_recent_licenses,
        'sec3_pending_standards': sec3_pending_standards,
        'all_recent_logs': all_recent_logs,
        'recent_decisions': recent_decisions,
        'pending_registry_certs': pending_registry_certs,
        'external_notices': external_notices,
        'authority_type_choices': AccreditationExternalNotice.AuthorityType.choices,
        'recent_resolutions': recent_resolutions,
        'recent_meetings': recent_meetings,
    }
    return render(request, 'dashboard/roles/secgen_hub.html', context)


@login_required
def secgen_elevate_policy_to_chairman(request, policy_pk):
    """القسم 2: رفع لائحة/سياسة بمذكرة الأمين العام إلى رئيس مجلس الاعتماد (بعد المراجعة القانونية)."""
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع اللوائح بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if policy.status in [
        CouncilPolicy.RatificationStatus.RATIFIED,
        CouncilPolicy.RatificationStatus.EFFECTIVE,
        CouncilPolicy.RatificationStatus.SUPERSEDED,
    ]:
        return HttpResponseForbidden("اللائحة مصادق عليها أو نافذة رسمياً ولا يمكن إعادة رفعها.")

    # H-4: Cannot bypass Legal Director review for unreviewed/draft policies
    if policy.status in [
        CouncilPolicy.RatificationStatus.DRAFT,
        CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW,
        CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION,
    ] and policy.legal_review_status != 'COMPLIANT':
        return HttpResponseForbidden("لا يمكن رفع اللائحة لرئيس المجلس قبل استكمال المراجعة وإجازتها قانونياً من مدير الشؤون القانونية.")

    memo = request.POST.get('secgen_memo', '').strip()
    with transaction.atomic():
        if policy.status in [
            CouncilPolicy.RatificationStatus.LEGAL_CLEARED,
            CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS,
            CouncilPolicy.RatificationStatus.DRAFT,
            CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW,
        ]:
            policy.status = CouncilPolicy.RatificationStatus.SUBMITTED_TO_COUNCIL
            policy.save(update_fields=['status', 'updated_at'])

        _log_sec_action(
            section_number=7,
            action_code='SECGEN_ELEVATED_POLICY_TO_CHAIRMAN',
            title=f"رفع اللائحة/السياسة ({policy.title}) بمذكرة أمين عام المجلس إلى رئيس المجلس",
            actor=request.user,
            target_role=User.Roles.COUNCIL_CHAIRMAN,
            notes=memo,
        )
        record_audit_log(
            user=request.user,
            action='SECGEN_ELEVATED_POLICY',
            target_model='CouncilPolicy',
            target_id=policy.pk,
            details=f"رفع اللائحة ({policy.title}) بمذكرة أمين عام المجلس إلى رئيس المجلس.",
            request=request,
        )
        for chair in _get_chairman_users():
            send_notification(
                user=chair,
                title=f"مذكرة أمين عام المجلس برفع لائحة/سياسة للعرض: {policy.title}",
                message=f"رفع أمين عام المجلس وثيقة ({policy.title} v{policy.version_number}) لإدراجها في جلسة المجلس. {memo}",
                url="/decisions/chairman-hub/?section=4",
            )
    messages.success(request, f"تم رفع اللائحة ({policy.title}) بمذكرة الأمين العام إلى رئيس مجلس الاعتماد.")
    return redirect('/accreditation/secgen-hub/?section=2')


@login_required
def secgen_elevate_nomination_to_chairman(request, nomination_pk):
    """القسم 2: رفع ملف ترشيح بمذكرة الأمين العام إلى رئيس مجلس الاعتماد."""
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع ملفات الترشيح بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    nomination = get_object_or_404(BoardNomination, pk=nomination_pk)
    memo = request.POST.get('secgen_memo', '').strip()
    with transaction.atomic():
        _log_sec_action(
            section_number=7,
            action_code='SECGEN_ELEVATED_NOMINATION_TO_CHAIRMAN',
            title=f"رفع ملف ترشيح ({nomination.nominee_name}) بمذكرة أمين عام المجلس إلى رئيس المجلس",
            actor=request.user,
            target_role=User.Roles.COUNCIL_CHAIRMAN,
            notes=memo,
        )
        record_audit_log(
            user=request.user,
            action='SECGEN_ELEVATED_NOMINATION',
            target_model='BoardNomination',
            target_id=nomination.pk,
            details=f"رفع ملف ترشيح ({nomination.nominee_name}) بمذكرة أمين عام المجلس إلى رئيس المجلس.",
            request=request,
        )
        for chair in _get_chairman_users():
            send_notification(
                user=chair,
                title=f"مذكرة أمين عام المجلس برفع ملف ترشيح: {nomination.nominee_name}",
                message=f"رفع أمين عام المجلس ملف ترشيح ({nomination.nominee_name} — {nomination.get_proposed_position_display()}) للعرض. {memo}",
                url="/decisions/chairman-hub/?section=4",
            )
    messages.success(request, f"تم رفع ملف ترشيح ({nomination.nominee_name}) إلى رئيس مجلس الاعتماد.")
    return redirect('/accreditation/secgen-hub/?section=2')


@login_required
def secgen_elevate_grievance_to_chairman(request, grievance_pk):
    """القسم 2: رفع ملف التظلم الموقّع قانونياً بمذكرة الأمين العام إلى رئيس مجلس الاعتماد لتشكيل اللجنة."""
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع التظلمات بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )
    final_grievance_statuses = {
        RegistryGrievanceAppeal.AppealStatus.FINAL_UPHELD,
        RegistryGrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
        RegistryGrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
        RegistryGrievanceAppeal.AppealStatus.FORMALLY_REJECTED,
    }
    if grievance.status in final_grievance_statuses:
        return HttpResponseForbidden("صدر قرار نهائي في هذا التظلم ولا يمكن إعادة رفعه لرئيس المجلس.")

    memo = request.POST.get('secgen_memo', '').strip()
    from apps.grievances.services import secgen_elevate_grievance_to_chairman_service
    try:
        with transaction.atomic():
            if grievance.status in (
                RegistryGrievanceAppeal.AppealStatus.SENT_TO_SECGEN,
                RegistryGrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
                RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
            ):
                secgen_elevate_grievance_to_chairman_service(
                    grievance=grievance,
                    secgen_user=request.user,
                    memo=memo,
                )
            _log_sec_action(
                section_number=6,
                action_code='SECGEN_ELEVATED_GRIEVANCE_TO_CHAIRMAN',
                title=f"رفع التظلم ({grievance.grievance_number}) بمذكرة أمين عام المجلس إلى رئيس المجلس لتشكيل اللجنة",
                actor=request.user,
                application=grievance.decision.application if grievance.decision_id else None,
                target_role=User.Roles.COUNCIL_CHAIRMAN,
                notes=memo,
            )
        messages.success(request, f"تم رفع ملف التظلم ({grievance.grievance_number}) بمذكرة الأمين العام إلى رئيس مجلس الاعتماد.")
    except (PermissionError, ValueError) as exc:
        messages.error(request, str(exc))
    return redirect('/accreditation/secgen-hub/?section=2')
