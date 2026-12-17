"""
Council Chairman (6 Sections) & Board Member (4 Sections) Dedicated Hubs (المرحلة الثامنة)
==========================================================================================
فصل تام وصارم للسلطات السيادية بين:

أولاً — بوابة رئيس مجلس الاعتماد الأكاديمي (COUNCIL_CHAIRMAN — 6 أقسام):
  1. ملفات التقييم الجامعة الواردة من أمين عام المجلس (إنشاء جلسة وإدراج الملف).
  2. إدارة جلسات المجلس، الدعوات، النصاب القانوني، والبدء/الإنهاء.
  3. إصدار القرارات النهائية للاعتماد والشهادات الرقمية (QR).
  4. التظلمات واللوائح والسياسات والترشيحات المرفوعة للمجلس.
  5. خطط التحسين المستمر وتقارير المتابعة السنوية وإصدار قرار المجلس بشأنها.
  6. سجل القرارات والشهادات ومحاضر الجلسات السيادية.

ثانياً — بوابة عضو مجلس الإدارة (BOARD_MEMBER / COUNCIL_VICE_CHAIRMAN — 4 أقسام):
  1. دعوات الجلسات وتأكيد الحضور (النصاب القانوني).
  2. قاعة التصويت السري المشفر (أثناء انعقاد الجلسة فقط).
  3. مكتبة دراسة ملفات التقييم الجامعة وخطط التحسين وتقارير المتابعة واللوائح والتظلمات.
  4. سجل حضوري ومشاركاتي والقرارات الصادرة.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.phase1_views import _dedupe_users, get_university_decision_trio
from apps.accreditation.phase2_views import get_council_secretary_users
from apps.accreditation.secretariat_hub_views import _log_sec_action
from apps.grievances.models import (
    GrievanceAppeal as RegistryGrievanceAppeal,
    GrievanceCommitteeMember,
)
from apps.surveillance.models import (
    ContinuousImprovementPlan,
    AnnualMonitoringReport,
    SurveillanceVisit,
)
from .models import (
    CouncilEvaluationDossier,
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilBallot,
    CouncilBallotVoterRecord,
    CouncilSecretVote,
    CouncilMeetingMinutes,
    AccreditationTier,
    AccreditationDecision,
    AccreditationCertificate,
    CouncilPolicy,
    BoardNomination,
    SovereignTransaction,
)


def _is_chairman_operator(user):
    """Strictly ONLY COUNCIL_CHAIRMAN (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.COUNCIL_CHAIRMAN or user.is_superuser
        )
    )


def _is_board_member_operator(user):
    """Strictly ONLY BOARD_MEMBER or COUNCIL_VICE_CHAIRMAN (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role in [User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN]
            or user.is_superuser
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


# ==============================================================================
# 1. بوابة رئيس مجلس الاعتماد الأكاديمي (COUNCIL_CHAIRMAN — 6 أقسام)
# ==============================================================================

@login_required
def chairman_hub_dashboard(request):
    """
    بوابة رئيس مجلس الاعتماد الأكاديمي (6 أقسام).
    محصورة حصراً بدور COUNCIL_CHAIRMAN (أو مدير النظام).
    """
    if not _is_chairman_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة رئيس مجلس الاعتماد الأكاديمي (6 أقسام) مخصصة حصراً لرئيس المجلس."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 6:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # 1. القسم الأول: ملفات التقييم الجامعة وطلبات الافتتاح الواردة من أمين عام المجلس
    from apps.institutions.models import OpeningRequest
    sec1_incoming_dossiers = CouncilEvaluationDossier.objects.filter(
        status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN
    ).select_related(
        'application__institution', 'application__program', 'compiled_by'
    ).order_by('-sent_to_chairman_at', '-updated_at')

    sec1_incoming_openings = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
        docketed_meeting__isnull=True,
    ).select_related('institution', 'target_college', 'secgen_endorsed_by').order_by('-secgen_endorsed_at', '-updated_at')

    sec1_docketed_openings = OpeningRequest.objects.filter(
        docketed_meeting__isnull=False,
    ).select_related('institution', 'docketed_meeting', 'docketed_ballot').order_by('-updated_at')[:20]

    sec1_docketed_dossiers = CouncilEvaluationDossier.objects.filter(
        status__in=[
            CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            CouncilEvaluationDossier.DossierStatus.DECIDED,
        ]
    ).select_related('application__institution', 'docketed_meeting').order_by('-updated_at')[:20]

    # 2. القسم الثاني: إدارة جلسات المجلس، الدعوات، النصاب، والبدء/الإنهاء
    sec2_meetings_qs = CouncilMeeting.objects.prefetch_related(
        'attendances__member', 'docketed_dossiers__application__institution', 'agenda_items', 'ballots'
    ).order_by('-created_at')[:25]
    sec2_meetings = []
    for m in sec2_meetings_qs:
        sec2_meetings.append({
            'meeting': m,
            'confirmed_count': m.confirmed_attendance_count(),
            'quorum_required': m.effective_quorum_required(),
            'quorum_met': m.is_quorum_met(),
            'invited_count': m.attendances.filter(
                attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER
            ).count(),
        })
    eligible_board_members = User.objects.filter(
        role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).order_by('first_name', 'username')

    # 3. القسم الثالث: إصدار القرارات النهائية للاعتماد والشهادات الرقمية (QR)
    sec3_ready_for_decision = CouncilEvaluationDossier.objects.filter(
        status=CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
        docketed_meeting__status__in=[
            CouncilMeeting.MeetingStatus.COMPLETED,
            CouncilMeeting.MeetingStatus.ADJOURNED,
            CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
        ]
    ).select_related(
        'application__institution', 'application__program', 'docketed_meeting'
    ).order_by('-updated_at')

    sec3_items = []
    for d in sec3_ready_for_decision:
        ballot = CouncilBallot.objects.filter(
            meeting=d.docketed_meeting, application=d.application
        ).order_by('-closed_at').first()
        sec3_items.append({
            'dossier': d,
            'ballot': ballot,
            'analytics': ballot.get_tier_analytics() if ballot else None,
        })

    sec3_opening_ready = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
        docketed_meeting__status__in=[
            CouncilMeeting.MeetingStatus.COMPLETED,
            CouncilMeeting.MeetingStatus.ADJOURNED,
            CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
        ],
        docketed_ballot__status=CouncilBallot.BallotStatus.CLOSED,
    ).select_related('institution', 'target_college', 'docketed_meeting', 'docketed_ballot').order_by('-updated_at')

    # 4. القسم الرابع: التظلمات واللوائح والسياسات والترشيحات المرفوعة للمجلس
    sec4_grievances_qs = RegistryGrievanceAppeal.objects.filter(
        status__in=[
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
    ).select_related('institution', 'decision__application', 'finance_cleared_by').order_by('-updated_at')
    sec4_policies = CouncilPolicy.objects.order_by('-updated_at')[:30]
    sec4_nominations = BoardNomination.objects.order_by('-updated_at')[:30]

    # 5. القسم الخامس (المضاف): خطط التحسين المستمر وتقارير المتابعة السنوية وإصدار قرار بشأنها
    sec5_improvement_plans = ContinuousImprovementPlan.objects.select_related(
        'decision__application__institution',
        'decision__application__program',
        'decided_by',
    ).prefetch_related('action_items').order_by('-submission_date', '-id')
    sec5_pending_plans_count = sec5_improvement_plans.filter(
        status__in=[
            ContinuousImprovementPlan.PlanStatus.SUBMITTED,
            ContinuousImprovementPlan.PlanStatus.UNDER_REVIEW,
            ContinuousImprovementPlan.PlanStatus.RESUBMITTED,
            ContinuousImprovementPlan.PlanStatus.TECHNICALLY_REVIEWED,
            ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL,
        ]
    ).count()

    sec5_annual_reports_qs = AnnualMonitoringReport.objects.select_related(
        'decision__application__institution',
        'decision__application__program',
    ).order_by('-submission_date', '-id')
    sec5_pending_reports_count = sec5_annual_reports_qs.filter(
        review_status__in=[
            AnnualMonitoringReport.ReviewStatus.SUBMITTED,
            AnnualMonitoringReport.ReviewStatus.UNDER_REVIEW,
            AnnualMonitoringReport.ReviewStatus.RESUBMITTED,
            AnnualMonitoringReport.ReviewStatus.TECHNICALLY_ACCEPTED,
            AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL,
        ]
    ).count()

    sec5_surveillance_visits = SurveillanceVisit.objects.select_related(
        'decision__application__institution'
    ).order_by('-visit_date')[:20]

    from apps.surveillance.models import ImprovementSurveillanceCycle
    sec5_surveillance_cycles = ImprovementSurveillanceCycle.objects.select_related(
        'decision__application__institution',
        'decision__application__program',
        'closure_report',
        'docketed_meeting',
    ).order_by('-updated_at')[:30]
    sec5_pending_cycles_count = ImprovementSurveillanceCycle.objects.filter(
        current_stage=ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING
    ).count()

    # 6. القسم السادس: سجل القرارات والشهادات ومذكرات الإخطار الخارجية ومحاضر الجلسات السيادية
    from apps.decisions.models import AccreditationExternalNotice
    sec6_decisions = AccreditationDecision.objects.select_related(
        'application__institution', 'application__program', 'meeting', 'certificate'
    ).order_by('-decision_date', '-created_at')[:40]
    sec6_certificates = AccreditationCertificate.objects.select_related(
        'decision__application__institution'
    ).order_by('-issue_date')[:30]
    sec6_minutes = CouncilMeetingMinutes.objects.select_related('meeting').order_by('-created_at')[:20]
    sec6_pending_notices = AccreditationExternalNotice.objects.select_related(
        'decision__application__institution', 'certificate', 'prepared_by'
    ).filter(
        status=AccreditationExternalNotice.NoticeStatus.SENT_FOR_CHAIRMAN_SIGN
    ).order_by('-updated_at')
    sec6_dispatched_notices = AccreditationExternalNotice.objects.select_related(
        'decision__application__institution', 'certificate', 'signed_by', 'acknowledged_by'
    ).filter(
        status__in=[
            AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
            AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
        ]
    ).order_by('-dispatched_at')[:25]

    sec1_badge = sec1_incoming_dossiers.count() + sec1_incoming_openings.count()
    sec2_badge = CouncilMeeting.objects.filter(
        status__in=[
            CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
            CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
            CouncilMeeting.MeetingStatus.IN_SESSION,
        ]
    ).count()
    sec3_badge = len(sec3_items) + sec3_opening_ready.count()
    sec4_badge = sec4_grievances_qs.filter(status=RegistryGrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL).count()
    sec5_badge = sec5_pending_plans_count + sec5_pending_reports_count + sec5_pending_cycles_count
    sec6_badge = sec6_pending_notices.count()

    sections_meta = [
        {'num': 1, 'title': '1. الملفات وطلبات الافتتاح الواردة من الأمين العام', 'icon': 'fa-folder-open', 'badge': sec1_badge, 'total': sec1_badge + sec1_docketed_dossiers.count() + sec1_docketed_openings.count()},
        {'num': 2, 'title': '2. إدارة جلسات المجلس والدعوات والنصاب', 'icon': 'fa-people-roof', 'badge': sec2_badge, 'total': len(sec2_meetings)},
        {'num': 3, 'title': '3. إصدار القرارات وتوصيات الافتتاح والشهادات (QR)', 'icon': 'fa-stamp', 'badge': sec3_badge, 'total': sec3_badge},
        {'num': 4, 'title': '4. التظلمات واللوائح والسياسات والترشيحات', 'icon': 'fa-scale-balanced', 'badge': sec4_badge, 'total': sec4_grievances_qs.count() + sec4_policies.count()},
        {'num': 5, 'title': '5. خطط التحسين والمتابعة وإصدار القرار', 'icon': 'fa-chart-line', 'badge': sec5_badge, 'total': sec5_improvement_plans.count() + sec5_annual_reports_qs.count()},
        {'num': 6, 'title': '6. القرارات ومذكرات الإخطار الخارجية والمحاضر', 'icon': 'fa-award', 'badge': sec6_badge, 'total': sec6_decisions.count()},
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec3_badge + sec4_badge + sec5_badge + sec6_badge,
        'sec1_incoming_dossiers': sec1_incoming_dossiers,
        'sec1_incoming_openings': sec1_incoming_openings,
        'sec1_docketed_dossiers': sec1_docketed_dossiers,
        'sec1_docketed_openings': sec1_docketed_openings,
        'sec2_meetings': sec2_meetings,
        'eligible_board_members': eligible_board_members,
        'sec3_items': sec3_items,
        'sec3_opening_ready': sec3_opening_ready,
        'opening_board_rec_choices': OpeningRequest.BoardRecommendation.choices,
        'decision_types': AccreditationDecision.DecisionType.choices,
        'accreditation_tiers': AccreditationTier.choices,
        'sec4_grievances': sec4_grievances_qs[:30],
        'sec4_policies': sec4_policies,
        'sec4_nominations': sec4_nominations,
        'sec5_improvement_plans': sec5_improvement_plans[:40],
        'sec5_annual_reports': sec5_annual_reports_qs[:35],
        'sec5_surveillance_cycles': sec5_surveillance_cycles,
        'sec6_pending_notices': sec6_pending_notices,
        'sec6_dispatched_notices': sec6_dispatched_notices,
        'sec5_surveillance_visits': sec5_surveillance_visits,
        'sec6_decisions': sec6_decisions,
        'sec6_certificates': sec6_certificates,
        'sec6_minutes': sec6_minutes,
    }
    return render(request, 'dashboard/roles/chairman_hub.html', context)


@login_required
def chairman_decide_improvement_plan(request, plan_pk):
    """
    القسم 5 (رئيس المجلس فقط): إصدار قرار مجلس الإدارة بشأن خطة التحسين المستمر
    (اعتماد رسمي / طلب متابعة استطلاعية ميدانية / إعادة للتعديل / اعتماد اكتمال وإغلاق).
    """
    if not _is_chairman_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إصدار قرار المجلس بشأن خطط التحسين المستمر مخصص حصراً لرئيس مجلس الاعتماد."
        )

    plan = get_object_or_404(
        ContinuousImprovementPlan.objects.select_related('decision__application__institution'),
        pk=plan_pk,
    )
    app = plan.decision.application

    if request.method == 'POST':
        target_status = request.POST.get('plan_decision', '').strip()
        notes = request.POST.get('approval_notes', '').strip()
        allowed_decisions = {
            ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
            ContinuousImprovementPlan.PlanStatus.FOLLOWUP_REQUIRED,
            ContinuousImprovementPlan.PlanStatus.NEEDS_REVISION,
            ContinuousImprovementPlan.PlanStatus.COMPLETED,
        }
        if target_status not in allowed_decisions:
            messages.error(request, "يرجى اختيار قرار صحيح لخطة التحسين المستمر.")
            return redirect('/decisions/chairman-hub/?section=5')

        with transaction.atomic():
            plan.status = target_status
            plan.is_approved_by_council = target_status in [
                ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
                ContinuousImprovementPlan.PlanStatus.COMPLETED,
            ]
            plan.approval_notes = notes or plan.approval_notes
            plan.decided_by = request.user
            plan.decided_at = timezone.now()
            plan.save()

            _log_sec_action(
                section_number=5,
                action_code='CHAIRMAN_IMPROVEMENT_PLAN_DECIDED',
                title=f"قرار رئيس المجلس في خطة التحسين ({plan.plan_title}): {plan.get_status_display()}",
                actor=request.user,
                application=app,
                target_role='UNIVERSITY',
                notes=notes,
            )
            record_audit_log(
                user=request.user,
                action='COUNCIL_IMPROVEMENT_PLAN_DECISION',
                target_model='ContinuousImprovementPlan',
                target_id=plan.pk,
                details=f"قرار رئيس المجلس بشأن خطة التحسين ({plan.plan_title}) لـ ({app.institution.name}): {plan.get_status_display()}. {notes}",
                request=request,
            )

            recipients = _dedupe_users(
                get_university_decision_trio(app) + _get_secgen_users() + get_council_secretary_users()
            )
            for u in recipients:
                send_notification(
                    user=u,
                    title=f"صدور قرار مجلس الاعتماد بشأن خطة التحسين المستمر ({app.institution.name})",
                    message=(
                        f"أصدر رئيس مجلس الاعتماد الأكاديمي قراره بشأن خطة التحسين ({plan.plan_title}) "
                        f"للطلب ({app.application_number}): [{plan.get_status_display()}]. "
                        f"{f'توجيهات المجلس: {notes}' if notes else ''}"
                    ),
                    url=f"/surveillance/manage/{plan.decision.pk}/",
                )

        messages.success(request, f"تم إصدار قرار المجلس في خطة التحسين ({plan.plan_title}): {plan.get_status_display()}.")

    return redirect('/decisions/chairman-hub/?section=5')


@login_required
def chairman_decide_annual_report(request, report_pk):
    """
    القسم 5 (رئيس المجلس فقط): إصدار قرار مجلس الإدارة بشأن تقرير المتابعة السنوي
    (استمرار سريان الاعتماد / إقرار زيارة استطلاعية ميدانية / توجيه إنذار واشتراطات تصحيحية).
    """
    if not _is_chairman_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إصدار قرار المجلس بشأن تقارير المتابعة السنوية مخصص حصراً لرئيس مجلس الاعتماد."
        )

    report = get_object_or_404(
        AnnualMonitoringReport.objects.select_related('decision__application__institution'),
        pk=report_pk,
    )
    app = report.decision.application

    if request.method == 'POST':
        target_status = request.POST.get('report_decision', '').strip()
        feedback = request.POST.get('council_feedback_comments', '').strip()
        allowed_decisions = {
            AnnualMonitoringReport.ReviewStatus.SATISFACTORY,
            AnnualMonitoringReport.ReviewStatus.TRIGGER_SITE_AUDIT,
            AnnualMonitoringReport.ReviewStatus.ACTION_REQUIRED,
        }
        if target_status not in allowed_decisions:
            messages.error(request, "يرجى اختيار قرار صحيح لتقرير المتابعة السنوي.")
            return redirect('/decisions/chairman-hub/?section=5')

        with transaction.atomic():
            report.review_status = target_status
            report.council_feedback_comments = feedback or report.council_feedback_comments
            report.decided_at = timezone.now()
            report.save(update_fields=['review_status', 'council_feedback_comments', 'decided_at'])

            _log_sec_action(
                section_number=5,
                action_code='CHAIRMAN_ANNUAL_REPORT_DECIDED',
                title=f"قرار رئيس المجلس في تقرير المتابعة السنوي (السنة {report.year_number} — {app.institution.name}): {report.get_review_status_display()}",
                actor=request.user,
                application=app,
                target_role='UNIVERSITY',
                notes=feedback,
            )
            record_audit_log(
                user=request.user,
                action='COUNCIL_ANNUAL_REPORT_DECISION',
                target_model='AnnualMonitoringReport',
                target_id=report.pk,
                details=f"قرار رئيس المجلس في تقرير المتابعة السنوي ({report.reporting_period}) لـ ({app.institution.name}): {report.get_review_status_display()}. {feedback}",
                request=request,
            )

            recipients = _dedupe_users(
                get_university_decision_trio(app) + _get_secgen_users() + get_council_secretary_users()
            )
            for u in recipients:
                send_notification(
                    user=u,
                    title=f"قرار مجلس الاعتماد في تقرير المتابعة السنوي ({report.reporting_period}) — {app.institution.name}",
                    message=(
                        f"أصدر رئيس مجلس الاعتماد قراره بشأن تقرير المتابعة السنوي (السنة {report.year_number}): "
                        f"[{report.get_review_status_display()}]. {feedback}"
                    ),
                    url=f"/surveillance/manage/{report.decision.pk}/",
                )

        messages.success(request, f"تم إصدار قرار المجلس في تقرير المتابعة السنوي ({report.reporting_period}): {report.get_review_status_display()}.")

    return redirect('/decisions/chairman-hub/?section=5')


@login_required
def chairman_approve_policy(request, policy_pk):
    """القسم 4 (رئيس المجلس فقط): إقرار لائحة/سياسة بالمجلس ورفعها للمصادقة الوزارية."""
    if not _is_chairman_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إقرار اللوائح والسياسات بالمجلس مخصص حصراً لرئيس مجلس الاعتماد.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if policy.status in [
        CouncilPolicy.RatificationStatus.RATIFIED,
        CouncilPolicy.RatificationStatus.EFFECTIVE,
        CouncilPolicy.RatificationStatus.SUPERSEDED,
    ]:
        return HttpResponseForbidden("اللائحة مصادق عليها أو نافذة رسمياً ولا يمكن تعديل قرار المجلس بشأنها.")

    if request.method == 'POST':
        action = request.POST.get('policy_action', 'APPROVE').strip()
        notes = request.POST.get('notes', '').strip()
        with transaction.atomic():
            if action == 'APPROVE':
                policy.status = CouncilPolicy.RatificationStatus.PENDING_RATIFICATION
                policy.submission_date = timezone.now().date()
                if not policy.council_session_ref:
                    policy.council_session_ref = f"إقرار رئاسة المجلس بتاريخ {timezone.now().date()}"
                policy.save(update_fields=['status', 'submission_date', 'council_session_ref', 'updated_at'])
                msg_title = f"إقرار المجلس للسياسة/اللائحة ({policy.title}) ورفعها للمصادقة الوزارية"

                # تسجيل معاملة سيادية وإشعار معالي الوزير للمصادقة
                min_user = User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
                trx_ref = f"POL-REF-{timezone.now().year}-{policy.pk:04d}"
                SovereignTransaction.objects.get_or_create(
                    reference_number=trx_ref,
                    defaults={
                        'transaction_type': SovereignTransaction.TransactionType.POLICY_RATIFICATION,
                        'sender': request.user,
                        'recipient': min_user,
                        'sending_authority': "مجلس الاعتماد الأكاديمي - رئاسة المجلس",
                        'receiving_authority': "وزارة التعليم العالي والبحث العلمي - ديوان معالي الوزير",
                        'subject': f"إحالة ({policy.title}) للمصادقة الوزارية والنفاذ",
                        'description': f"وثيقة ({policy.get_policy_type_display()}) الإصدار ({policy.version_number}) — {policy.council_session_ref}",
                        'official_document': policy.document_file,
                        'status': SovereignTransaction.TransactionStatus.SUBMITTED,
                    },
                )
                for m_user in User.objects.filter(role=User.Roles.MINISTER, is_active=True):
                    send_notification(
                        user=m_user,
                        title=f"لائحة/سياسة مقرة من المجلس للمصادقة الوزارية: {policy.title}",
                        message=(
                            f"أقرّ مجلس الاعتماد الأكاديمي ({policy.get_policy_type_display()}): ({policy.title} v{policy.version_number}) "
                            f"وأحالها لمعاليكم للمصادقة الوزارية وإصدار القرار التنفيذي. {notes}"
                        ),
                        url="/decisions/minister/policies/",
                    )
            else:
                policy.status = CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS
                policy.save(update_fields=['status', 'updated_at'])
                msg_title = f"إعادة اللائحة ({policy.title}) بملاحظات من رئيس المجلس"

            _log_sec_action(
                section_number=7,
                action_code='CHAIRMAN_POLICY_DECISION',
                title=msg_title,
                actor=request.user,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=notes,
            )
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=msg_title,
                    message=f"أصدر رئيس المجلس توجيهه بشأن ({policy.title}): {policy.get_status_display()}. {notes}",
                    url="/accreditation/secretariat-hub/?section=7",
                )
        messages.success(request, f"تم تحديث موقف اللائحة ({policy.title}) إلى: {policy.get_status_display()}.")

    return redirect('/decisions/chairman-hub/?section=4')


# ==============================================================================
# 2. بوابة عضو مجلس الإدارة (BOARD_MEMBER / COUNCIL_VICE_CHAIRMAN — 4 أقسام)
# ==============================================================================

@login_required
def board_member_hub_dashboard(request):
    """
    بوابة عضو مجلس الإدارة (4 أقسام) — معزولة تماماً عن صلاحيات رئيس المجلس.
    محصورة بأعضاء مجلس الإدارة ونائب الرئيس (أو مدير النظام).
    """
    if not _is_board_member_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة عضو مجلس الإدارة (4 أقسام) مخصصة حصراً لأعضاء مجلس إدارة الاعتماد."
        )

    user = request.user
    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # 1. القسم الأول: دعوات الجلسات وتأكيد الحضور (مقصورة حصراً على الجلسات التي دُعي إليها العضو)
    my_attendances = CouncilMeetingAttendance.objects.filter(
        member=user
    ).select_related('meeting').prefetch_related(
        'meeting__docketed_dossiers__application__institution',
        'meeting__agenda_items',
    ).order_by('-meeting__created_at')

    pending_invitations_count = my_attendances.filter(
        status=CouncilMeetingAttendance.RSVPStatus.INVITED,
        meeting__status__in=[
            CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
            CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
        ]
    ).count()

    invited_meeting_ids = list(my_attendances.values_list('meeting_id', flat=True))

    # 2. القسم الثاني: قاعة التصويت السري المشفر (الجلسات المنعقدة حالياً فقط!)
    open_ballots_qs = CouncilBallot.objects.filter(
        meeting_id__in=invited_meeting_ids,
        meeting__status=CouncilMeeting.MeetingStatus.IN_SESSION,
        status=CouncilBallot.BallotStatus.OPEN,
    ).select_related('meeting', 'agenda_item', 'application__institution', 'application__program')

    my_ballots = []
    unvoted_count = 0
    for b in open_ballots_qs:
        att = my_attendances.filter(meeting=b.meeting).first()
        eligible = bool(att and att.is_eligible_voter())
        conflicted = b.is_member_conflicted(user)
        has_voted = CouncilBallotVoterRecord.objects.filter(ballot=b, voter=user).exists()
        if eligible and not conflicted and not has_voted:
            unvoted_count += 1
        my_ballots.append({
            'ballot': b,
            'eligible': eligible,
            'conflicted': conflicted,
            'has_voted': has_voted,
        })

    # 3. القسم الثالث: مكتبة دراسة ملفات التقييم الجامعة وطلبات الافتتاح وخطط التحسين وتقارير المتابعة واللوائح
    from apps.institutions.models import OpeningRequest
    study_dossiers = CouncilEvaluationDossier.objects.filter(
        docketed_meeting_id__in=invited_meeting_ids
    ).select_related('application__institution', 'application__program', 'docketed_meeting').order_by('-updated_at')
    study_openings = OpeningRequest.objects.filter(
        docketed_meeting_id__in=invited_meeting_ids
    ).select_related('institution', 'target_college', 'docketed_meeting').order_by('-updated_at')
    study_grievances = RegistryGrievanceAppeal.objects.filter(
        docketed_meeting_id__in=invited_meeting_ids
    ).select_related('institution', 'docketed_meeting', 'committee').order_by('-updated_at')
    study_improvement_plans = ContinuousImprovementPlan.objects.filter(
        status__in=[
            ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL,
            ContinuousImprovementPlan.PlanStatus.TECHNICALLY_REVIEWED,
            ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
            ContinuousImprovementPlan.PlanStatus.FOLLOWUP_REQUIRED,
        ]
    ).select_related('decision__application__institution').order_by('-submission_date')[:20]
    study_annual_reports = AnnualMonitoringReport.objects.filter(
        review_status__in=[
            AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL,
            AnnualMonitoringReport.ReviewStatus.TECHNICALLY_ACCEPTED,
            AnnualMonitoringReport.ReviewStatus.SATISFACTORY,
            AnnualMonitoringReport.ReviewStatus.TRIGGER_SITE_AUDIT,
        ]
    ).select_related('decision__application__institution').order_by('-submission_date')[:20]
    study_policies = CouncilPolicy.objects.order_by('-updated_at')[:15]

    # تكليفات عضو المجلس في لجان التظلم (المرحلة الثالثة)
    my_grievance_committees = GrievanceCommitteeMember.objects.filter(
        user=user
    ).select_related(
        'committee__grievance__institution',
        'committee__chairperson',
    ).order_by('-committee__formed_at')
    pending_coi_count = my_grievance_committees.filter(coi_signed=False).count()

    # 4. القسم الرابع: سجل حضوري ومشاركاتي والقرارات الصادرة
    my_votes_count = CouncilBallotVoterRecord.objects.filter(voter=user).count()
    my_meetings_decisions = AccreditationDecision.objects.filter(
        meeting_id__in=invited_meeting_ids
    ).select_related('application__institution', 'meeting', 'certificate').order_by('-decision_date')[:30]

    sections_meta = [
        {'num': 1, 'title': '1. دعوات الجلسات وتأكيد الحضور (النصاب)', 'icon': 'fa-envelope-open-text', 'badge': pending_invitations_count, 'total': my_attendances.count()},
        {'num': 2, 'title': '2. قاعة التصويت السري المشفر (الجلسات المنعقدة)', 'icon': 'fa-check-to-slot', 'badge': unvoted_count, 'total': len(my_ballots)},
        {'num': 3, 'title': '3. مكتبة دراسة الملفات ولجان التظلم والتحسين', 'icon': 'fa-book-open', 'badge': pending_coi_count, 'total': study_dossiers.count() + study_openings.count() + my_grievance_committees.count() + study_improvement_plans.count()},
        {'num': 4, 'title': '4. سجل حضوري ومشاركاتي والقرارات الصادرة', 'icon': 'fa-clock-rotate-left', 'badge': 0, 'total': my_meetings_decisions.count()},
    ]

    tiered_vote_choices = [
        ('GOLD', 'تصويت ذهبي (اعتماد بالدرجة الذهبية)'),
        ('SILVER', 'تصويت فضي (اعتماد بالدرجة الفضية)'),
        ('BRONZE', 'تصويت برونزي (اعتماد بالدرجة البرونزية)'),
        ('GOOD', 'تصويت جيد (اعتماد بدرجة جيد)'),
        ('DENIED', 'لا يوافق / رفض منح الاعتماد'),
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': pending_invitations_count + unvoted_count + pending_coi_count,
        'my_attendances': my_attendances,
        'my_ballots': my_ballots,
        'vote_choices': CouncilSecretVote.VoteChoice.choices,
        'tiered_vote_choices': tiered_vote_choices,
        'study_dossiers': study_dossiers,
        'study_openings': study_openings,
        'study_grievances': study_grievances,
        'my_grievance_committees': my_grievance_committees,
        'study_improvement_plans': study_improvement_plans,
        'study_annual_reports': study_annual_reports,
        'study_policies': study_policies,
        'my_votes_count': my_votes_count,
        'my_meetings_decisions': my_meetings_decisions,
    }
    return render(request, 'dashboard/roles/board_member_hub.html', context)
