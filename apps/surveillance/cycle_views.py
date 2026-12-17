"""
Phase 10: Unified 6-Stage Continuous Improvement & Surveillance Cycle Views.

Enforces strict RBAC per user's confirmed specifications:
  - A1: Stage 1 auto-activated on Chairman signing AccreditationDecision (+ Secretariat can manage gaps/schedule).
  - A2: Secretariat actions strictly restricted to COUNCIL_SECRETARY_GENERAL, COUNCIL_SECRETARY, DG_ACCREDITATION (+ ADMIN/superuser).
  - A3: Stage 6 Final Board Decision strictly requires docketing in a formal CouncilMeeting AND closing/tallying a SECRET CouncilBallot before Chairman can issue the final decision (403 Forbidden otherwise).
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.models import ApplicationStatus
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationExternalNotice,
    CertificateRevocationRecord,
    CouncilAgendaItem,
    CouncilBallot,
    CouncilMeeting,
    CouncilMeetingAttendance,
    SovereignTransaction,
)
from apps.decisions.phase3_views import (
    _dedupe_users,
    get_chairman_users,
    get_university_decision_trio,
)
from apps.surveillance.cycle_service import (
    SURVEILLANCE_SECRETARIAT_ROLES,
    auto_activate_improvement_cycle,
    get_surveillance_secretariat_users,
)
from apps.surveillance.models import (
    ImprovementProgressReport,
    ImprovementSurveillanceCycle,
    SurveillanceClosureReport,
    SurveillanceGapItem,
    SurveillanceVisit,
)


# ------------------------------------------------------------------------------
# Strict RBAC Helpers
# ------------------------------------------------------------------------------

UNIVERSITY_ROLES = (
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_DEAN,
    User.Roles.COLLEGE_QUALITY_OFFICER,
)


def _is_surveillance_secretariat(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in SURVEILLANCE_SECRETARIAT_ROLES))


def _is_chairman(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.COUNCIL_CHAIRMAN))


def _is_board_or_chairman(user):
    return bool(
        user and user.is_authenticated and (
            user.is_superuser or user.role in [
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.BOARD_MEMBER,
                User.Roles.ADMIN,
            ]
        )
    )


def _is_cycle_university_user(user, cycle):
    if not user or not user.is_authenticated:
        return False
    if user.role in UNIVERSITY_ROLES:
        return user.institution_id == cycle.decision.application.institution_id
    return False


def _is_assigned_site_auditor(user, cycle):
    if not user or not user.is_authenticated or not cycle.site_visit_id:
        return False
    return cycle.site_visit.auditors.filter(pk=user.pk).exists()


def _can_view_cycle(user, cycle):
    return (
        _is_surveillance_secretariat(user)
        or _is_board_or_chairman(user)
        or _is_cycle_university_user(user, cycle)
        or _is_assigned_site_auditor(user, cycle)
        or user.role in [User.Roles.MINISTER, User.Roles.PRIME_MINISTER]
    )


def _get_active_ministers():
    return list(
        User.objects.filter(
            role=User.Roles.MINISTER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


# ==============================================================================
# MASTER 6-STAGE WORKSPACE VIEW
# ==============================================================================

@login_required
def cycle_detail(request, decision_pk):
    """
    Unified 6-Stage Continuous Improvement & Surveillance Cycle Workspace.
    Displays stage progress bar (1 -> 6) and strictly role-gated action panels
    for University, Authorized Secretariat (A2), Assigned Field Evaluator, and Board/Chairman (A3).
    """
    decision = get_object_or_404(
        AccreditationDecision.objects.select_related(
            'application__institution',
            'application__program',
            'meeting',
            'certificate',
        ),
        pk=decision_pk,
    )
    cycle = getattr(decision, 'surveillance_cycle', None)
    if not cycle:
        cycle = auto_activate_improvement_cycle(decision, actor=request.user, request=request, notify=False)
        if not cycle:
            messages.error(request, "لا يمكن فتح دورة تحسين لقرار اعتماد مرفوض أو مؤجل.")
            return redirect('surveillance:dashboard')

    if not _can_view_cycle(request.user, cycle):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على ملف دورة التحسين والمتابعة لهذه المؤسسة.")

    gap_items = list(cycle.gap_items.all().order_by('order_index', 'id'))
    progress_reports = list(cycle.progress_reports.select_related('submitted_by').all())
    closure_report = getattr(cycle, 'closure_report', None)
    site_visit = cycle.site_visit

    available_auditors = User.objects.filter(
        role__in=[User.Roles.EXTERNAL_REVIEWER, User.Roles.SURVEILLANCE_AUDITOR],
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).order_by('first_name', 'username')

    eligible_board_members = User.objects.filter(
        role__in=[
            User.Roles.BOARD_MEMBER,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.COUNCIL_CHAIRMAN,
        ],
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).order_by('role', 'first_name')

    is_secretariat = _is_surveillance_secretariat(request.user)
    is_university = _is_cycle_university_user(request.user, cycle)
    is_auditor = _is_assigned_site_auditor(request.user, cycle)
    is_chairman = _is_chairman(request.user)

    stages_meta = [
        {'num': 1, 'title': 'فتح الملف والفجوات', 'actor': 'الأمانة العامة'},
        {'num': 2, 'title': 'خطة التحسين والتنفيذ والشواهد', 'actor': 'الجامعة'},
        {'num': 3, 'title': 'المراجعة المكتبية (مسار أ/ب)', 'actor': 'الأمانة العامة'},
        {'num': 4, 'title': 'زيارة التحقق الميدانية', 'actor': 'فريق التحقق'},
        {'num': 5, 'title': 'التحليل المقارن وتقرير الإغلاق', 'actor': 'الأمانة العامة'},
        {'num': 6, 'title': 'جلسة التصويت والقرار النهائي', 'actor': 'مجلس الإدارة'},
    ]

    return render(request, 'surveillance/cycle_detail.html', {
        'decision': decision,
        'app': decision.application,
        'cert': getattr(decision, 'certificate', None),
        'cycle': cycle,
        'gap_items': gap_items,
        'progress_reports': progress_reports,
        'closure_report': closure_report,
        'site_visit': site_visit,
        'available_auditors': available_auditors,
        'eligible_board_members': eligible_board_members,
        'stages_meta': stages_meta,
        'is_secretariat': is_secretariat,
        'is_university': is_university,
        'is_auditor': is_auditor,
        'is_chairman': is_chairman,
        'priority_choices': SurveillanceGapItem.Priority.choices,
        'closure_choices': SurveillanceGapItem.ClosureStatus.choices,
        'outcome_choices': ImprovementSurveillanceCycle.FinalOutcome.choices,
        'compliance_choices': SurveillanceVisit.ComplianceStatus.choices,
    })


# ==============================================================================
# STAGE 1: SECRETARIAT MANAGES GAPS & SCHEDULE (A2)
# ==============================================================================

@login_required
def cycle_add_gap(request, cycle_pk):
    """
    Stage 1: Authorized Secretariat (COUNCIL_SECRETARY_GENERAL / COUNCIL_SECRETARY / DG_ACCREDITATION)
    adds gap/recommendation items or updates deadlines & notifies the University.
    """
    if not _is_surveillance_secretariat(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إدارة فجوات وجدول دورة التحسين مخصصة للأمانة العامة "
            "(أمين عام المجلس، سكرتارية الأمانة، ومدير عام الاعتماد والتراخيص)."
        )

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )

    if request.method == 'POST':
        gap_desc = request.POST.get('gap_description', '').strip()
        std_ref = request.POST.get('standard_reference', '').strip()
        priority = request.POST.get('priority', SurveillanceGapItem.Priority.HIGH).strip()
        plan_due = request.POST.get('plan_due_date', '').strip()
        freq = request.POST.get('reporting_frequency_months', '').strip()
        directives = request.POST.get('opening_directives', '').strip()

        with transaction.atomic():
            updated_fields = []
            if plan_due:
                cycle.plan_due_date = plan_due
                updated_fields.append('plan_due_date')
            if freq and freq.isdigit() and int(freq) in [3, 6, 12]:
                cycle.reporting_frequency_months = int(freq)
                updated_fields.append('reporting_frequency_months')
            if directives:
                cycle.opening_directives = directives
                updated_fields.append('opening_directives')
            if updated_fields:
                cycle.save(update_fields=updated_fields + ['updated_at'])

            if gap_desc:
                next_idx = cycle.gap_items.count() + 1
                SurveillanceGapItem.objects.create(
                    cycle=cycle,
                    order_index=next_idx,
                    standard_reference=std_ref or f"فجوة/توصية #{next_idx}",
                    gap_description=gap_desc,
                    priority=priority if priority in dict(SurveillanceGapItem.Priority.choices) else SurveillanceGapItem.Priority.HIGH,
                )

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE1_UPDATED',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"تحديث قائمة الفجوات والجدول الزمني في ملف التحسين ({cycle.cycle_number}).",
                request=request,
            )

            for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                send_notification(
                    user=u,
                    title=f"تحديث قائمة الفجوات وجدول التحسين ({cycle.cycle_number})",
                    message=(
                        f"حدّثت الأمانة العامة قائمة الفجوات والتوصيات أو الجدول الزمني لملف التحسين ({cycle.cycle_number}) "
                        f"الخاص بقرار الاعتماد ({cycle.decision.decree_number})."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, "تم تحديث فجوات وتوصيات وجدول ملف التحسين وإشعار الجامعة بنجاح.")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 2 (A): UNIVERSITY SUBMITS ACTION PLAN -> SECRETARIAT APPROVES
# ==============================================================================

@login_required
def cycle_submit_action_plan(request, cycle_pk):
    """
    Stage 2 (Part A): University submits the structured Action Plan mapping each gap
    to a corrective action, responsible unit, KPI, and target date.
    """
    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )
    if not (_is_cycle_university_user(request.user, cycle) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: تقديم خطة التحسين التنفيذية مخصص للمؤسسة التعليمية المعنية فقط.")

    if cycle.current_stage not in [
        ImprovementSurveillanceCycle.Stage.STAGE_1_OPENED,
        ImprovementSurveillanceCycle.Stage.STAGE_2_PLANNING,
    ]:
        messages.warning(request, "لا يمكن تعديل الخطة التنفيذية في المرحلة الحالية.")
        return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

    if request.method == 'POST':
        with transaction.atomic():
            for gap in cycle.gap_items.all():
                action_txt = request.POST.get(f'action_{gap.pk}', '').strip()
                unit_txt = request.POST.get(f'unit_{gap.pk}', '').strip()
                kpi_txt = request.POST.get(f'kpi_{gap.pk}', '').strip()
                due_txt = request.POST.get(f'due_{gap.pk}', '').strip()
                if action_txt:
                    gap.proposed_corrective_action = action_txt
                if unit_txt:
                    gap.responsible_unit = unit_txt
                if kpi_txt:
                    gap.target_kpi = kpi_txt
                if due_txt:
                    gap.target_completion_date = due_txt
                gap.save()

            cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_2_PLAN_REVIEW
            cycle.save(update_fields=['current_stage', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE2A_PLAN_SUBMITTED',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"تسليم خطة التحسين التنفيذية من ({cycle.decision.application.institution.name}) للملف ({cycle.cycle_number}).",
                request=request,
            )

            for s in _dedupe_users(get_surveillance_secretariat_users()):
                send_notification(
                    user=s,
                    title=f"تم استلام خطة التحسين التنفيذية من جامعة ({cycle.decision.application.institution.name})",
                    message=(
                        f"رفعت مؤسسة ({cycle.decision.application.institution.name}) خطة التحسين التنفيذية "
                        f"لملف المتابعة ({cycle.cycle_number}) بانتظار موافقة الأمانة لبدء التنفيذ الميداني."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, "تم إرسال خطة التحسين التنفيذية بنجاح إلى الأمانة العامة للموافقة عليها.")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


@login_required
def cycle_approve_action_plan(request, cycle_pk):
    """
    Stage 2 (Part A Gate): Authorized Secretariat (A2) approves the University's Action Plan
    (advancing to STAGE_2_EXECUTION) OR returns it for modifications (STAGE_2_PLANNING).
    """
    if not _is_surveillance_secretariat(request.user):
        return HttpResponseForbidden("غير مصرح لك: اعتماد خطة التحسين التنفيذية مخصص للأمانة العامة المخوّلة.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )

    if request.method == 'POST':
        decision_action = request.POST.get('plan_action', 'approve').strip()
        notes = request.POST.get('plan_approval_notes', '').strip()

        with transaction.atomic():
            cycle.plan_approved_by = request.user
            cycle.plan_approved_at = timezone.now()
            cycle.plan_approval_notes = notes

            if decision_action == 'approve':
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION
                notif_title = f"موافقة الأمانة على خطة التحسين التنفيذية ({cycle.cycle_number})"
                notif_msg = (
                    f"وافقت الأمانة العامة على خطة التحسين التنفيذية لجامعة ({cycle.decision.application.institution.name}). "
                    f"يرجى البدء بالتنفيذ الميداني ورفع تقرير التحسين الدوري والشواهد الدالة على إغلاق الفجوات."
                )
                msg_ok = "تمت الموافقة على خطة التحسين التنفيذية وفتح مرحلة التنفيذ ورفع التقارير الدورية للجامعة."
            else:
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_2_PLANNING
                notif_title = f"ملاحظات على خطة التحسين التنفيذية — مطلوب التعديل ({cycle.cycle_number})"
                notif_msg = f"أعادت الأمانة العامة خطة التحسين التنفيذية للتعديل قبل اعتمادها. الملاحظات: {notes or 'يرجى استكمال الإجراءات والمؤشرات.'}"
                msg_ok = "تمت إعادة خطة التحسين التنفيذية إلى الجامعة مع الملاحظات للتعديل."

            cycle.save(update_fields=['current_stage', 'plan_approved_by', 'plan_approved_at', 'plan_approval_notes', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE2A_PLAN_APPROVED' if decision_action == 'approve' else 'SURVEILLANCE_STAGE2A_PLAN_RETURNED',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"قرار الأمانة على خطة التحسين ({cycle.cycle_number}): {decision_action}.",
                request=request,
            )

            for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                send_notification(
                    user=u,
                    title=notif_title,
                    message=notif_msg,
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, msg_ok)

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 2 (B): UNIVERSITY SUBMITS PERIODIC PROGRESS REPORT + NEW EVIDENCES
# ==============================================================================

@login_required
def cycle_submit_progress_report(request, cycle_pk):
    """
    Stage 2 (Part B): University submits Periodic Improvement Progress Report + new evidences
    closing each gap -> advances cycle to STAGE_3_DESK_REVIEW and notifies Authorized Secretariat.
    """
    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )
    if not (_is_cycle_university_user(request.user, cycle) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: رفع تقرير التحسين الدوري والشواهد مخصص للمؤسسة التعليمية المعنية.")

    if cycle.current_stage not in [
        ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION,
        ImprovementSurveillanceCycle.Stage.STAGE_3_NEEDS_REVISION,
    ]:
        messages.warning(request, "لا يمكن رفع تقرير التحسين الدوري إلا بعد موافقة الأمانة على الخطة التنفيذية أو عند طلب الاستكمال.")
        return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

    if request.method == 'POST':
        period = request.POST.get('reporting_period', '').strip() or f"الدورة الدورية {timezone.now().year}"
        summary = request.POST.get('executive_summary', '').strip()
        achievements = request.POST.get('key_achievements', '').strip()
        challenges = request.POST.get('challenges_notes', '').strip()
        attachment = request.FILES.get('attachment')

        if not summary:
            messages.error(request, "يرجى كتابة ملخص الإنجاز المحرز في إغلاق الفجوات.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        with transaction.atomic():
            for gap in cycle.gap_items.all():
                prog_txt = request.POST.get(f'progress_{gap.pk}', '').strip()
                ev_title = request.POST.get(f'ev_title_{gap.pk}', '').strip()
                pct_raw = request.POST.get(f'pct_{gap.pk}', '').strip()
                ev_file = request.FILES.get(f'ev_file_{gap.pk}')
                if prog_txt:
                    gap.university_progress_notes = prog_txt
                if ev_title:
                    gap.evidence_title = ev_title
                if pct_raw.isdigit():
                    gap.self_reported_percent = min(100, int(pct_raw))
                if ev_file:
                    gap.evidence_file = ev_file
                gap.save()

            next_num = cycle.progress_reports.count() + 1
            report = ImprovementProgressReport.objects.create(
                cycle=cycle,
                report_number=next_num,
                reporting_period=period,
                executive_summary=summary,
                key_achievements=achievements,
                challenges_notes=challenges,
                attachment=attachment,
                submitted_by=request.user,
                desk_status=ImprovementProgressReport.DeskStatus.SUBMITTED,
            )

            cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_3_DESK_REVIEW
            cycle.save(update_fields=['current_stage', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE2B_PROGRESS_SUBMITTED',
                target_model='ImprovementProgressReport',
                target_id=report.pk,
                details=f"رفع تقرير التحسين الدوري #{next_num} والشواهد للملف ({cycle.cycle_number}).",
                request=request,
            )

            for s in _dedupe_users(get_surveillance_secretariat_users()):
                send_notification(
                    user=s,
                    title=f"تم استلام تقرير التحسين الدوري من جامعة ({cycle.decision.application.institution.name})",
                    message=(
                        f"رفعت جامعة ({cycle.decision.application.institution.name}) تقرير التحسين الدوري رقم ({next_num}) "
                        f"مرفقاً بالأدلة والشواهد الجديدة لإغلاق الفجوات في الملف ({cycle.cycle_number})."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, f"تم إرسال تقرير التحسين الدوري رقم ({next_num}) والشواهد بنجاح إلى الأمانة العامة للمراجعة المكتبية.")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 3: SECRETARIAT DESK REVIEW — TRACK A (RETURN) OR TRACK B (VISIT / DESK-ONLY)
# ==============================================================================

@login_required
def cycle_desk_review(request, cycle_pk):
    """
    Stage 3: Authorized Secretariat (A2) desk-reviews the University's Progress Report & Evidences:
      - TRACK_A_RETURN: Insufficient evidence -> returns to University with remedial notes & grace deadline.
      - TRACK_B_SITE_VISIT: Complete -> approves & transitions to Stage 4 (Surveillance Site Visit).
      - TRACK_B_DESK_ONLY: Complete -> approves & skips directly to Stage 5 (Comparative Analysis).
    """
    if not _is_surveillance_secretariat(request.user):
        return HttpResponseForbidden("غير مصرح لك: المراجعة المكتبية لتقارير التحسين مخصصة للأمانة العامة المخوّلة.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )
    latest_report = cycle.progress_reports.order_by('-submitted_at').first()

    if request.method == 'POST':
        track_choice = request.POST.get('desk_decision', '').strip()
        notes = request.POST.get('desk_review_notes', '').strip()
        grace_days_str = request.POST.get('grace_days', '15').strip()

        if track_choice not in ['TRACK_A_RETURN', 'TRACK_B_SITE_VISIT', 'TRACK_B_DESK_ONLY']:
            messages.error(request, "يرجى اختيار مسار المراجعة المكتبية بشكل صحيح.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        with transaction.atomic():
            cycle.desk_reviewed_by = request.user
            cycle.desk_reviewed_at = timezone.now()
            cycle.desk_review_notes = notes

            if track_choice == 'TRACK_A_RETURN':
                grace_days = int(grace_days_str) if grace_days_str.isdigit() else 15
                cycle.revision_grace_deadline = timezone.now().date() + timedelta(days=max(1, grace_days))
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_3_NEEDS_REVISION
                if latest_report:
                    latest_report.desk_status = ImprovementProgressReport.DeskStatus.RETURNED_FOR_EVIDENCE
                    latest_report.secretariat_notes = notes
                    latest_report.save(update_fields=['desk_status', 'secretariat_notes'])

                for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                    send_notification(
                        user=u,
                        title=f"ملاحظات استدراكية على تقرير التحسين — مهلة إضافية ({cycle.cycle_number})",
                        message=(
                            f"أعادت لجنة المتابعة الفنية بالأمانة العامة تقرير التحسين الدوري لاستكمال الشواهد أو تصحيح الإجراءات "
                            f"خلال مهلة تنتهي في ({cycle.revision_grace_deadline}). الملاحظات: {notes or 'يرجى مراجعة التفاصيل.'}"
                        ),
                        url=f"/surveillance/cycle/{cycle.decision_id}/",
                    )
                feedback_msg = f"تم تنفيذ المسار (أ): إعادة التقرير للجامعة بملاحظات استدراكية ومهلة حتى {cycle.revision_grace_deadline}."

            elif track_choice == 'TRACK_B_SITE_VISIT':
                cycle.requires_site_visit = True
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_4_SITE_VISIT
                if latest_report:
                    latest_report.desk_status = ImprovementProgressReport.DeskStatus.APPROVED_FOR_SITE_VISIT
                    latest_report.secretariat_notes = notes
                    latest_report.save(update_fields=['desk_status', 'secretariat_notes'])

                for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                    send_notification(
                        user=u,
                        title=f"اعتماد تقرير التحسين مكتبياً وتقرير زيارة تحقق ميدانية ({cycle.cycle_number})",
                        message=(
                            f"اعتمدت الأمانة العامة تقرير التحسين مكتبياً، وتقرر تنفيذ زيارة تحقق ميدانية "
                            f"للتثبت من إغلاق الفجوات على أرض الواقع؛ سيتم إخطاركم بموعد وجدول الزيارة قريباً."
                        ),
                        url=f"/surveillance/cycle/{cycle.decision_id}/",
                    )
                feedback_msg = "تم تنفيذ المسار (ب): اعتماد التقرير مكتبياً والانتقال للمرحلة (4) لتكليف زيارة التحقق الميدانية."

            else:  # TRACK_B_DESK_ONLY
                cycle.requires_site_visit = False
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_5_COMPARATIVE_ANALYSIS
                if latest_report:
                    latest_report.desk_status = ImprovementProgressReport.DeskStatus.APPROVED_DESK_ONLY
                    latest_report.secretariat_notes = notes
                    latest_report.save(update_fields=['desk_status', 'secretariat_notes'])

                for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                    send_notification(
                        user=u,
                        title=f"اعتماد تقرير التحسين مكتبياً والاكتفاء بالفحص المكتبي ({cycle.cycle_number})",
                        message=(
                            f"اعتمدت الأمانة العامة تقرير التحسين والشواهد مكتبياً والاكتفاء بالفحص المكتبي دون الحاجة لزيارة ميدانية، "
                            f"وانتقل الملف للمرحلة (5) لإعداد التحليل المقارن ورفعه لمجلس الإدارة."
                        ),
                        url=f"/surveillance/cycle/{cycle.decision_id}/",
                    )
                feedback_msg = "تم تنفيذ المسار (ب): اعتماد التقرير والاكتفاء بالفحص المكتبي والانتقال مباشرة للمرحلة (5)."

            cycle.save()

            record_audit_log(
                user=request.user,
                action=f'SURVEILLANCE_STAGE3_{track_choice}',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"نتيجة المراجعة المكتبية للملف ({cycle.cycle_number}): {track_choice}.",
                request=request,
            )

        messages.success(request, feedback_msg)

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 4: SURVEILLANCE SITE VISIT (ASSIGNMENT + FIELD VERIFICATION REPORT)
# ==============================================================================

@login_required
def cycle_assign_site_visit(request, cycle_pk):
    """
    Stage 4 (Assignment): Authorized Secretariat (A2) assigns a small review/audit team
    for a Surveillance Site Visit and notifies BOTH the assigned evaluator(s) AND the University.
    """
    if not _is_surveillance_secretariat(request.user):
        return HttpResponseForbidden("غير مصرح لك: تكليف فريق زيارة التحقق الميدانية مخصص للأمانة العامة المخوّلة.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution'),
        pk=cycle_pk,
    )

    if request.method == 'POST':
        visit_date = request.POST.get('visit_date', '').strip()
        scope = request.POST.get('scope_and_deliverables', '').strip()
        auditor_ids = request.POST.getlist('auditor_ids')

        if not visit_date or not auditor_ids:
            messages.error(request, "يرجى تحديد تاريخ زيارة التحقق واختيار مُقيّم واحد على الأقل.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        auditors = list(
            User.objects.filter(
                pk__in=auditor_ids,
                role__in=[User.Roles.EXTERNAL_REVIEWER, User.Roles.SURVEILLANCE_AUDITOR],
                is_active=True,
            )
        )
        if not auditors:
            messages.error(request, "لم يتم العثور على مُقيّمين مؤهلين ضمن الاختيار.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        visit_reason = (
            SurveillanceVisit.VisitReason.CONDITIONAL_FOLLOWUP
            if cycle.decision.decision_type == AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION
            else SurveillanceVisit.VisitReason.ROUTINE
        )

        with transaction.atomic():
            visit = SurveillanceVisit.objects.create(
                decision=cycle.decision,
                visit_type=visit_reason,
                status=SurveillanceVisit.VisitStatus.ASSIGNED,
                visit_date=visit_date,
                scope_and_deliverables=scope or f"التحقق الميداني من إغلاق الفجوات المسجلة في ملف التحسين ({cycle.cycle_number}).",
                assigned_by=request.user,
                field_audit_report='',
                recommendations_to_council='',
            )
            visit.auditors.set(auditors)

            cycle.site_visit = visit
            cycle.requires_site_visit = True
            cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_4_SITE_VISIT
            cycle.save(update_fields=['site_visit', 'requires_site_visit', 'current_stage', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE4_VISIT_ASSIGNED',
                target_model='SurveillanceVisit',
                target_id=visit.pk,
                details=f"تكليف زيارة تحقق ميدانية بتاريخ ({visit_date}) للملف ({cycle.cycle_number}).",
                request=request,
            )

            # Notification 1: Assigned Evaluator(s)
            for aud in auditors:
                send_notification(
                    user=aud,
                    title=f"تكليف بمهمة زيارة تحقق ميدانية ({cycle.cycle_number}) — {cycle.decision.application.institution.name}",
                    message=(
                        f"كلّفتك الأمانة العامة بزيارة تحقق ميدانية لـ ({cycle.decision.application.institution.name}) "
                        f"بتاريخ ({visit_date}) للتحقق من إغلاق الفجوات المرفقة وتقرير التحسين المقدم من الجامعة."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

            # Notification 2: University
            for u in _dedupe_users(get_university_decision_trio(cycle.decision.application)):
                send_notification(
                    user=u,
                    title=f"إخطار بموعد زيارة التحقق الميدانية وجدولها ({cycle.cycle_number})",
                    message=(
                        f"تقرر تنفيذ زيارة التحقق الميدانية لمؤسسة ({cycle.decision.application.institution.name}) "
                        f"بتاريخ ({visit_date}). النطاق والجدول: {visit.scope_and_deliverables}"
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, f"تم تكليف فريق زيارة التحقق الميدانية بتاريخ ({visit_date}) وإرسال الإشعارات للمُقيّم والجامعة بنجاح.")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


@login_required
def cycle_submit_site_visit_report(request, cycle_pk):
    """
    Stage 4 (Submission): Assigned Field Evaluator/Auditor submits the Surveillance Visit Report
    with per-gap field verification notes -> advances cycle to Stage 5 & notifies Authorized Secretariat.
    """
    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution', 'site_visit'),
        pk=cycle_pk,
    )
    visit = cycle.site_visit
    if not visit:
        messages.error(request, "لا توجد زيارة تحقق ميدانية مكلفة لهذا الملف بعد.")
        return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

    if not (_is_assigned_site_auditor(request.user, cycle) or request.user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك: رفع تقرير التحقق الميداني مخصص حصراً للمُقيّم المكلف بالزيارة.")

    if request.method == 'POST':
        coi_agreed = request.POST.get('coi_declared') == '1' or visit.coi_declared_by.filter(pk=request.user.pk).exists()
        if not coi_agreed:
            messages.error(request, "يجب توقيع إقرار الحيادية وعدم تضارب المصالح (COI) قبل رفع تقرير التحقق الميداني.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        field_report = request.POST.get('field_audit_report', '').strip()
        verified_progress = request.POST.get('findings_verified_progress', '').strip()
        remaining_gaps = request.POST.get('remaining_gaps', '').strip()
        compliance_result = request.POST.get('compliance_result', SurveillanceVisit.ComplianceStatus.MAINTAINED).strip()
        recommendations = request.POST.get('recommendations_to_council', '').strip()

        if not field_report:
            messages.error(request, "يرجى كتابة نص تقرير التحقق الميداني.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        with transaction.atomic():
            visit.coi_declared_by.add(request.user)
            visit.field_audit_report = field_report
            visit.findings_verified_progress = verified_progress
            visit.remaining_gaps = remaining_gaps
            visit.compliance_result = (
                compliance_result
                if compliance_result in dict(SurveillanceVisit.ComplianceStatus.choices)
                else SurveillanceVisit.ComplianceStatus.MAINTAINED
            )
            visit.recommendations_to_council = recommendations or field_report
            visit.status = SurveillanceVisit.VisitStatus.REPORT_SUBMITTED
            visit.save()

            for gap in cycle.gap_items.all():
                fv_note = request.POST.get(f'field_note_{gap.pk}', '').strip()
                if fv_note:
                    gap.field_verification_notes = fv_note
                    gap.save(update_fields=['field_verification_notes', 'updated_at'])

            cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_5_COMPARATIVE_ANALYSIS
            cycle.save(update_fields=['current_stage', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE4_VISIT_REPORT_SUBMITTED',
                target_model='SurveillanceVisit',
                target_id=visit.pk,
                details=f"رفع تقرير التحقق الميداني للملف ({cycle.cycle_number}) والانتقال للمرحلة (5).",
                request=request,
            )

            for s in _dedupe_users(get_surveillance_secretariat_users()):
                send_notification(
                    user=s,
                    title=f"اكتمال زيارة التحقق الميدانية واستلام التقرير ({cycle.cycle_number})",
                    message=(
                        f"أنهى المُقيّم المكلف زيارة التحقق الميدانية لجامعة ({cycle.decision.application.institution.name}) "
                        f"ورفع تقرير التحقق الميداني. الملف جاهز الآن للمرحلة (5) لإعداد التحليل المقارن."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(request, "تم رفع تقرير التحقق الميداني بنجاح وإشعار الأمانة العامة لإعداد التحليل المقارن.")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 5: SECRETARIAT COMPARATIVE ANALYSIS & CLOSURE REPORT -> COUNCIL BOARD
# ==============================================================================

@login_required
def cycle_submit_closure_report(request, cycle_pk):
    """
    Stage 5: Authorized Secretariat (A2) merges University periodic reports + Site Visit report,
    scores EVERY gap (CLOSED_FULLY / CLOSED_PARTIALLY / NOT_CLOSED), computes closure percentage,
    creates SurveillanceClosureReport, and elevates the file to Council Board (Stage 6).
    """
    if not _is_surveillance_secretariat(request.user):
        return HttpResponseForbidden("غير مصرح لك: إعداد تقرير تقييم مستوى التحسين ورفعه لمجلس الإدارة مخصص للأمانة العامة المخوّلة.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution', 'site_visit'),
        pk=cycle_pk,
    )

    if request.method == 'POST':
        summary = request.POST.get('comparative_analysis_summary', '').strip()
        visit_notes = request.POST.get('site_visit_integration_notes', '').strip()
        recommendation = request.POST.get('secretariat_recommendation', '').strip()
        justification = request.POST.get('recommendation_justification', '').strip()

        if recommendation not in dict(ImprovementSurveillanceCycle.FinalOutcome.choices):
            messages.error(request, "يرجى اختيار توصية الأمانة العامة لمجلس الإدارة.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        with transaction.atomic():
            full_c = part_c = not_c = 0
            gaps = list(cycle.gap_items.all())
            for gap in gaps:
                st = request.POST.get(f'closure_{gap.pk}', '').strip()
                eval_note = request.POST.get(f'sec_note_{gap.pk}', '').strip()
                if st in dict(SurveillanceGapItem.ClosureStatus.choices):
                    gap.closure_status = st
                if eval_note:
                    gap.secretariat_evaluation_notes = eval_note
                gap.save(update_fields=['closure_status', 'secretariat_evaluation_notes', 'updated_at'])

                if gap.closure_status == SurveillanceGapItem.ClosureStatus.CLOSED_FULLY:
                    full_c += 1
                elif gap.closure_status == SurveillanceGapItem.ClosureStatus.CLOSED_PARTIALLY:
                    part_c += 1
                else:
                    not_c += 1

            total_g = len(gaps)
            pct = Decimal(str(round(((full_c * 100.0) + (part_c * 50.0)) / total_g, 2))) if total_g else Decimal('100.00')

            report_code = f"SURV-CL-{timezone.now().year}-{cycle.pk:04d}"
            closure_rep, _ = SurveillanceClosureReport.objects.update_or_create(
                cycle=cycle,
                defaults={
                    'report_code': report_code,
                    'overall_closure_percent': pct,
                    'fully_closed_count': full_c,
                    'partially_closed_count': part_c,
                    'not_closed_count': not_c,
                    'comparative_analysis_summary': summary or f"تم دمج تقارير الجامعة الدورية مع نتائج التحقق، وبلغت نسبة الإغلاق الإجمالية ({pct}%).",
                    'site_visit_integration_notes': visit_notes,
                    'secretariat_recommendation': recommendation,
                    'recommendation_justification': justification or "بناءً على نتائج التحليل المقارن لإغلاق الفجوات.",
                    'prepared_by': request.user,
                    'elevated_to_board_at': timezone.now(),
                },
            )

            cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING
            cycle.save(update_fields=['current_stage', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE5_ELEVATED_TO_BOARD',
                target_model='SurveillanceClosureReport',
                target_id=closure_rep.pk,
                details=f"رفع ملف المتابعة والتحسين ({cycle.cycle_number}) بنسبة إغلاق ({pct}%) وتوصية ({recommendation}) لمجلس الإدارة.",
                request=request,
            )

            # Notify Council Chairman (Board Leadership)
            for chair in get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"ملف متابعة وتحسين جاهز للبت النهائي - جامعة ({cycle.decision.application.institution.name})",
                    message=(
                        f"رفعت الأمانة العامة تقرير تقييم مستوى التحسين وإغلاق الفجوات ({report_code}) للملف ({cycle.cycle_number}) "
                        f"بنسبة إنجاز ({pct}%) — مغلق بالكامل: {full_c} | جزئياً: {part_c} | غير مغلق: {not_c}. "
                        f"مطلوب إدراجه في جلسة تصويت رسمية لمجلس الإدارة."
                    ),
                    url=f"/surveillance/cycle/{cycle.decision_id}/",
                )

        messages.success(
            request,
            f"تم إعداد تقرير مستوى التحسين ({report_code}) بنسبة إغلاق ({pct}%) ورفع الملف بنجاح إلى مجلس الإدارة للتصويت والبت النهائي."
        )

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


# ==============================================================================
# STAGE 6: MANDATORY BOARD MEETING & SECRET VOTING + FINAL DECISION EXECUTION (A3)
# ==============================================================================

@login_required
def cycle_docket_in_board_meeting(request, cycle_pk):
    """
    Stage 6 (Step 1 — Mandatory per A3):
    ONLY COUNCIL_CHAIRMAN creates a formal CouncilMeeting, adds a SURVEILLANCE_FOLLOWUP
    CouncilAgendaItem, opens a SECRET CouncilBallot, and invites Board Members to vote.
    """
    if not _is_chairman(request.user):
        return HttpResponseForbidden("غير مصرح لك: إدراج ملفات التحسين في جلسة تصويت لمجلس الإدارة مخصص حصراً لرئيس المجلس.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related('decision__application__institution', 'closure_report'),
        pk=cycle_pk,
    )
    if cycle.current_stage != ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING:
        messages.warning(request, "يجب استكمال المرحلة (5) ورفع تقرير مستوى التحسين من الأمانة قبل إدراج الملف في جلسة مجلس الإدارة.")
        return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

    if request.method == 'POST':
        meeting_date = request.POST.get('meeting_date', '').strip() or str(timezone.now().date())
        location = request.POST.get('location', '').strip() or "قاعة اجتماعات مجلس الاعتماد الأكاديمي"
        member_ids = request.POST.getlist('member_ids')

        with transaction.atomic():
            seq = CouncilMeeting.objects.count() + 1
            meeting_num = f"MEET-IMP-{timezone.now().year}-{seq:03d}"
            meeting = CouncilMeeting.objects.create(
                meeting_number=meeting_num,
                meeting_type=CouncilMeeting.MeetingType.EXTRAORDINARY,
                meeting_date=meeting_date,
                location=location,
                chairperson_name=request.user.get_full_name() or request.user.username,
                chairperson_user=request.user,
                use_dynamic_quorum=True,
                meeting_agenda=f"البت والتصويت على ملف التحسين والمتابعة ({cycle.cycle_number}) — {cycle.decision.application.institution.name}",
                status=CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
            )

            closure_rep = getattr(cycle, 'closure_report', None)
            rec_label = closure_rep.get_secretariat_recommendation_display() if closure_rep else "البت في نتائج التحسين"
            pct_val = closure_rep.overall_closure_percent if closure_rep else cycle.completion_percentage

            agenda_item = CouncilAgendaItem.objects.create(
                meeting=meeting,
                item_number="1",
                position=1,
                title=f"البت في ملف التحسين والمتابعة ({cycle.cycle_number}) — {cycle.decision.application.institution.name}",
                item_category=CouncilAgendaItem.ItemCategory.SURVEILLANCE_FOLLOWUP,
                referring_entity="الأمانة العامة للمجلس (لجنة المتابعة الفنية)",
                description=(
                    f"مناقشة تقرير تقييم مستوى التحسين وإغلاق الفجوات للملف ({cycle.cycle_number}) "
                    f"الخاص بقرار الاعتماد ({cycle.decision.decree_number}) — نسبة الإنجاز: ({pct_val}%)."
                ),
                initial_recommendation=rec_label,
                required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                application=cycle.decision.application,
                status=CouncilAgendaItem.ItemStatus.SCHEDULED,
            )

            ballot = CouncilBallot.objects.create(
                meeting=meeting,
                agenda_item=agenda_item,
                application=cycle.decision.application,
                title=f"التصويت السري على توصية ملف التحسين ({cycle.cycle_number}): {rec_label}",
                proposed_decision_text=rec_label,
                voting_mode=CouncilBallot.VotingMode.SECRET,
                status=CouncilBallot.BallotStatus.OPEN,
                opened_by=request.user,
            )

            # Invite Chairman + selected Board Members (or all active Board Members if none checked)
            board_qs = User.objects.filter(
                role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )
            if member_ids:
                board_qs = board_qs.filter(pk__in=member_ids)
            invited_members = list(board_qs)

            # Register Chairman as confirmed attending voting member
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
                    title=f"دعوة لجلسة تصويت مجلس الإدارة على ملف تحسين ({meeting_num})",
                    message=(
                        f"دعاكم رئيس المجلس لحضور الجلسة رقم ({meeting_num}) بتاريخ ({meeting_date}) "
                        f"للتصويت على ملف التحسين والمتابعة لـ ({cycle.decision.application.institution.name}) "
                        f"بنسبة إنجاز ({pct_val}%)."
                    ),
                    url=f"/decisions/phase3/meetings/{meeting.pk}/",
                )

            cycle.docketed_meeting = meeting
            cycle.docketed_agenda_item = agenda_item
            cycle.docketed_ballot = ballot
            cycle.save(update_fields=['docketed_meeting', 'docketed_agenda_item', 'docketed_ballot', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='SURVEILLANCE_STAGE6_DOCKETED_FOR_VOTING',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"إدراج ملف التحسين ({cycle.cycle_number}) في جلسة مجلس الإدارة ({meeting_num}) وفتح الاقتراع السري.",
                request=request,
            )

        messages.success(
            request,
            f"تم إنشاء جلسة مجلس الإدارة ({meeting_num}) وإدراج ملف التحسين وإرسال الدعوات للأعضاء للتصويت السري. "
            f"بعد بدء الجلسة وتصويت الأعضاء وإنهائها يمكنك إصدار القرار النهائي."
        )
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)


@login_required
def cycle_issue_final_board_decision(request, cycle_pk):
    """
    Stage 6 (Step 2 — Strict A3 Enforcement + Automatic Legal Execution):
    ONLY COUNCIL_CHAIRMAN issues the final Stage 6 Decision AFTER the Board Meeting
    has concluded and the secret ballot is closed & tallied (403 Forbidden otherwise!).
    Executes automatic legal effects on AccreditationDecision, AccreditationCertificate,
    National Registry, and Official Ministry of Higher Education Notices.
    """
    if not _is_chairman(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار القرار النهائي لملف التحسين مخصص حصراً لرئيس مجلس الاعتماد.")

    cycle = get_object_or_404(
        ImprovementSurveillanceCycle.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
            'decision__certificate',
            'docketed_meeting',
            'docketed_ballot',
            'docketed_agenda_item',
            'site_visit',
        ),
        pk=cycle_pk,
    )

    # XC-2: Terminal lock — cannot overwrite an already decided Stage 6 cycle
    if cycle.current_stage == ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED:
        return HttpResponseForbidden("تم إصدار القرار النهائي لملف التحسين في المرحلة السادسة مسبقاً وهو مقفل نهائياً.")

    # STRICT A3 STATUTORY GATE: Board voting MUST be completed & tallied!
    if not cycle.is_board_vote_completed:
        return HttpResponseForbidden(
            "حظر نظامي (المرحلة 6): لا يجوز إصدار القرار النهائي لملف التحسين قبل إدراجه في جلسة رسمية لمجلس الإدارة "
            "وإجراء التصويت السري وإنهاء الجلسة وفرز الأصوات."
        )

    if request.method == 'POST':
        outcome = request.POST.get('final_outcome', '').strip()
        decree_ref = request.POST.get('final_decree_number', '').strip() or f"قرار-تحسين-{timezone.now().year}-{cycle.pk:04d}"
        notes = request.POST.get('final_decision_notes', '').strip()
        ext_days_str = request.POST.get('extension_days', '90').strip()

        if outcome not in dict(ImprovementSurveillanceCycle.FinalOutcome.choices):
            messages.error(request, "يرجى اختيار نوع القرار النهائي لمجلس الإدارة بشكل صحيح.")
            return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)

        decision = cycle.decision
        app = decision.application
        cert = getattr(decision, 'certificate', None)
        today = timezone.now().date()
        now_ts = timezone.now()

        with transaction.atomic():
            cycle.final_outcome = outcome
            cycle.final_decree_number = decree_ref
            cycle.final_decision_notes = notes
            cycle.final_decided_by = request.user
            cycle.final_decided_at = now_ts

            if cycle.docketed_agenda_item:
                cycle.docketed_agenda_item.status = CouncilAgendaItem.ItemStatus.DECIDED
                cycle.docketed_agenda_item.save(update_fields=['status'])

            if cycle.site_visit:
                cycle.site_visit.status = SurveillanceVisit.VisitStatus.COMPLETED
                cycle.site_visit.save(update_fields=['status'])

            # Execute legal outcome on Decision, Certificate, National Registry & External Notices
            if outcome == ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL:
                decision.decision_type = AccreditationDecision.DecisionType.FULL_ACCREDITATION
                new_tier = request.POST.get('accreditation_tier', '').strip()
                if new_tier in ('GOLD', 'SILVER', 'BRONZE', 'GOOD'):
                    decision.accreditation_tier = new_tier
                    decision.save(update_fields=['decision_type', 'accreditation_tier'])
                else:
                    decision.save(update_fields=['decision_type'])
                app.status = ApplicationStatus.FULL_ACCREDITATION
                app.save(update_fields=['status'])
                if cert:
                    cert.status = AccreditationCertificate.CertificateStatus.ACTIVE
                    cert.is_revoked = False
                    cert.is_published_in_registry = True
                    cert.published_in_registry_at = cert.published_in_registry_at or now_ts
                    cert.published_in_registry_by = cert.published_in_registry_by or request.user
                    cert.save(update_fields=['status', 'is_revoked', 'is_published_in_registry', 'published_in_registry_at', 'published_in_registry_by'])
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED
                summary_ar = f"رفع الشرط والترقية الرسمية للاعتماد الكامل وتحديث الشهادة والسجل الوطني تلقائياً بموجب القرار ({decree_ref})."

            elif outcome == ImprovementSurveillanceCycle.FinalOutcome.MAINTAIN_ACCREDITATION:
                if cert:
                    cert.status = AccreditationCertificate.CertificateStatus.ACTIVE
                    cert.is_published_in_registry = True
                    cert.published_in_registry_at = cert.published_in_registry_at or now_ts
                    cert.save(update_fields=['status', 'is_published_in_registry', 'published_in_registry_at'])
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED
                summary_ar = f"إقرار استمرار سريان الاعتماد وتحديث السجل الوطني تلقائياً بنجاح بموجب القرار ({decree_ref})."

            elif outcome == ImprovementSurveillanceCycle.FinalOutcome.EXTEND_WITH_FINAL_WARNING:
                ext_days = int(ext_days_str) if ext_days_str.isdigit() else 90
                cycle.extension_count = (cycle.extension_count or 0) + 1
                cycle.revision_grace_deadline = today + timedelta(days=max(15, ext_days))
                # XC-2 / C4: Clear old docketed meeting/ballot so a fresh Board Meeting & Secret Ballot is REQUIRED!
                cycle.docketed_meeting = None
                cycle.docketed_ballot = None
                cycle.docketed_agenda_item = None
                # Reopen Stage 2 Execution for remaining unclosed gaps
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION
                summary_ar = (
                    f"تمديد مهلة التحسين لفترة أخيرة حتى ({cycle.revision_grace_deadline}) "
                    f"مع توجيه إنذار نهائي (القرار {decree_ref}) وإعادة فتح المرحلة (2) للفجوات المتبقية."
                )

            elif outcome in [
                ImprovementSurveillanceCycle.FinalOutcome.SUSPEND_CERTIFICATE,
                ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE,
            ]:
                is_revoke = (outcome == ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE)
                cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED

                if cert:
                    cert.status = (
                        AccreditationCertificate.CertificateStatus.REVOKED
                        if is_revoke else
                        AccreditationCertificate.CertificateStatus.SUSPENDED
                    )
                    cert.is_revoked = True
                    cert.revocation_date = today
                    cert.revocation_decree = decree_ref
                    cert.revocation_reason = notes or "عدم الالتزام بتنفيذ خطة التحسين وإغلاق الفجوات."
                    cert.revoked_by = request.user
                    cert.save()

                    CertificateRevocationRecord.objects.create(
                        certificate=cert,
                        action_type='REVOKE' if is_revoke else 'SUSPEND',
                        decree_reference=decree_ref,
                        justification=notes or "قرار مجلس الإدارة إثر الإخفاق في تنفيذ خطة التحسين وإغلاق الفجوات.",
                        executed_by=request.user,
                    )

                if is_revoke:
                    app.status = ApplicationStatus.DENIED
                    app.save(update_fields=['status'])

                action_ar = "سحب وإلغاء شهادة الاعتماد نهائياً" if is_revoke else "تعليق وتجميد شهادة الاعتماد في السجل الوطني"
                summary_ar = f"{action_ar} بموجب قرار مجلس الإدارة رقم ({decree_ref}) وإخطار وزارة التعليم العالي فوراً."

                # Immediate Official External Notice + SovereignTransaction + Notification to Ministry of Higher Education!
                notice_num = f"EXT-SURV-{now_ts.year}-{cycle.pk:04d}-{AccreditationExternalNotice.objects.count() + 1}"
                notice = AccreditationExternalNotice.objects.create(
                    decision=decision,
                    certificate=cert,
                    notice_number=notice_num,
                    target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
                    target_authority_name='معالي وزير التعليم العالي والبحث العلمي',
                    memo_subject=f"إخطار عاجل: {action_ar} لـ ({app.institution.name}) — القرار ({decree_ref})",
                    memo_body=(
                        f"معالي وزير التعليم العالي والبحث العلمي المحترم،\n"
                        f"نحيط معاليكم علماً بصدور قرار مجلس الإدارة رقم ({decree_ref}) القاضي بـ [{action_ar}] "
                        f"لـ ({app.institution.name}) بشأن القرار السابق ({decision.decree_number}) إثر عدم الالتزام "
                        f"بتنفيذ خطة التحسين وإغلاق الفجوات.\nالحيثيات: {notes or 'إخفاق في إغلاق الفجوات المقررة.'}"
                    ),
                    status=AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
                    prepared_by=request.user,
                    signed_by=request.user,
                    signed_at=now_ts,
                    dispatched_at=now_ts,
                )

                minister_user = User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
                SovereignTransaction.objects.create(
                    reference_number=f"SOV-SURV-{cycle.pk:04d}-{now_ts.strftime('%Y%m%d%H%M%S')}",
                    transaction_type=SovereignTransaction.TransactionType.SURVEILLANCE_REPORT,
                    sender=request.user,
                    recipient=minister_user,
                    sending_authority='رئيس مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
                    receiving_authority='وزارة التعليم العالي والبحث العلمي',
                    subject=notice.memo_subject[:255],
                    description=notice.memo_body,
                    status=SovereignTransaction.TransactionStatus.SUBMITTED,
                )

                for m_user in _get_active_ministers():
                    send_notification(
                        user=m_user,
                        title=f"إخطار فوري من المجلس: {action_ar} — {app.institution.name}",
                        message=(
                            f"أصدر مجلس الإدارة القرار رقم ({decree_ref}) القاضي بـ [{action_ar}] لـ ({app.institution.name}). "
                            f"تم قيد المذكرة الرسمية رقم ({notice_num}) لتحديث قوائم التعليم المعتمد والتنسيق والقبول."
                        ),
                        url="/decisions/minister-hub/?section=4",
                    )

                # Phase 2 Interoperability: Auto-issue JointEnforcementOrder (CAQA -> Ministry)
                # notifying Admissions Director, Educational Sector, and Supreme Council immediately!
                from apps.decisions.mohe_caqa_sync import create_enforcement_order_from_caqa_sanction
                create_enforcement_order_from_caqa_sanction(
                    decision=decision,
                    certificate=cert,
                    cycle=cycle,
                    external_notice=notice,
                    is_revoke=is_revoke,
                    decree_ref=decree_ref,
                    reason=notes or "عدم الالتزام بتنفيذ خطة التحسين وإغلاق الفجوات.",
                    actor=request.user,
                    request=request,
                )

            cycle.save()

            record_audit_log(
                user=request.user,
                action=f'SURVEILLANCE_STAGE6_{outcome}',
                target_model='ImprovementSurveillanceCycle',
                target_id=cycle.pk,
                details=f"قرار مجلس الإدارة النهائي لملف التحسين ({cycle.cycle_number}): {summary_ar}",
                request=request,
            )

            # Notify University Trio & Authorized Secretariat
            for u in _dedupe_users(get_university_decision_trio(app) + get_surveillance_secretariat_users()):
                send_notification(
                    user=u,
                    title=f"صدور قرار مجلس الإدارة النهائي في ملف التحسين ({decree_ref})",
                    message=f"أصدر مجلس الإدارة قراره النهائي بشأن ملف التحسين ({cycle.cycle_number}) لـ ({app.institution.name}): {summary_ar}",
                    url=f"/surveillance/cycle/{decision.pk}/",
                )

        messages.success(request, f"تم تنفيذ قرار مجلس الإدارة النهائي بنجاح: {summary_ar}")

    return redirect('surveillance:cycle_detail', decision_pk=cycle.decision_id)
