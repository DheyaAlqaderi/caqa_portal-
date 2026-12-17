"""
DG Evaluation & External Review Hub Views (بوابة مدير عام التقييم والمراجعة الخارجية — 5 أقسام)
================================================================================================
متناسقة بالكامل مع بوابة سكرتارية الأمانة العامة الموحدة (القسمين 3 و4):
  1. القسم الأول: تعيين وتكليف فرق التقييم الخارجي (وارد من القسم 4 بالسكرتارية -> يعود بتقرير الأسماء والبيانات للقسم 4).
  2. القسم الثاني: إعداد واعتماد خطط الزيارات الميدانية (يعود بتقرير خطة الزيارة للقسمين 3 و4 بالسكرتارية لإرسالها لرئيس الفريق).
  3. القسم الثالث: تقارير فرق التقييم الواردة من السكرتارية (الأولي + شواهد الزيارة المرحلة 4 + التقرير النهائي -> اعتماد وإرجاع للقسم 9).
  4. القسم الرابع: السجل الوطني للخبراء والمحكمين الخارجيين.
  5. القسم الخامس: أرشيف التقييمات والزيارات الميدانية وسجل الإجراءات.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.site_visits.models import SiteVisitSchedule
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    SecretariatActionLog,
    FinalExternalEvaluationReport,
    ConflictOfInterestDeclaration,
)
from .phase2_views import get_council_secretary_users
from .secretariat_hub_views import _sync_legacy_applications_into_hub, _log_sec_action


def _is_dg_evaluation_operator(user):
    """Strictly ONLY DG_EVALUATION (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.DG_EVALUATION or user.is_superuser
        )
    )


@login_required
def dg_evaluation_hub_dashboard(request):
    """
    غرفة عمليات وبوابة مدير عام التقييم والمراجعة الخارجية (5 أقسام).
    محصورة حصراً بدور DG_EVALUATION (أو مدير النظام).
    """
    if not _is_dg_evaluation_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير عام التقييم والمراجعة الخارجية (5 أقسام) مخصصة حصراً لمدير عام التقييم والمراجعة الخارجية."
        )

    _sync_legacy_applications_into_hub()

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 5:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    base_hub_qs = SecretariatHubState.objects.select_related(
        'application__institution',
        'application__college',
        'application__program__college',
        'application__review_team__chairperson',
        'application__site_visit',
        'application__final_evaluation_report',
        'application__reviewer_desk_report',
    ).prefetch_related(
        'application__review_team__members__user',
        'application__coi_declarations',
        'application__evidences',
    )

    # 1. القسم الأول: تعيين وتكليف فرق التقييم الخارجي (وارد من القسم 4 بالسكرتارية)
    sec1_pending_team = base_hub_qs.filter(
        desk_status=SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
    ).order_by('-sent_to_dg_eval_at', '-updated_at')
    sec1_assigned_teams = base_hub_qs.filter(
        desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC,
            SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI,
            SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR,
            SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR,
        ]
    ).order_by('-team_assigned_notified_at', '-updated_at')[:25]

    # 2. القسم الثاني: إعداد واعتماد خطط الزيارات الميدانية (بعد قبول الفريق وإقرار النزاهة)
    sec2_ready_for_visit_plan = base_hub_qs.filter(
        desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR,
            SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM,
        ]
    ).order_by('-coi_notified_at', '-updated_at')
    sec2_sent_visit_plans = base_hub_qs.filter(
        desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR,
        ]
    ).order_by('-visit_plan_received_at', '-updated_at')[:25]

    # 3. القسم الثالث: تقارير فرق التقييم الواردة من السكرتارية (القسم 3 بالسكرتارية)
    sec3_incoming_reports = base_hub_qs.filter(
        Q(prelim_report_status=SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL) |
        Q(site_visit_evidence_status=SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL) |
        Q(final_report_status=SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL)
    ).order_by('-updated_at')

    # 4. القسم الرابع: السجل الوطني للخبراء والمحكمين الخارجيين
    search_q = request.GET.get('q', '').strip()
    certified_only = request.GET.get('certified', '') == '1'
    evaluators_qs = User.objects.filter(
        role=User.Roles.EXTERNAL_REVIEWER,
        is_active=True,
    ).annotate(
        chaired_count=Count('chaired_panels', distinct=True),
        member_count=Count('team_memberships', distinct=True),
    ).order_by('-is_certified_evaluator', 'first_name', 'username')
    if search_q:
        evaluators_qs = evaluators_qs.filter(
            Q(first_name__icontains=search_q) |
            Q(last_name__icontains=search_q) |
            Q(username__icontains=search_q) |
            Q(specialization__icontains=search_q)
        )
    if certified_only:
        evaluators_qs = evaluators_qs.filter(is_certified_evaluator=True)

    # All active reviewers for Section 1 team assignment form
    all_evaluators = User.objects.filter(
        role=User.Roles.EXTERNAL_REVIEWER,
        is_active=True,
    ).order_by('first_name', 'username')

    # 5. القسم الخامس: أرشيف التقييمات والزيارات الميدانية وسجل الإجراءات
    archive_visits = SiteVisitSchedule.objects.select_related(
        'application__institution', 'application__review_team__chairperson'
    ).order_by('-start_date')[:30]
    my_action_logs = SecretariatActionLog.objects.filter(
        Q(target_role=User.Roles.DG_EVALUATION) |
        Q(actor__role=User.Roles.DG_EVALUATION) |
        Q(action_code__startswith='DG_EVAL_')
    ).select_related('actor', 'application__institution').order_by('-created_at')[:35]

    # زيارات تقييم جاهزية الافتتاح الميدانية + زيارات التحقق الميداني لدورات التحسين المستمر
    from apps.institutions.models import OpeningRequest
    from apps.surveillance.models import ImprovementSurveillanceCycle

    sec1_opening_visits = OpeningRequest.objects.filter(
        stage__in=[
            OpeningRequest.Stage.STAGE_4_SITE_VISIT,
            OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION,
        ]
    ).select_related('institution', 'target_college').prefetch_related('technical_committee').order_by('-updated_at')

    sec2_surveillance_visits = ImprovementSurveillanceCycle.objects.filter(
        current_stage__in=[
            ImprovementSurveillanceCycle.Stage.STAGE_3_DESK_REVIEW,
            ImprovementSurveillanceCycle.Stage.STAGE_4_SITE_VISIT,
        ]
    ).select_related('decision__application__institution', 'decision__application__program').order_by('-updated_at')

    sec1_badge = sec1_pending_team.count() + sec1_opening_visits.count()
    sec2_badge = sec2_ready_for_visit_plan.count() + sec2_surveillance_visits.count()
    sec3_badge = sec3_incoming_reports.filter(
        final_report_status=SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
        sent_to_secgen=False,
    ).count()

    sections_meta = [
        {
            'num': 1,
            'title': '1. تعيين فرق التقييم ولجان الافتتاح',
            'icon': 'fa-users-gear',
            'badge': sec1_badge,
            'total': sec1_badge + sec1_assigned_teams.count(),
        },
        {
            'num': 2,
            'title': '2. خطط الزيارات الميدانية وزيارات التحسين',
            'icon': 'fa-calendar-days',
            'badge': sec2_badge,
            'total': sec2_badge + sec2_sent_visit_plans.count(),
        },
        {
            'num': 3,
            'title': '3. تقارير فرق التقييم الواردة من السكرتارية',
            'icon': 'fa-file-shield',
            'badge': sec3_badge,
            'total': sec3_incoming_reports.count(),
        },
        {
            'num': 4,
            'title': '4. السجل الوطني للخبراء والمحكمين',
            'icon': 'fa-address-book',
            'badge': 0,
            'total': evaluators_qs.count(),
        },
        {
            'num': 5,
            'title': '5. أرشيف التقييمات والزيارات الميدانية',
            'icon': 'fa-box-archive',
            'badge': 0,
            'total': archive_visits.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'sec1_opening_visits': sec1_opening_visits,
        'sec2_surveillance_visits': sec2_surveillance_visits,
        'total_pending_all': sec1_badge + sec2_badge + sec3_badge,
        'sec1_pending_team': sec1_pending_team,
        'sec1_assigned_teams': sec1_assigned_teams,
        'all_evaluators': all_evaluators,
        'sec2_ready_for_visit_plan': sec2_ready_for_visit_plan,
        'sec2_sent_visit_plans': sec2_sent_visit_plans,
        'sec3_incoming_reports': sec3_incoming_reports,
        'evaluators_list': evaluators_qs[:80],
        'search_q': search_q,
        'certified_only': certified_only,
        'archive_visits': archive_visits,
        'my_action_logs': my_action_logs,
        'conflict_count': ConflictOfInterestDeclaration.objects.filter(is_conflict_acknowledged=True).count(),
    }
    return render(request, 'dashboard/roles/dg_evaluation_hub.html', context)


@login_required
def dg_eval_endorse_final_report(request, pk):
    """
    القسم 3 من بوابة مدير عام التقييم والمراجعة الخارجية:
    اعتماد التقرير النهائي للتقييم الخارجي فنياً وإعادته للسكرتارية (القسمين 5 و9) جاهزاً للرفع للأمين العام،
    أو إرجاعه بملاحظات فنية إلى القسم 3 بسكرتارية الأمانة العامة.
    """
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_dg_evaluation_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: اعتماد أو إرجاع التقرير النهائي للتقييم الخارجي مخصص حصراً لمدير عام التقييم والمراجعة الخارجية."
        )

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=pk)
    if application.status in [
        ApplicationStatus.FULL_ACCREDITATION,
        ApplicationStatus.CONDITIONAL_ACCREDITATION,
        ApplicationStatus.DENIED,
        ApplicationStatus.REJECTED,
    ]:
        return HttpResponseForbidden("صدر قرار نهائي في هذا الطلب ولا يمكن تعديل اعتماد التقرير النهائي.")

    hub = SecretariatHubState.for_app(application)
    decision = request.POST.get('endorse_decision', 'APPROVE').strip().upper()
    notes = request.POST.get('notes', '').strip()

    with transaction.atomic():
        final_rep = getattr(application, 'final_evaluation_report', None)
        if decision == 'APPROVE':
            if final_rep:
                final_rep.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.REGISTERED_AND_REFERRED
                final_rep.registered_by_dg_at = timezone.now()
                final_rep.save(update_fields=['workflow_stage', 'registered_by_dg_at'])

            hub.archived_in_ready_reports = True
            hub.archived_at = hub.archived_at or timezone.now()
            hub.ready_for_secgen = True
            hub.save(update_fields=['archived_in_ready_reports', 'archived_at', 'ready_for_secgen', 'updated_at'])

            _log_sec_action(
                section_number=9,
                action_code='DG_EVAL_ENDORSED_FINAL_TO_SEC9',
                title=f"اعتماد مدير عام التقييم للتقرير النهائي ({application.application_number}) وتأكيده جاهزاً للأمين العام",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=notes,
            )
            record_audit_log(
                user=request.user,
                action='DG_EVAL_FINAL_REPORT_ENDORSED',
                target_model='AccreditationApplication',
                target_id=application.pk,
                details=f"اعتماد مدير عام التقييم للتقرير النهائي للطلب ({application.application_number}) وإعادته للسكرتارية القسم 9.",
                request=request,
            )
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"اعتماد مدير عام التقييم للتقرير النهائي ({application.application_number}) — جاهز للأمين العام",
                    message=(
                        f"اعتمد مدير عام التقييم والمراجعة الخارجية التقرير النهائي لـ ({application.institution.name}) "
                        f"رقم ({application.application_number}). أصبح الملف مكتملاً في القسم التاسع لإرساله لأمين عام الأمانة."
                    ),
                    url="/accreditation/secretariat-hub/?section=9",
                )
            messages.success(request, f"تم اعتماد التقرير النهائي للطلب ({application.application_number}) وإشعار سكرتارية الأمانة العامة لرفعه لأمين عام المجلس.")
        else:
            if not notes:
                messages.error(request, "يجب كتابة الملاحظات الفنية عند إعادة التقرير إلى سكرتارية الأمانة.")
                return redirect('/accreditation/dg-evaluation-hub/?section=3')

            # H-3 fix: Clear ready_for_secgen & archived_in_ready_reports so rejected report is removed from Secretariat Section 9!
            hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.ready_for_secgen = False
            hub.archived_in_ready_reports = False
            hub.save(update_fields=['final_report_status', 'ready_for_secgen', 'archived_in_ready_reports', 'updated_at'])

            _log_sec_action(
                section_number=3,
                action_code='DG_EVAL_RETURNED_FINAL_WITH_NOTES',
                title=f"إعادة التقرير النهائي ({application.application_number}) بملاحظات فنية من مدير عام التقييم للسكرتارية",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=notes,
            )
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"ملاحظات مدير عام التقييم على التقرير النهائي ({application.application_number})",
                    message=f"أعاد مدير عام التقييم التقرير النهائي لـ ({application.institution.name}) بالملاحظات التالية: {notes}",
                    url="/accreditation/secretariat-hub/?section=3",
                )
            messages.warning(request, f"تمت إعادة التقرير النهائي للطلب ({application.application_number}) بالملاحظات الفنية إلى سكرتارية الأمانة العامة.")

    return redirect('/accreditation/dg-evaluation-hub/?section=3')
