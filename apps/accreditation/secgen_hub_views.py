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

    # 1. القسم الأول: الملفات والتقارير الجاهزة الواردة من السكرتارية (القسم 9)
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
            RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL,
        ]
    ).select_related('institution', 'decision__application').order_by('-updated_at')[:30]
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
    ]
    all_recent_logs = SecretariatActionLog.objects.select_related('actor', 'application__institution').order_by('-created_at')[:35]

    # 4. القسم الرابع: سجل قرارات المجلس الصادرة ومتابعة تنفيذها
    recent_decisions = AccreditationDecision.objects.select_related(
        'application__institution', 'application__program', 'meeting', 'certificate'
    ).order_by('-decision_date', '-created_at')[:30]
    recent_resolutions = CouncilResolution.objects.select_related(
        'meeting', 'agenda_item', 'responsible_user'
    ).order_by('-issue_date')[:25]
    recent_meetings = CouncilMeeting.objects.order_by('-meeting_date')[:15]

    sec1_badge = sec1_ready_dossiers.filter(
        status=CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION
    ).count()
    sec2_badge = sec2_grievances.count()

    sections_meta = [
        {
            'num': 1,
            'title': '1. الملفات الجاهزة وتجميع ملف التقييم الجامع',
            'icon': 'fa-folder-plus',
            'badge': sec1_badge,
            'total': sec1_ready_dossiers.count() + sec1_sent_dossiers.count(),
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
            'title': '3. لوحة الرقابة التنفيذية على إدارات الأمانة',
            'icon': 'fa-gauge-high',
            'badge': 0,
            'total': all_recent_logs.count(),
        },
        {
            'num': 4,
            'title': '4. سجل قرارات المجلس ومتابعة تنفيذها',
            'icon': 'fa-award',
            'badge': 0,
            'total': recent_decisions.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge,
        'sec1_ready_dossiers': sec1_ready_dossiers,
        'sec1_sent_dossiers': sec1_sent_dossiers,
        'sec2_grievances': sec2_grievances,
        'sec2_policies': sec2_policies,
        'sec2_nominations': sec2_nominations,
        'oversight_kpis': oversight_kpis,
        'all_recent_logs': all_recent_logs,
        'recent_decisions': recent_decisions,
        'recent_resolutions': recent_resolutions,
        'recent_meetings': recent_meetings,
    }
    return render(request, 'dashboard/roles/secgen_hub.html', context)


@login_required
def secgen_elevate_policy_to_chairman(request, policy_pk):
    """القسم 2: رفع لائحة/سياسة بمذكرة الأمين العام إلى رئيس مجلس الاعتماد."""
    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع اللوائح بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if request.method == 'POST':
        memo = request.POST.get('secgen_memo', '').strip()
        with transaction.atomic():
            if policy.status in [
                CouncilPolicy.RatificationStatus.DRAFT,
                CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW,
                CouncilPolicy.RatificationStatus.LEGAL_CLEARED,
                CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS,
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
    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع ملفات الترشيح بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    nomination = get_object_or_404(BoardNomination, pk=nomination_pk)
    if request.method == 'POST':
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
            for chair in _get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"مذكرة أمين عام المجلس برفع ملف ترشيح: {nomination.nominee_name}",
                    message=f"رفع أمين عام المجلس ملف ترشيح ({nomination.nominee_name} — {nomination.get_proposed_position_display()}) للعرض. {memo}",
                    url="/decisions/workspace/",
                )
        messages.success(request, f"تم رفع ملف ترشيح ({nomination.nominee_name}) إلى رئيس مجلس الاعتماد.")
    return redirect('/accreditation/secgen-hub/?section=2')


@login_required
def secgen_elevate_grievance_to_chairman(request, grievance_pk):
    """القسم 2: رفع ملف التظلم بمذكرة الأمين العام إلى رئيس مجلس الاعتماد للبت في الجلسة."""
    if not _is_secgen_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: رفع التظلمات بمذكرة الأمين العام مخصص حصراً لأمين عام المجلس.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )
    if request.method == 'POST':
        memo = request.POST.get('secgen_memo', '').strip()
        with transaction.atomic():
            _log_sec_action(
                section_number=6,
                action_code='SECGEN_ELEVATED_GRIEVANCE_TO_CHAIRMAN',
                title=f"رفع التظلم ({grievance.grievance_number}) بمذكرة أمين عام المجلس إلى رئيس المجلس للعرض",
                actor=request.user,
                application=grievance.decision.application if grievance.decision_id else None,
                target_role=User.Roles.COUNCIL_CHAIRMAN,
                notes=memo,
            )
            for chair in _get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"مذكرة أمين عام المجلس برفع تظلم للعرض على المجلس: {grievance.grievance_number}",
                    message=f"رفع أمين عام المجلس ملف التظلم رقم ({grievance.grievance_number}) لمؤسسة ({grievance.institution.name}) لإدراجه في جدول أعمال الجلسة. {memo}",
                    url=f"/grievances/{grievance.pk}/",
                )
        messages.success(request, f"تم رفع ملف التظلم ({grievance.grievance_number}) إلى رئيس مجلس الاعتماد للعرض.")
    return redirect('/accreditation/secgen-hub/?section=2')
