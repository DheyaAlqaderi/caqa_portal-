"""
Grievance & Appeals Registry — Views
سجل التظلمات والطعون الأكاديمية — طبقة العرض
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q, Count
from django.http import Http404

from apps.grievances.models import (
    GrievanceAppeal,
    GrievanceLegalReview,
    GrievanceCommittee,
    GrievanceCommitteeMember,
    GrievanceVote,
)
from apps.grievances.services import (
    submit_grievance_petition,
    conduct_legal_admissibility_review,
    form_grievance_committee,
    declare_committee_member_coi,
    submit_committee_report,
    cast_board_vote,
    finalize_council_ruling,
    get_eligible_committee_members,
    check_statutory_deadline,
    transition_grievance_status,
    save_grievance_draft,
    submit_grievance_draft,
    discard_grievance_draft,
)
from apps.grievances.permissions import (
    grievance_access_required,
    grievance_submit_required,
    legal_review_required,
    committee_formation_required,
    coi_gate_required,
    board_vote_required,
    final_ruling_required,
    _tenant_owns_grievance,
)
from apps.decisions.models import AccreditationDecision
from apps.accounts.models import User

# ---------------------------------------------------------------------------
# Role groups (must match accounts.permissions constants)
# ---------------------------------------------------------------------------
_CHAIRMAN_ROLES = ('COUNCIL_CHAIRMAN', 'COUNCIL_VICE_CHAIRMAN')
_BOARD_ROLES = ('BOARD_MEMBER', 'COUNCIL_CHAIRMAN', 'COUNCIL_VICE_CHAIRMAN')
_LEGAL_ROLES = ('LEGAL_DIRECTOR',)
_SECRETARIAT_ROLES = ('SECRETARY_GENERAL', 'DG_ACCREDITATION', 'TECHNICAL_SECRETARIAT')
_INSTITUTION_ROLES = ('UNIVERSITY_PRESIDENT', 'INSTITUTION_OFFICER')


def _user_role(request):
    return getattr(request.user, 'role', None)


# ---------------------------------------------------------------------------
# View 1: Grievance Registry List
# ---------------------------------------------------------------------------
@login_required
@grievance_access_required
def grievances_list(request):
    role = _user_role(request)

    qs = GrievanceAppeal.objects.select_related(
        'institution', 'decision', 'submitted_by'
    )

    # Tenant isolation: university roles see only their institution's grievances.
    # Drafts have no legal existence yet, so only the institution sees them.
    is_institution = role in _INSTITUTION_ROLES
    if is_institution:
        inst = getattr(request.user, 'institution', None)
        if inst:
            qs = qs.filter(institution=inst)
        else:
            qs = qs.none()
    else:
        qs = qs.exclude(status=GrievanceAppeal.AppealStatus.DRAFT)

    # Status filter from query param
    status_filter = request.GET.get('status', '')
    if status_filter:
        qs = qs.filter(status=status_filter)

    # Search
    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(
            Q(grievance_number__icontains=q) |
            Q(institution__name__icontains=q)
        )

    # Stats for header cards
    all_qs = GrievanceAppeal.objects.all()
    if is_institution:
        inst = getattr(request.user, 'institution', None)
        all_qs = all_qs.filter(institution=inst) if inst else all_qs.none()
    drafts_count = all_qs.filter(status=GrievanceAppeal.AppealStatus.DRAFT).count()
    all_qs = all_qs.exclude(status=GrievanceAppeal.AppealStatus.DRAFT)

    stats = {
        'drafts': drafts_count,
        'total': all_qs.count(),
        'submitted': all_qs.filter(status='SUBMITTED').count(),
        'under_legal': all_qs.filter(status='UNDER_LEGAL_REVIEW').count(),
        'committee': all_qs.filter(status__in=[
            'COMMITTEE_ASSIGNED', 'UNDER_COMMITTEE_INVESTIGATION'
        ]).count(),
        'referred_council': all_qs.filter(status='REFERRED_TO_COUNCIL').count(),
        'finalized': all_qs.filter(is_closed=True).count(),
    }

    # Decisions the institution may appeal (own institution only)
    appealable_decisions = []
    if is_institution:
        inst = getattr(request.user, 'institution', None)
        if inst:
            drafts = {}
            filed = {}
            for g in GrievanceAppeal.objects.filter(institution=inst).order_by('pk'):
                if g.status == GrievanceAppeal.AppealStatus.DRAFT:
                    drafts[g.decision_id] = g
                else:
                    filed[g.decision_id] = g
            for d in (AccreditationDecision.objects
                      .filter(application__institution=inst)
                      .order_by('-decision_date')):
                appealable_decisions.append({
                    'decision': d,
                    'deadline': check_statutory_deadline(d),
                    'draft': drafts.get(d.pk),
                    'filed': filed.get(d.pk),
                })

    return render(request, 'grievances/list.html', {
        'appealable_decisions': appealable_decisions,
        'grievances': qs.order_by('-submission_date'),
        'stats': stats,
        'status_choices': GrievanceAppeal.AppealStatus.choices,
        'active_status': status_filter,
        'query': q,
        'role': role,
        'is_institution': is_institution,
        'is_president': role == 'UNIVERSITY_PRESIDENT',
        'is_chairman': role in _CHAIRMAN_ROLES,
        'is_legal': role in _LEGAL_ROLES,
        'is_board': role in _BOARD_ROLES,
    })


# ---------------------------------------------------------------------------
# View 2: Petition Submission Form (UNIVERSITY_PRESIDENT only)
# ---------------------------------------------------------------------------
@login_required
@grievance_submit_required
def petition_submit(request, decision_pk):
    decision = get_object_or_404(AccreditationDecision, pk=decision_pk)

    # Tenant guard
    inst = getattr(request.user, 'institution', None)
    if decision.application.institution != inst:
        raise Http404

    deadline_data = check_statutory_deadline(decision)

    if request.method == 'POST':
        # Collect form data
        ground_category = request.POST.get('ground_category', '').strip()
        petition_summary = request.POST.get('petition_summary', '').strip()
        petition_document = request.FILES.get('petition_document')
        fee_receipt = request.FILES.get('fee_receipt_document')
        evidence_zip = request.FILES.get('supporting_evidence_zip')

        if not ground_category or not petition_summary or not petition_document or not fee_receipt:
            messages.error(request, 'يرجى استكمال جميع الحقول الإلزامية وإرفاق الوثائق المطلوبة.')
        else:
            try:
                grievance = submit_grievance_petition(
                    submitter=request.user,
                    decision=decision,
                    ground_category=ground_category,
                    petition_summary=petition_summary,
                    petition_document=petition_document,
                    fee_receipt_document=fee_receipt,
                    supporting_evidence_zip=evidence_zip,
                )
                messages.success(
                    request,
                    f'تم قيد عريضة التظلم بنجاح برقم مرجعي: {grievance.grievance_number}'
                )
                return redirect('grievances:detail', pk=grievance.pk)
            except PermissionError as e:
                messages.error(request, str(e))
            except ValueError as e:
                messages.error(request, str(e))

    return render(request, 'grievances/petition_form.html', {
        'decision': decision,
        'deadline_data': deadline_data,
        'ground_choices': GrievanceAppeal.GroundCategory.choices,
    })


# ---------------------------------------------------------------------------
# View 2b: Petition Drafts (Quality Dean prepares, President submits)
# ---------------------------------------------------------------------------
def _institution_role_or_403(request):
    if _user_role(request) not in _INSTITUTION_ROLES:
        messages.error(request, 'إعداد مسودات التظلم مقتصر على عميد مركز الجودة ورئيس الجامعة بالمؤسسة.')
        return False
    return True


def _get_own_draft(request, pk):
    grievance = get_object_or_404(
        GrievanceAppeal.objects.select_related('decision', 'institution', 'prepared_by'), pk=pk
    )
    if grievance.institution_id != getattr(request.user, 'institution_id', None):
        raise Http404
    return grievance


@login_required
def draft_create(request, decision_pk):
    if not _institution_role_or_403(request):
        return redirect('grievances:list')
    decision = get_object_or_404(AccreditationDecision, pk=decision_pk)
    if decision.application.institution_id != getattr(request.user, 'institution_id', None):
        raise Http404

    existing = GrievanceAppeal.objects.filter(
        decision=decision, status=GrievanceAppeal.AppealStatus.DRAFT
    ).first()
    if existing:
        messages.info(request, 'توجد مسودة قائمة على هذا القرار، يمكنكم استكمالها هنا.')
        return redirect('grievances:draft_edit', pk=existing.pk)

    return _draft_form(request, decision=decision, draft=None)


@login_required
def draft_edit(request, pk):
    if not _institution_role_or_403(request):
        return redirect('grievances:list')
    draft = _get_own_draft(request, pk)
    if draft.status != GrievanceAppeal.AppealStatus.DRAFT:
        messages.info(request, 'هذه العريضة مقدمة رسمياً ولا يمكن تعديلها.')
        return redirect('grievances:detail', pk=draft.pk)
    return _draft_form(request, decision=draft.decision, draft=draft)


def _draft_form(request, *, decision, draft):
    is_president = _user_role(request) == 'UNIVERSITY_PRESIDENT'
    if request.method == 'POST':
        ground_category = request.POST.get('ground_category', '').strip()
        petition_summary = request.POST.get('petition_summary', '').strip()
        submit_now = request.POST.get('action') == 'submit' and is_president
        if not ground_category or not petition_summary:
            messages.error(request, 'يرجى اختيار تصنيف الطعن وكتابة ملخص الأسباب لحفظ المسودة.')
        else:
            try:
                draft = save_grievance_draft(
                    author=request.user,
                    decision=decision,
                    ground_category=ground_category,
                    petition_summary=petition_summary,
                    petition_document=request.FILES.get('petition_document'),
                    fee_receipt_document=request.FILES.get('fee_receipt_document'),
                    supporting_evidence_zip=request.FILES.get('supporting_evidence_zip'),
                    draft=draft,
                )
                if submit_now:
                    submit_grievance_draft(submitter=request.user, grievance=draft)
                    messages.success(request, f'تم قيد عريضة التظلم رسمياً برقم مرجعي: {draft.grievance_number}')
                else:
                    messages.success(request, 'تم حفظ مسودة التظلم. لا يترتب عليها أي أثر قانوني قبل تقديمها رسمياً من رئيس الجامعة.')
                return redirect('grievances:detail', pk=draft.pk)
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))
                if draft is not None and draft.pk:
                    draft.refresh_from_db()

    return render(request, 'grievances/petition_form.html', {
        'decision': decision,
        'deadline_data': check_statutory_deadline(decision),
        'ground_choices': GrievanceAppeal.GroundCategory.choices,
        'draft_mode': True,
        'draft': draft,
        'is_president': is_president,
    })


@login_required
def draft_submit(request, pk):
    if request.method != 'POST':
        return redirect('grievances:detail', pk=pk)
    draft = _get_own_draft(request, pk)
    try:
        submit_grievance_draft(submitter=request.user, grievance=draft)
        messages.success(request, f'تم قيد عريضة التظلم رسمياً برقم مرجعي: {draft.grievance_number}')
    except (PermissionError, ValueError) as e:
        messages.error(request, str(e))
    return redirect('grievances:detail', pk=draft.pk)


@login_required
def draft_discard(request, pk):
    if request.method != 'POST':
        return redirect('grievances:detail', pk=pk)
    draft = _get_own_draft(request, pk)
    try:
        discard_grievance_draft(user=request.user, grievance=draft)
        messages.success(request, 'تم حذف مسودة التظلم.')
        return redirect('grievances:list')
    except (PermissionError, ValueError) as e:
        messages.error(request, str(e))
        return redirect('grievances:detail', pk=pk)


# ---------------------------------------------------------------------------
# View 3: Grievance Detail (read-only for all authorized roles)
# ---------------------------------------------------------------------------
@login_required
@grievance_access_required
def grievance_detail(request, pk):
    grievance = get_object_or_404(
        GrievanceAppeal.objects.select_related(
            'institution', 'decision', 'submitted_by', 'resolved_by'
        ),
        pk=pk
    )

    role = _user_role(request)
    # Tenant guard
    if role in _INSTITUTION_ROLES:
        if not _tenant_owns_grievance(request.user, grievance):
            raise Http404
    elif grievance.status == GrievanceAppeal.AppealStatus.DRAFT:
        raise Http404

    legal_review = GrievanceLegalReview.objects.filter(
        grievance=grievance
    ).select_related('reviewed_by').first()

    committee = GrievanceCommittee.objects.filter(
        grievance=grievance
    ).select_related('chairperson').first()

    committee_members = []
    if committee:
        committee_members = GrievanceCommitteeMember.objects.filter(
            committee=committee
        ).select_related('user')

    votes = GrievanceVote.objects.filter(
        grievance=grievance
    ).select_related('voter')

    # My committee membership (if applicable)
    my_membership = None
    if committee:
        my_membership = GrievanceCommitteeMember.objects.filter(
            committee=committee, user=request.user
        ).first()

    # My vote
    my_vote = votes.filter(voter=request.user).first()

    return render(request, 'grievances/detail.html', {
        'grievance': grievance,
        'legal_review': legal_review,
        'committee': committee,
        'committee_members': committee_members,
        'votes': votes,
        'my_membership': my_membership,
        'my_vote': my_vote,
        'role': role,
        'is_institution': role in _INSTITUTION_ROLES,
        'is_president': role == 'UNIVERSITY_PRESIDENT',
        'is_draft': grievance.status == GrievanceAppeal.AppealStatus.DRAFT,
        'is_chairman': role in _CHAIRMAN_ROLES,
        'is_legal': role in _LEGAL_ROLES,
        'is_board': role in _BOARD_ROLES,
    })


# ---------------------------------------------------------------------------
# View 4: Legal Admissibility Review (LEGAL_DIRECTOR)
# ---------------------------------------------------------------------------
@login_required
@legal_review_required
def legal_review(request, pk):
    grievance = get_object_or_404(GrievanceAppeal, pk=pk)

    # Auto-transition SUBMITTED → UNDER_LEGAL_REVIEW on first GET
    if grievance.status == GrievanceAppeal.AppealStatus.SUBMITTED:
        try:
            transition_grievance_status(
                grievance=grievance,
                actor=request.user,
                new_status='UNDER_LEGAL_REVIEW',
                notes='فتح ملف التظلم للفحص القانوني الشكلي',
            )
        except Exception:
            pass

    existing_review = GrievanceLegalReview.objects.filter(
        grievance=grievance
    ).first()

    if request.method == 'POST':
        standing_verified = request.POST.get('standing_verified') == '1'
        deadline_verified = request.POST.get('deadline_verified') == '1'
        documents_complete = request.POST.get('documents_complete') == '1'
        recommendation = request.POST.get('recommendation', '').strip()
        legal_notes = request.POST.get('legal_notes', '').strip()

        if not recommendation:
            messages.error(request, 'يجب تحديد التوصية (القبول أو الرفض الشكلي).')
        else:
            try:
                conduct_legal_admissibility_review(
                    legal_director=request.user,
                    grievance=grievance,
                    standing_verified=standing_verified,
                    deadline_verified=deadline_verified,
                    documents_complete=documents_complete,
                    admissibility_recommendation=recommendation,
                    legal_notes=legal_notes,
                )
                messages.success(request, 'تم إتمام الفحص القانوني الشكلي وتسجيل التوصية بنجاح.')
                return redirect('grievances:detail', pk=grievance.pk)
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))

    return render(request, 'grievances/legal_review.html', {
        'grievance': grievance,
        'existing_review': existing_review,
        'recommendation_choices': GrievanceLegalReview.Recommendation.choices,
    })


# ---------------------------------------------------------------------------
# View 5: Committee Formation (COUNCIL_CHAIRMAN)
# ---------------------------------------------------------------------------
@login_required
@committee_formation_required
def form_committee(request, pk):
    grievance = get_object_or_404(GrievanceAppeal, pk=pk)
    eligible = get_eligible_committee_members(grievance)

    if request.method == 'POST':
        chairperson_id = request.POST.get('chairperson_id')
        member_ids = request.POST.getlist('member_ids')

        if not chairperson_id:
            messages.error(request, 'يجب تعيين رئيس للجنة التظلمات.')
        else:
            try:
                chairperson = User.objects.get(pk=chairperson_id)
                form_grievance_committee(
                    chairman_user=request.user,
                    grievance=grievance,
                    chairperson_user=chairperson,
                    member_pks=[int(m) for m in member_ids if str(m).isdigit()],
                )
                messages.success(request, 'تم تشكيل لجنة التظلمات المستقلة بنجاح وإشعار الأعضاء.')
                return redirect('grievances:detail', pk=grievance.pk)
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))

    return render(request, 'grievances/form_committee.html', {
        'grievance': grievance,
        'eligible_members': eligible,
    })


# ---------------------------------------------------------------------------
# View 6: COI Declaration (Committee Members)
# ---------------------------------------------------------------------------
@login_required
def coi_declaration(request, pk):
    grievance = get_object_or_404(GrievanceAppeal, pk=pk)
    committee = get_object_or_404(GrievanceCommittee, grievance=grievance)
    membership = get_object_or_404(
        GrievanceCommitteeMember,
        committee=committee,
        user=request.user
    )
    all_members = GrievanceCommitteeMember.objects.filter(
        committee=committee
    ).select_related('user')

    if request.method == 'POST':
        coi_statement = request.POST.get('coi_statement', '').strip()
        confirmed = request.POST.get('confirmed') == '1'
        if not confirmed:
            messages.error(request, 'يجب تأكيد الإقرار بعدم التعارض لإكمال الإجراء.')
        else:
            try:
                declare_committee_member_coi(
                    committee_member_record=membership,
                    coi_statement=coi_statement,
                )
                messages.success(request, 'تم توقيع إقرار عدم التعارض بنجاح. يمكنك الآن الوصول لمساحة عمل اللجنة.')
                return redirect('grievances:workspace', pk=grievance.pk)
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))

    return render(request, 'grievances/coi_declaration.html', {
        'grievance': grievance,
        'committee': committee,
        'membership': membership,
        'all_members': all_members,
    })


# ---------------------------------------------------------------------------
# View 7: Committee Investigation Workspace (COI-gated)
# ---------------------------------------------------------------------------
@login_required
@coi_gate_required
def committee_workspace(request, pk):
    grievance = get_object_or_404(GrievanceAppeal, pk=pk)
    committee = get_object_or_404(GrievanceCommittee, grievance=grievance)
    all_members = GrievanceCommitteeMember.objects.filter(
        committee=committee
    ).select_related('user')

    my_membership = GrievanceCommitteeMember.objects.filter(
        committee=committee, user=request.user
    ).first()

    is_chairperson = (
        my_membership and
        my_membership.role_in_committee == GrievanceCommitteeMember.MemberRole.CHAIRPERSON
    )

    if request.method == 'POST' and is_chairperson:
        recommendation = request.POST.get('committee_recommendation', '').strip()
        reasoned_opinion = request.POST.get('reasoned_opinion', '').strip()
        report_doc = request.FILES.get('committee_report_document')

        if not recommendation or not reasoned_opinion:
            messages.error(request, 'يرجى استكمال توصية اللجنة والرأي المسبب.')
        else:
            try:
                submit_committee_report(
                    submitter=request.user,
                    committee=committee,
                    recommendation=recommendation,
                    reasoned_opinion=reasoned_opinion,
                    report_document=report_doc,
                )
                messages.success(request, 'تم إيداع تقرير وتوصية اللجنة وإحالته للمجلس.')
                return redirect('grievances:detail', pk=grievance.pk)
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))

    return render(request, 'grievances/committee_workspace.html', {
        'grievance': grievance,
        'committee': committee,
        'all_members': all_members,
        'my_membership': my_membership,
        'is_chairperson': is_chairperson,
        'recommendation_choices': GrievanceCommittee.CommitteeRecommendation.choices,
    })


# ---------------------------------------------------------------------------
# View 8: Council Vote & Final Ruling (BOARD_MEMBER / CHAIRMAN)
# ---------------------------------------------------------------------------
@login_required
@grievance_access_required
def council_vote(request, pk):
    role = _user_role(request)
    if role not in _BOARD_ROLES:
        messages.error(request, 'ليس لديك صلاحية الوصول لقاعة التصويت.')
        return redirect('grievances:list')

    grievance = get_object_or_404(GrievanceAppeal, pk=pk)

    votes = GrievanceVote.objects.filter(
        grievance=grievance
    ).select_related('voter')

    my_vote = votes.filter(voter=request.user).first()
    total_votes = votes.count()
    tally = []
    for value, label in GrievanceVote.VoteChoice.choices:
        count = votes.filter(vote_choice=value).count()
        tally.append({
            'value': value,
            'label': label,
            'count': count,
            'pct': round(count * 100 / total_votes) if total_votes else 0,
        })
    committee = GrievanceCommittee.objects.filter(grievance=grievance).first()

    if request.method == 'POST':
        action = request.POST.get('action', '')

        if action == 'vote' and not my_vote:
            vote_choice = request.POST.get('vote_choice', '').strip()
            justification = request.POST.get('justification', '').strip()
            if not vote_choice:
                messages.error(request, 'يجب اختيار قرار التصويت.')
            else:
                try:
                    cast_board_vote(
                        voter=request.user,
                        grievance=grievance,
                        vote_choice=vote_choice,
                        justification=justification,
                    )
                    messages.success(request, 'تم تسجيل صوتك في مداولات المجلس.')
                    return redirect('grievances:council_vote', pk=grievance.pk)
                except (PermissionError, ValueError) as e:
                    messages.error(request, str(e))

        elif action == 'finalize' and role in _CHAIRMAN_ROLES:
            final_decree_number = request.POST.get('final_decree_number', '').strip()
            final_resolution_notes = request.POST.get('final_resolution_notes', '').strip()
            if not final_decree_number or not final_resolution_notes:
                messages.error(request, 'يجب إدخال رقم قرار المجلس والحيثيات.')
            else:
                try:
                    finalize_council_ruling(
                        chairman=request.user,
                        grievance=grievance,
                        final_decree_number=final_decree_number,
                        final_resolution_notes=final_resolution_notes,
                    )
                    messages.success(
                        request,
                        'صدر قرار المجلس النهائي في شأن التظلم وأُبلغت جميع الأطراف.'
                    )
                    return redirect('grievances:detail', pk=grievance.pk)
                except (PermissionError, ValueError) as e:
                    messages.error(request, str(e))

    return render(request, 'grievances/council_vote.html', {
        'grievance': grievance,
        'votes': votes,
        'my_vote': my_vote,
        'tally': tally,
        'total_votes': total_votes,
        'committee': committee,
        'role': role,
        'is_chairman': role in _CHAIRMAN_ROLES,
        'vote_choices': GrievanceVote.VoteChoice.choices,
    })
