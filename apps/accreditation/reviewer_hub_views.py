"""
External Reviewer Dual-Role Hub Views (بوابة فريق الخبراء والمحكمين الخارجيين)
================================================================================
فصل واضح بين دورين متناسقين بالكامل مع القسمين (3) و(4) بسكرتارية الأمانة العامة:

أولاً — بوابة رئيس فريق التقييم الخارجي (4 أقسام — mode='chair'):
  1. التكليفات الواردة من السكرتارية + قائمة أعضاء الفريق + إقرار النزاهة (COI).
  2. ملفات التقييم الذاتي والشواهد + خطة الزيارة + استمارة التقييم الخارجي (تُفتح بعد إرسال السكرتارية من القسم 4).
  3. توزيع المهام على أعضاء الفريق واستلام تقاريرهم (ReviewerTaskAssignment).
  4. الزيارة الميدانية ورفع التقارير للسكرتارية — القسم 3 (التقرير الأولي المقارن، ملاحظات التعديل للجامعة، شواهد المرحلة 4، التقرير النهائي).

ثانياً — بوابة عضو فريق التقييم الخارجي (3 أقسام — mode='member'):
  1. التكليفات الواردة من السكرتارية + إقرار النزاهة (COI).
  2. التقييم الذاتي والشواهد وتعبئة استمارة التقييم الخارجي (Rubrics) بعد إرسال السكرتارية.
  3. مهامي المسندة من رئيس الفريق ورفع تقارير المهام لرئيس الفريق فقط.
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden

from apps.accounts.models import User
from apps.standards.models import AccreditationTrackType, StandardIndicator
from apps.site_visits.models import SiteVisitSchedule
from .models import (
    AccreditationApplication,
    ConflictOfInterestDeclaration,
    IndicatorEvaluationScore,
    ReviewerTaskAssignment,
    SecretariatHubState,
)


def _is_reviewer_operator(user):
    """Strictly ONLY EXTERNAL_REVIEWER (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.EXTERNAL_REVIEWER or user.is_superuser
        )
    )


def _is_visible_to_reviewer(app):
    """
    Enforces the Secretariat Central Broker boundary:
    If the application is in SecretariatHubState with desk_status == TEAM_ASSIGNED_AT_SEC
    (meaning DG Evaluation selected the team, but Secretariat has NOT yet dispatched the assignment
    from Section 4), hide it from reviewers until Secretariat dispatches it!
    """
    hub = getattr(app, 'secretariat_hub', None)
    if hub and hub.desk_status == SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC:
        return False
    return True


def _build_reviewer_dossier_entry(app, user, is_chair, track_indicator_counts):
    coi = ConflictOfInterestDeclaration.objects.filter(application=app, reviewer=user).first()
    if not coi:
        coi_status = 'PENDING'
    elif coi.is_conflict_acknowledged:
        coi_status = 'CONFLICT'
    else:
        coi_status = 'CLEAN'

    team = getattr(app, 'review_team', None)
    hub = getattr(app, 'secretariat_hub', None)
    dossier_dispatched = bool(team and team.dossier_dispatched_to_team)
    can_access_files = (coi_status == 'CLEAN' and dossier_dispatched)

    visit = SiteVisitSchedule.objects.filter(application=app).first()
    visit_sent_to_team = bool(
        visit and (
            not hub or hub.desk_status in [
                SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR,
                SecretariatHubState.DeskReviewFlowStatus.NONE,
            ]
        )
    )

    total_inds = track_indicator_counts.get(app.track, 0)
    eval_inds = IndicatorEvaluationScore.objects.filter(application=app, evaluator=user).count()
    progress_pct = int((eval_inds / total_inds) * 100) if total_inds > 0 else 0

    tasks_qs = ReviewerTaskAssignment.objects.filter(application=app).select_related('assigned_to', 'standard_category')
    my_tasks = list(tasks_qs.filter(assigned_to=user))
    all_team_tasks = list(tasks_qs) if is_chair else []
    submitted_tasks_count = sum(1 for t in all_team_tasks if t.status in [ReviewerTaskAssignment.TaskStatus.SUBMITTED, ReviewerTaskAssignment.TaskStatus.ACCEPTED])

    return {
        'app': app,
        'team': team,
        'hub': hub,
        'is_chair': is_chair,
        'coi': coi,
        'coi_status': coi_status,
        'dossier_dispatched': dossier_dispatched,
        'can_access_files': can_access_files,
        'visit': visit,
        'visit_sent_to_team': visit_sent_to_team,
        'total_inds': total_inds,
        'eval_inds': eval_inds,
        'progress_pct': progress_pct,
        'my_tasks': my_tasks,
        'all_team_tasks': all_team_tasks,
        'submitted_tasks_count': submitted_tasks_count,
        'evidences_count': app.evidences.count(),
    }


@login_required
def reviewer_hub_dashboard(request):
    """
    بوابة فريق الخبراء والمحكمين الخارجيين (رئيس الفريق: 4 أقسام | عضو الفريق: 3 أقسام).
    محصورة حصراً بدور EXTERNAL_REVIEWER (أو مدير النظام).
    """
    if not _is_reviewer_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة فريق الخبراء والمحكمين الخارجيين مخصصة حصراً للمحكمين والخبراء الخارجيين."
        )

    user = request.user
    prog_ind_cnt = StandardIndicator.objects.filter(category__track=AccreditationTrackType.PROGRAMMATIC).count()
    med_ind_cnt = StandardIndicator.objects.filter(category__track=AccreditationTrackType.MEDICAL_PROGRAMMATIC).count()
    track_indicator_counts = {
        AccreditationTrackType.INSTITUTIONAL: StandardIndicator.objects.filter(category__track=AccreditationTrackType.INSTITUTIONAL).count(),
        AccreditationTrackType.PROGRAMMATIC: prog_ind_cnt,
        AccreditationTrackType.MEDICAL_PROGRAMMATIC: med_ind_cnt or prog_ind_cnt,
    }

    raw_chair_apps = AccreditationApplication.objects.filter(
        review_team__chairperson=user
    ).select_related(
        'institution', 'college', 'program__college', 'review_team__chairperson', 'secretariat_hub', 'site_visit'
    ).prefetch_related('review_team__members__user', 'evidences').distinct().order_by('-updated_at')

    raw_member_apps = AccreditationApplication.objects.filter(
        review_team__members__user=user
    ).exclude(
        review_team__chairperson=user
    ).select_related(
        'institution', 'college', 'program__college', 'review_team__chairperson', 'secretariat_hub', 'site_visit'
    ).prefetch_related('review_team__members__user', 'evidences').distinct().order_by('-updated_at')

    chair_entries = [
        _build_reviewer_dossier_entry(a, user, True, track_indicator_counts)
        for a in raw_chair_apps if _is_visible_to_reviewer(a)
    ]
    member_entries = [
        _build_reviewer_dossier_entry(a, user, False, track_indicator_counts)
        for a in raw_member_apps if _is_visible_to_reviewer(a)
    ]

    has_chair_role = len(chair_entries) > 0
    has_member_role = len(member_entries) > 0

    requested_mode = request.GET.get('mode', '').strip().lower()
    if requested_mode == 'chair' and has_chair_role:
        active_mode = 'chair'
    elif requested_mode == 'member' and (has_member_role or not has_chair_role):
        active_mode = 'member'
    else:
        active_mode = 'chair' if has_chair_role else 'member'

    max_sec = 4 if active_mode == 'chair' else 3
    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > max_sec:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    if active_mode == 'chair':
        entries = chair_entries
        pending_coi_badge = sum(1 for e in entries if e['coi_status'] == 'PENDING')
        active_files_badge = sum(1 for e in entries if e['can_access_files'])
        tasks_badge = sum(len(e['all_team_tasks']) for e in entries)
        reports_badge = sum(1 for e in entries if e['can_access_files'])
        sections_meta = [
            {'num': 1, 'title': '1. التكليفات وقائمة الفريق وإقرار النزاهة (COI)', 'icon': 'fa-file-signature', 'badge': pending_coi_badge, 'total': len(entries)},
            {'num': 2, 'title': '2. التقييم الذاتي والشواهد وخطة الزيارة والروباركس', 'icon': 'fa-book-open-reader', 'badge': 0, 'total': active_files_badge},
            {'num': 3, 'title': '3. توزيع المهام على أعضاء الفريق واستلام تقاريرهم', 'icon': 'fa-list-check', 'badge': 0, 'total': tasks_badge},
            {'num': 4, 'title': '4. الزيارة الميدانية ورفع التقارير للسكرتارية (القسم 3)', 'icon': 'fa-file-shield', 'badge': 0, 'total': reports_badge},
        ]
        all_my_member_tasks = []
    else:
        entries = member_entries
        pending_coi_badge = sum(1 for e in entries if e['coi_status'] == 'PENDING')
        active_files_badge = sum(1 for e in entries if e['can_access_files'])
        all_my_member_tasks = list(
            ReviewerTaskAssignment.objects.filter(assigned_to=user)
            .select_related('application__institution', 'assigned_by', 'standard_category')
            .prefetch_related('standard_categories', 'assigned_indicators')
            .order_by('-created_at')
        )
        for mt in all_my_member_tasks:
            mt.target_indicators_list = list(mt.get_target_indicators())
            mt.works_list = mt.get_works_list()
        pending_tasks_badge = sum(1 for t in all_my_member_tasks if t.status == ReviewerTaskAssignment.TaskStatus.ASSIGNED)
        sections_meta = [
            {'num': 1, 'title': '1. التكليفات الواردة وإقرار النزاهة (COI)', 'icon': 'fa-file-signature', 'badge': pending_coi_badge, 'total': len(entries)},
            {'num': 2, 'title': '2. التقييم الذاتي والشواهد واستمارة التقييم (Rubrics)', 'icon': 'fa-star-half-stroke', 'badge': 0, 'total': active_files_badge},
            {'num': 3, 'title': '3. مهامي المسندة من رئيس الفريق ورفع تقاريرها', 'icon': 'fa-clipboard-list', 'badge': pending_tasks_badge, 'total': len(all_my_member_tasks)},
        ]

    from apps.standards.models import RubricEvaluationLevel
    context = {
        'active_mode': active_mode,
        'active_section': active_section,
        'has_chair_role': has_chair_role,
        'has_member_role': has_member_role,
        'chair_count': len(chair_entries),
        'member_count': len(member_entries),
        'sections_meta': sections_meta,
        'entries': entries,
        'all_my_member_tasks': all_my_member_tasks,
        'score_levels': RubricEvaluationLevel.choices,
    }
    return render(request, 'dashboard/roles/reviewer_hub.html', context)
