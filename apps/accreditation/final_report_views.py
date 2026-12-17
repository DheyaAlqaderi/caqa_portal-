import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.utils import timezone
from django.db.models import Count, Avg

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ExternalReviewReport,
    IndicatorEvaluationScore,
    ConflictOfInterestDeclaration,
    ReviewerDeskReport,
    ReviewerClarificationRequest,
    ReviewerVisitMinutes,
    ReviewerTaskAssignment,
    FinalExternalEvaluationReport,
    EvidenceDocument,
    SelfStudyReport,
)
from apps.decisions.models import CouncilMeeting, CouncilAgendaItem, CouncilMeetingAttachment
from apps.accreditation.phase2_views import (
    get_dg_evaluation_users,
    is_assigned_chairperson,
    has_clean_coi,
    is_dossier_dispatched,
    is_initial_visit_plan_dispatched_to_chair,
)
from django.http import HttpResponseForbidden, HttpResponseNotAllowed

logger = logging.getLogger(__name__)


LOCKED_APPLICATION_STATUSES = {
    ApplicationStatus.IN_COUNCIL_REVIEW,
    ApplicationStatus.FULL_ACCREDITATION,
    ApplicationStatus.CONDITIONAL_ACCREDITATION,
    ApplicationStatus.DENIED,
}


def _can_manage_final_report(user, application):
    """
    فحص صلاحية الوصول للتقرير النهائي لفريق التقييم:
    يتحقق من الانتماء للفريق + إرسال التكليف + COI سليم + إرسال الملف من السكرتارية.
    """
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True, True
    team = getattr(application, 'review_team', None)
    if not team:
        return False, False
    is_chair = (team.chairperson_id == user.id)
    is_member = team.members.filter(user=user).exists()
    if not (is_chair or is_member):
        return False, False
    from apps.accreditation.views import _verify_reviewer_access
    if not _verify_reviewer_access(type('Req', (), {'user': user})(), application):
        return False, False
    if not has_clean_coi(user, application) or not is_dossier_dispatched(application):
        return False, False
    return True, is_chair


@login_required
def final_external_report_detail(request, pk):
    """
    عرض التقرير النهائي للتقييم الخارجي (المخرج 7) بصيغته الرسمية المكتملة.
    لا ينشئ أي سجل وهمي على GET (يُنشأ التقرير فقط عبر تحرير رئيس الفريق).
    """
    from apps.accreditation.views import _verify_tenant_access

    application = get_object_or_404(AccreditationApplication, pk=pk)
    user = request.user

    can_access, is_chair = _can_manage_final_report(user, application)
    is_secretariat = user.role in [
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.DG_ACCREDITATION,
        User.Roles.DG_EVALUATION,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.BOARD_MEMBER,
        User.Roles.ADMIN,
    ]
    is_institution = bool(
        user.is_institution_rep and _verify_tenant_access(request, application)
    )

    if not (can_access or is_secretariat or is_institution or user.is_superuser):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على التقرير النهائي لهذا الملف (أو لم يُستوفَ إقرار النزاهة وإرسال الملف).")

    final_report = getattr(application, 'final_evaluation_report', None)
    if not final_report:
        if is_chair and is_initial_visit_plan_dispatched_to_chair(application):
            return redirect('accreditation:final_external_report_edit', pk=application.pk)
        messages.info(request, "لم يتم إعداد أو إصدار التقرير النهائي للتقييم الخارجي (12 قسماً) لهذا الطلب بعد.")
        return redirect('accreditation:application_detail', pk=application.pk)

    team = getattr(application, 'review_team', None)
    scores = IndicatorEvaluationScore.objects.filter(application=application)

    upcoming_meetings = CouncilMeeting.objects.filter(
        status__in=[
            CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
            CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
            CouncilMeeting.MeetingStatus.IN_SESSION
        ]
    ).order_by('meeting_date')
    docketed_item = CouncilAgendaItem.objects.filter(application=application).select_related('meeting').first()

    from apps.accreditation.reviewer_views import get_stakeholder_back_nav
    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(user, application)

    context = {
        'application': application,
        'final_report': final_report,
        'team': team,
        'scores': scores,
        'upcoming_meetings': upcoming_meetings,
        'docketed_item': docketed_item,
        'can_access': can_access,
        'is_chair': is_chair,
        'is_secretariat': is_secretariat,
        'is_institution': is_institution,
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/final_external_report.html', context)


def _build_aggregated_final_report_sections(application):
    """
    Auto-aggregates all Phase 2 components into structured sections for the Final External Evaluation Report:
    1. All submitted ReviewerTaskAssignment reports from Team Members
    2. All External Rubric Evaluation scores (IndicatorEvaluationScore)
    3. All University Evidences (EvidenceDocument)
    4. All Preliminary Analytical Report findings & Discrepancy Notes (ReviewerDeskReport + ReviewerClarificationRequest)
    """
    tasks = application.reviewer_tasks.filter(
        status__in=[ReviewerTaskAssignment.TaskStatus.SUBMITTED, ReviewerTaskAssignment.TaskStatus.ACCEPTED]
    ).select_related('assigned_to', 'standard_category')
    scores = IndicatorEvaluationScore.objects.filter(application=application).select_related('indicator', 'evaluator')
    evidences = application.evidences.select_related('indicator').all()
    clarifications = application.clarification_requests.all()
    desk_rep = getattr(application, 'reviewer_desk_report', None)

    tasks_lines = []
    for idx, t in enumerate(tasks, start=1):
        m_name = t.assigned_to.get_full_name() or t.assigned_to.username
        cat_txt = f" [{t.standard_category.title}]" if t.standard_category else ""
        tasks_lines.append(
            f"{idx}. تكليف ({t.title}){cat_txt} — المُعد: {m_name}:\n"
            f"   التقرير: {t.member_report_content}\n"
            f"   الملاحظات والأدلة: {t.member_findings or '—'}"
        )
    tasks_summary = "\n\n".join(tasks_lines) if tasks_lines else "لم تُرفع تقارير تكليفات فرعية بعد."

    scores_lines = [
        f"- [{s.indicator.code}] {s.indicator.title}: {s.get_score_level_display()} (المقيّم: {s.evaluator.get_full_name() or s.evaluator.username})"
        for s in scores[:40]
    ]
    scores_summary = (
        f"إجمالي المؤشرات المقيّمة في سجل التقييم الخارجي: ({scores.count()}) تقييم.\n"
        + ("\n".join(scores_lines) if scores_lines else "")
    )

    ev_lines = [f"- [{ev.code}] {ev.title} (مؤشر {ev.indicator.code})" for ev in evidences[:30]]
    ev_summary = (
        f"تم فحص وتدقيق ({evidences.count()}) شاهد ودليل ثبوتي مقدم من الجامعة.\n"
        + ("\n".join(ev_lines) if ev_lines else "")
    )

    notes_lines = [f"- {c.document_name}: {c.inquiry_text}" for c in clarifications]
    if desk_rep:
        notes_lines.insert(0, f"- خلاصة التقرير التحليلي المقارن الأولي: {desk_rep.desk_findings}")
    notes_summary = "\n".join(notes_lines) if notes_lines else "لا توجد ملاحظات عدم تطابق مسجلة."

    return {
        'tasks_summary': tasks_summary,
        'scores_summary': scores_summary,
        'ev_summary': ev_summary,
        'notes_summary': notes_summary,
        'tasks': tasks,
    }


@login_required
def final_external_report_edit(request, pk):
    """
    Phase 2 Strict Rule:
    ONLY the Team Chairperson (`review_team.chairperson`) with clean COI + dispatched dossier + initial visit plan
    can assemble, edit, and submit the Final External Evaluation Report.
    Strictly LOCKED after submission or Council Decision (cannot alter signed report or roll back decisions).
    """
    from apps.accreditation.views import _verify_reviewer_access, _validate_uploaded_file

    application = get_object_or_404(AccreditationApplication, pk=pk)
    user = request.user
    is_chair = is_assigned_chairperson(user, application)

    if not is_chair:
        return HttpResponseForbidden(
            "غير مصرح لك: تجميع وتحرير وإرسال التقرير النهائي للتقييم الخارجي مخصص حصراً لرئيس فريق التقييم الخارجي."
        )

    if not _verify_reviewer_access(request, application) or not has_clean_coi(user, application):
        return HttpResponseForbidden(
            "يجب استلام التكليف رسمياً وتوقيع إقرار النزاهة وخلو المصلحة أولاً قبل تحرير التقرير النهائي."
        )

    if not is_dossier_dispatched(application) or not is_initial_visit_plan_dispatched_to_chair(application):
        return HttpResponseForbidden(
            "لا يمكن إعداد أو إرسال التقرير النهائي قبل استلام ملف التقييم الذاتي والشواهد وخطة الزيارة الأولية من سكرتارية الأمانة العامة."
        )

    existing_final = getattr(application, 'final_evaluation_report', None)
    is_locked_report = bool(
        (existing_final and existing_final.workflow_stage != FinalExternalEvaluationReport.WorkflowStep.DRAFT)
        or application.status in LOCKED_APPLICATION_STATUSES
    )
    if is_locked_report:
        if request.method == 'POST':
            return HttpResponseForbidden(
                "التقرير النهائي للتقييم الخارجي موقّع ومُرسل ومقفل رسمياً (أو صدر بشأنه قرار مجلس الإدارة) ولا يمكن تعديله."
            )
        messages.warning(request, "التقرير النهائي معتمد ومقفل رسمياً ولا يمكن تعديله بعد الرفع.")
        return redirect('accreditation:final_external_report_detail', pk=application.pk)

    agg = _build_aggregated_final_report_sections(application)
    team = application.review_team
    members_list = [f"- {m.user.get_full_name() or m.user.username} ({m.get_role_in_team_display()})" for m in team.members.select_related('user').all()]
    team_text = f"رئيس الفريق: {team.chairperson.get_full_name() or team.chairperson.username}\nأعضاء الفريق:\n" + "\n".join(members_list)

    final_report, created = FinalExternalEvaluationReport.objects.get_or_create(
        application=application,
        defaults={
            'cover_title': f"التقرير النهائي للتقييم الخارجي — {application.institution.name} ({application.application_number})",
            'academic_year': application.academic_year or '2025/2026',
            'executive_summary': f"خلاصة التقييم الخارجي الشامل المجمع من تقارير الفريق وسجل تقييم المعايير لـ ({application.institution.name}).",
            'team_composition_and_expertise': team_text,
            'evaluation_methodology': "تم تجميع تقارير التكليفات الميدانية من أعضاء الفريق ومطابقة التقييم الذاتي والشواهد مع سجل تقييم المعايير الخارجي.",
            'standards_evaluation_results': agg['scores_summary'],
            'evidence_analysis': f"{agg['ev_summary']}\n\n--- تقارير تكليفات أعضاء الفريق ---\n{agg['tasks_summary']}",
            'key_strengths': "نقاط القوة المرصودة من تقارير أعضاء الفريق...",
            'deficiencies_and_gaps': f"الملاحظات والفجوات المرصودة:\n{agg['notes_summary']}",
            'actionable_recommendations': "التوصيات الفنية والتحسينية...",
            'technical_opinion': "الرأي الفني الختامي للفريق وفق معايير الاعتماد...",
        }
    )

    if request.method == 'POST':
        action = request.POST.get('action', 'save_draft')

        if action == 'auto_aggregate':
            # Re-aggregate fresh Member Task Reports + External Rubrics + Evidences + Discrepancy Notes
            final_report.team_composition_and_expertise = team_text
            final_report.standards_evaluation_results = agg['scores_summary']
            final_report.evidence_analysis = f"{agg['ev_summary']}\n\n--- تقارير تكليفات أعضاء الفريق ---\n{agg['tasks_summary']}"
            final_report.deficiencies_and_gaps = f"الملاحظات والفجوات المرصودة:\n{agg['notes_summary']}"
            final_report.save()
            messages.success(request, "تم تجميع كافة تقارير أعضاء الفريق والأدلة والشواهد والملاحظات وسجل التقييم الخارجي تلقائياً داخل التقرير النهائي.")
            return redirect('accreditation:final_external_report_edit', pk=application.pk)

        if 'report_pdf_file' in request.FILES:
            ok_f, err_f = _validate_uploaded_file(request.FILES['report_pdf_file'])
            if not ok_f:
                messages.error(request, err_f)
                return redirect('accreditation:final_external_report_edit', pk=application.pk)
            final_report.report_pdf_file = request.FILES['report_pdf_file']

        final_report.cover_title = request.POST.get('cover_title', final_report.cover_title)
        final_report.academic_year = request.POST.get('academic_year', final_report.academic_year)
        final_report.executive_summary = request.POST.get('executive_summary', final_report.executive_summary)
        final_report.team_composition_and_expertise = request.POST.get('team_composition_and_expertise', final_report.team_composition_and_expertise)
        final_report.evaluation_methodology = request.POST.get('evaluation_methodology', final_report.evaluation_methodology)
        final_report.standards_evaluation_results = request.POST.get('standards_evaluation_results', final_report.standards_evaluation_results)
        final_report.evidence_analysis = request.POST.get('evidence_analysis', final_report.evidence_analysis)
        final_report.key_strengths = request.POST.get('key_strengths', final_report.key_strengths)
        final_report.deficiencies_and_gaps = request.POST.get('deficiencies_and_gaps', final_report.deficiencies_and_gaps)
        final_report.actionable_recommendations = request.POST.get('actionable_recommendations', final_report.actionable_recommendations)
        final_report.technical_opinion = request.POST.get('technical_opinion', final_report.technical_opinion)
        final_report.final_recommendation = request.POST.get('final_recommendation', final_report.final_recommendation)
        final_report.attachments_index = request.POST.get('attachments_index', final_report.attachments_index)

        if action == 'sign_and_submit_to_dg':
            final_report.is_signed_by_chair = True
            final_report.chair_signature_date = timezone.now()
            final_report.team_concurrence_confirmed = True
            final_report.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG
            final_report.submitted_to_dg_at = timezone.now()
            final_report.save()

            # Mark all submitted team member task reports as ACCEPTED/incorporated
            application.reviewer_tasks.filter(
                status=ReviewerTaskAssignment.TaskStatus.SUBMITTED
            ).update(status=ReviewerTaskAssignment.TaskStatus.ACCEPTED)

            if application.status not in LOCKED_APPLICATION_STATUSES:
                application.status = ApplicationStatus.FINAL_REPORT_READY
                application.save(update_fields=['status'])

            record_audit_log(
                user=request.user,
                action='FINAL_REPORT_SUBMITTED_TO_DG',
                target_model='FinalExternalEvaluationReport',
                target_id=final_report.pk,
                details=f"تجميع وتوقيع التقرير النهائي للتقييم الخارجي للطلب ({application.application_number}) وإرساله لمدير عام التقييم والمراجعة الخارجية.",
                request=request
            )

            # Update Secretariat Central Hub Section 3 (إدارة تقارير فريق المقيم الخارجي)
            from .models import SecretariatHubState
            from .phase2_views import get_council_secretary_users
            hub = SecretariatHubState.for_app(application)
            hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['final_report_status', 'updated_at'])

            # STRICT NOTIFICATION: Route Final External Evaluation Report to Unified Secretariat (Section 3)
            chair_name = request.user.get_full_name() or request.user.username
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول التقرير النهائي للتقييم الخارجي من رئيس الفريق: {application.institution.name}",
                    message=(
                        f"أرسل رئيس فريق التقييم الخارجي ({chair_name}) التقرير النهائي للتقييم الخارجي "
                        f"لمؤسسة ({application.institution.name}) رقم ({application.application_number}). "
                        f"يُعرض التقرير في القسم الثالث لحفظه بالتقارير الجاهزة أو إرساله إلى مدير عام التقييم والمراجعة الخارجية."
                    ),
                    url="/accreditation/secretariat-hub/?section=3",
                )

            messages.success(
                request,
                "تم تجميع وتوقيع التقرير النهائي للتقييم الخارجي وإرساله بنجاح إلى سكرتارية الأمانة العامة (القسم الثالث)."
            )
            return redirect('accreditation:final_external_report_detail', pk=application.pk)

        final_report.save()
        messages.success(request, "تم حفظ مسودة التقرير النهائي بنجاح.")
        return redirect('accreditation:final_external_report_detail', pk=application.pk)

    context = {
        'application': application,
        'final_report': final_report,
        'is_chair': is_chair,
        'submitted_tasks': agg['tasks'],
    }
    return render(request, 'accreditation/final_external_report_edit.html', context)


# ==============================================================================
# المسار التنظيمي الخماسي (5-Step Organizational Workflow Actions)
# ==============================================================================

@login_required
def final_report_dg_register(request, pk):
    """
    الخطوة 2 و 3 في المسار التنظيمي:
    إدارة الاعتماد والتراخيص / إدارة التقييم تستلم وتسجل التقرير وتحيله للأمانة العامة (POST فقط لمنع CSRF).
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    final_report = get_object_or_404(FinalExternalEvaluationReport, application_id=pk)
    user = request.user

    allowed_roles = [
        User.Roles.DG_ACCREDITATION,
        User.Roles.DG_EVALUATION,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.ADMIN,
    ]
    if not (user.is_superuser or user.role in allowed_roles):
        raise PermissionDenied("غير مصرح لك بتسجيل وإحالة التقرير الفني للأمانة العامة.")

    if final_report.application.status in LOCKED_APPLICATION_STATUSES or final_report.workflow_stage in [
        FinalExternalEvaluationReport.WorkflowStep.PREPARED_FOR_COUNCIL,
        FinalExternalEvaluationReport.WorkflowStep.DISCUSSED_IN_COUNCIL,
    ]:
        return HttpResponseForbidden("التقرير النهائي مُحال مسبقاً لمجلس الإدارة أو صدر بشأنه قرار نهائي ولا يمكن تعديل مرحلته.")

    final_report.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.REGISTERED_AND_REFERRED
    final_report.registered_by_dg_at = timezone.now()
    final_report.save()

    # Sync with Unified Secretariat Hub
    from .models import SecretariatHubState
    hub = SecretariatHubState.for_app(final_report.application)
    hub.archived_in_ready_reports = True
    hub.archived_at = hub.archived_at or timezone.now()
    hub.ready_for_secgen = True
    hub.save(update_fields=['archived_in_ready_reports', 'archived_at', 'ready_for_secgen', 'updated_at'])

    record_audit_log(
        user=user,
        action='FINAL_REPORT_REFERRED_TO_SECRETARIAT',
        target_model='FinalExternalEvaluationReport',
        target_id=final_report.pk,
        details=f"تسجيل التقرير النهائي للطلب ({final_report.application.application_number}) وإحالته للأمانة العامة",
        request=request
    )
    messages.success(request, "تم استلام التقرير النهائي وتسجيله وإحالته رسمياً للأمانة العامة (المرحلة 3 من المسار التنظيمي).")
    return redirect('accreditation:final_external_report_detail', pk=pk)


@login_required
def final_report_docket_for_council(request, pk):
    """
    الخطوة 4 في المسار التنظيمي:
    الأمانة العامة تراجع التقرير وتدرجه في جدول أعمال جلسة مجلس الإدارة القادمة (POST فقط لمنع CSRF).
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    final_report = get_object_or_404(FinalExternalEvaluationReport, application_id=pk)
    user = request.user

    allowed_roles = [
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.ADMIN,
    ]
    if not (user.is_superuser or user.role in allowed_roles):
        raise PermissionDenied("غير مصرح لك بإدراج التقرير في جدول أعمال المجلس.")

    app = final_report.application
    if app.status in LOCKED_APPLICATION_STATUSES:
        return HttpResponseForbidden("صدر قرار نهائي لمجلس الاعتماد في هذا الطلب ولا يمكن إعادة إدراجه في جدول أعمال جديد.")
    meeting_id = request.POST.get('meeting_id') or request.GET.get('meeting_id')
    meeting = None
    if meeting_id:
        meeting = CouncilMeeting.objects.filter(pk=meeting_id).first()
    if not meeting:
        meeting = CouncilMeeting.objects.filter(
            status__in=[
                CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
                CouncilMeeting.MeetingStatus.INVITATIONS_SENT,
                CouncilMeeting.MeetingStatus.IN_SESSION
            ]
        ).order_by('meeting_date').first()

    agenda_item = None
    if meeting:
        agenda_item = meeting.agenda_items.filter(application=app).first()
        if not agenda_item:
            position = meeting.agenda_items.count() + 1
            item_number = f"بند ({position})"
            title = f"النظر في التقرير النهائي للتقييم الخارجي لطلب الاعتماد: {app.institution.name}"
            category = (
                CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION
                if app.is_institutional
                else CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION
            )
            agenda_item = CouncilAgendaItem.objects.create(
                meeting=meeting,
                item_number=item_number,
                position=position,
                title=title,
                item_category=category,
                referring_entity="الأمانة العامة - الإدارة العامة للاعتماد والتراخيص",
                presenter_name=user.get_full_name() or "الأمانة العامة للمجلس",
                presenter_user=user,
                description=(
                    f"مناقشة التقرير النهائي للتقييم الخارجي (المكون من 12 قسماً) لطلب الاعتماد رقم "
                    f"({app.application_number}) لـ ({app.institution.name})، ودراسة تقرير المقارنة التحليلي "
                    f"وحق الرد المؤسسي تمهيداً للاقتراع والبت النهائي في منح الاعتماد."
                ),
                justification="استيفاء جميع مراحل التقييم والمراجعة الميدانية وصدور التقرير النهائي المعتمد بـ 12 قسماً.",
                initial_recommendation=f"توصية فريق التقييم الخارجي: {final_report.get_final_recommendation_display()}",
                required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                application=app,
            )

        # تفويض رئيس فريق التقييم الخارجي لحضور الجلسة والإفادة بشأن البند
        team = getattr(app, 'review_team', None)
        if team and team.chairperson:
            agenda_item.authorized_experts.add(team.chairperson)

        # ربط ملف التقرير النهائي بمرفقات الجلسة الرسمية
        if final_report.report_pdf_file and not CouncilMeetingAttachment.objects.filter(agenda_item=agenda_item, title__contains="التقرير النهائي").exists():
            CouncilMeetingAttachment.objects.create(
                meeting=meeting,
                agenda_item=agenda_item,
                title=f"التقرير النهائي للتقييم الخارجي (12 قسماً) - {app.institution.name}",
                file=final_report.report_pdf_file,
                document_type="FINAL_EXTERNAL_REPORT",
                uploaded_by=user
            )

    final_report.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.PREPARED_FOR_COUNCIL
    final_report.docketed_for_council_at = timezone.now()
    final_report.save()

    app.status = ApplicationStatus.IN_COUNCIL_REVIEW
    app.save(update_fields=['status'])

    record_audit_log(
        user=user,
        action='FINAL_REPORT_DOCKETED_FOR_COUNCIL',
        target_model='FinalExternalEvaluationReport',
        target_id=final_report.pk,
        details=(
            f"إدراج التقرير النهائي للطلب ({app.application_number}) في جدول أعمال الجلسة "
            f"({meeting.meeting_number if meeting else 'المجلس القادمة'})"
        ),
        request=request
    )

    if meeting and agenda_item:
        messages.success(
            request,
            f"تمت مراجعة التقرير وإدراجه رسمياً كبند ({agenda_item.item_number}) في جدول أعمال الجلسة رقم ({meeting.meeting_number})، "
            f"وربط كافة وثائق ومحاضر التقييم الخارجي بالبند وتفويض رئيس الفريق بالحضور."
        )
        return redirect('decisions:agenda_item_detail', item_pk=agenda_item.pk)

    messages.success(request, "تمت مراجعة التقرير وإدراجه رسمياً في جدول أعمال مجلس الإدارة القادم (المرحلة 4 من المسار التنظيمي).")
    return redirect('accreditation:final_external_report_detail', pk=pk)


@login_required
def final_report_record_council_discussion(request, pk):
    """
    الخطوة 5 في المسار التنظيمي:
    مجلس الإدارة يناقش التقرير النهائي بحضور رئيس وفريق التقييم الخارجي ويوثق المداولة (POST فقط).
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    final_report = get_object_or_404(FinalExternalEvaluationReport, application_id=pk)
    user = request.user

    allowed_roles = [
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.ADMIN,
    ]
    if not (user.is_superuser or user.role in allowed_roles):
        raise PermissionDenied("صلاحية تسجيل مناقشة المجلس محصورة برئاسة وأمانة المجلس.")

    if request.method == 'POST':
        notes = request.POST.get('council_discussion_notes', '').strip()
        discussion_date_str = request.POST.get('council_discussion_date', '').strip()

        final_report.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.DISCUSSED_IN_COUNCIL
        final_report.council_discussion_notes = notes
        if discussion_date_str:
            try:
                from datetime import datetime
                final_report.council_discussion_date = datetime.strptime(discussion_date_str, '%Y-%m-%d').date()
            except ValueError:
                final_report.council_discussion_date = timezone.now().date()
        else:
            final_report.council_discussion_date = timezone.now().date()

        final_report.save()

        record_audit_log(
            user=user,
            action='FINAL_REPORT_DISCUSSED_IN_COUNCIL',
            target_model='FinalExternalEvaluationReport',
            target_id=final_report.pk,
            details=f"توثيق مناقشة مجلس الإدارة للتقرير النهائي للطلب ({final_report.application.application_number}) بحضور الفريق",
            request=request
        )
        messages.success(request, "تم توثيق مناقشة المجلس للتقرير النهائي بنجاح، والملف جاهز الآن لعملية التصويت وإصدار القرار الوزاري.")

    return redirect('accreditation:final_external_report_detail', pk=pk)
