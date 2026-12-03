"""
Grievances & Appeals Registry — Service / Workflow Engine
(محرك سير العمل وطبقة الخدمات لسجل التظلمات والطعون الأكاديمية)

Handles all state transitions, 30-day deadline enforcement,
independence/COI checks, automated post-ruling side-effects,
and audit trail creation.
"""
from datetime import timedelta
from django.utils import timezone
from django.db import transaction
from django.contrib.auth import get_user_model

User = get_user_model()


# ──────────────────────────────────────────────────────────────────────────────
# 1. AUTO-NUMBER GENERATOR
# ──────────────────────────────────────────────────────────────────────────────

def generate_grievance_number() -> str:
    """Auto-generates a sequential grievance reference in the form GRV-YYYY-NNNN."""
    from apps.grievances.models import GrievanceAppeal
    year = timezone.localdate().year
    prefix = f"GRV-{year}-"
    last = (
        GrievanceAppeal.objects
        .filter(grievance_number__startswith=prefix)
        .order_by('grievance_number')
        .last()
    )
    if last:
        try:
            seq = int(last.grievance_number.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1
    return f"{prefix}{seq:04d}"


# ──────────────────────────────────────────────────────────────────────────────
# 2. 30-DAY STATUTORY DEADLINE CHECK
# ──────────────────────────────────────────────────────────────────────────────

def check_statutory_deadline(decision) -> dict:
    """
    Returns a dict with:
      - within_deadline (bool)
      - days_elapsed (int)
      - days_remaining (int)
      - decision_date (date)
      - deadline_date (date)
    """
    decision_date = decision.decision_date
    deadline_date = decision_date + timedelta(days=30)
    today = timezone.localdate()
    days_elapsed = (today - decision_date).days
    days_remaining = (deadline_date - today).days
    return {
        'within_deadline': days_elapsed <= 30,
        'days_elapsed': days_elapsed,
        'days_remaining': max(0, days_remaining),
        'days_elapsed_pct': min(100, max(0, round(days_elapsed * 100 / 30))),
        'decision_date': decision_date,
        'deadline_date': deadline_date,
    }


# ──────────────────────────────────────────────────────────────────────────────
# 3. GRIEVANCE SUBMISSION SERVICE
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def submit_grievance_petition(
    *,
    submitter,
    decision,
    ground_category: str,
    petition_summary: str,
    petition_document,
    fee_receipt_document,
    supporting_evidence_zip=None,
) -> 'apps.grievances.models.GrievanceAppeal':
    """
    Creates and submits a grievance petition.
    Hard-blocks INSTITUTION_OFFICER; only UNIVERSITY_PRESIDENT allowed.
    Calculates 30-day deadline automatically.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import send_notification, record_audit_log

    # ── RBAC Hard Gate ────────────────────────────────────────────────────────
    if submitter.role != User.Roles.UNIVERSITY_PRESIDENT:
        raise PermissionError(
            "يقتصر حق تقديم عرائض التظلمات حصراً على رئيس الجامعة أو المفوض القانوني الرسمي. "
            "لا يجوز لعميد الجودة أو أي موظف آخر تقديم الطعن نيابةً عن المؤسسة."
        )

    institution = submitter.institution
    if not institution:
        raise ValueError("حساب رئيس الجامعة غير مرتبط بأي مؤسسة تعليمية في النظام.")

    # Confirm institution matches decision
    if decision.application.institution_id != institution.pk:
        raise PermissionError("لا يمكن تقديم طعن على قرار لا يخص مؤسستك التعليمية.")

    # ── Deadline Computation ──────────────────────────────────────────────────
    deadline_data = check_statutory_deadline(decision)

    grievance = GrievanceAppeal.objects.create(
        grievance_number=generate_grievance_number(),
        institution=institution,
        decision=decision,
        submitted_by=submitter,
        prepared_by=submitter,
        submission_date=timezone.now(),
        is_within_statutory_deadline=deadline_data['within_deadline'],
        days_elapsed_at_submission=deadline_data['days_elapsed'],
        ground_category=ground_category,
        petition_summary=petition_summary,
        petition_document=petition_document,
        fee_receipt_document=fee_receipt_document,
        supporting_evidence_zip=supporting_evidence_zip,
        status=GrievanceAppeal.AppealStatus.SUBMITTED,
    )

    # ── Audit Log ─────────────────────────────────────────────────────────────
    record_audit_log(
        user=submitter,
        action='GRIEVANCE_SUBMITTED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"تم قيد عريضة تظلم رسمية برقم ({grievance.grievance_number}) "
            f"من مؤسسة ({institution.name}) على القرار ({decision.decree_number}). "
            f"الأيام المنقضية منذ القرار: {deadline_data['days_elapsed']} يوماً. "
            f"{'مستوف للمهلة القانونية.' if deadline_data['within_deadline'] else 'تجاوز المهلة القانونية — يستلزم فحصاً قانونياً.'}"
        ),
    )

    # ── Dispatch Notifications ────────────────────────────────────────────────
    _notify_grievance_stakeholders(grievance, event='SUBMITTED')

    return grievance


# ──────────────────────────────────────────────────────────────────────────────
# 3b. PETITION DRAFTS  (Quality Dean prepares → University President submits)
# ──────────────────────────────────────────────────────────────────────────────

DRAFT_AUTHOR_ROLES = (User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT)


def _assert_institution_owns_decision(user, decision):
    institution = getattr(user, 'institution', None)
    if not institution:
        raise ValueError("حسابكم غير مرتبط بأي مؤسسة تعليمية في النظام.")
    if decision.application.institution_id != institution.pk:
        raise PermissionError("لا يمكن إعداد تظلم على قرار لا يخص مؤسستكم التعليمية.")
    return institution


def _display_name(user):
    if not user:
        return 'غير محدد'
    return user.get_full_name() or user.username


@transaction.atomic
def save_grievance_draft(
    *,
    author,
    decision,
    ground_category: str,
    petition_summary: str,
    petition_document=None,
    fee_receipt_document=None,
    supporting_evidence_zip=None,
    draft=None,
) -> 'apps.grievances.models.GrievanceAppeal':
    """
    Creates or updates a petition DRAFT. Allowed for the institution's Quality
    Dean (INSTITUTION_OFFICER) and the University President. A draft has no
    legal effect: it is visible only to the institution and carries a
    temporary reference until the President submits it officially.
    """
    import uuid
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import send_notification, record_audit_log

    if author.role not in DRAFT_AUTHOR_ROLES:
        raise PermissionError("إعداد مسودات التظلم مقتصر على عميد مركز الجودة ورئيس الجامعة بالمؤسسة.")

    institution = _assert_institution_owns_decision(author, decision)
    is_new = draft is None

    if is_new:
        if GrievanceAppeal.objects.filter(
            decision=decision, status=GrievanceAppeal.AppealStatus.DRAFT
        ).exists():
            raise ValueError("توجد مسودة تظلم قائمة على هذا القرار. يرجى تعديلها بدلاً من إنشاء مسودة جديدة.")
        draft = GrievanceAppeal(
            grievance_number=f"DRAFT-{uuid.uuid4().hex[:10].upper()}",
            institution=institution,
            decision=decision,
            submitted_by=author,
            prepared_by=author,
            status=GrievanceAppeal.AppealStatus.DRAFT,
        )
    else:
        if draft.status != GrievanceAppeal.AppealStatus.DRAFT:
            raise ValueError("لا يمكن تعديل العريضة بعد تقديمها رسمياً.")
        if draft.institution_id != institution.pk:
            raise PermissionError("هذه المسودة لا تخص مؤسستكم.")

    draft.ground_category = ground_category
    draft.petition_summary = petition_summary
    if petition_document:
        draft.petition_document = petition_document
    if fee_receipt_document:
        draft.fee_receipt_document = fee_receipt_document
    if supporting_evidence_zip:
        draft.supporting_evidence_zip = supporting_evidence_zip
    draft.save()

    record_audit_log(
        user=author,
        action='GRIEVANCE_DRAFT_SAVED',
        target_model='GrievanceAppeal',
        target_id=draft.pk,
        details=(
            f"{'إنشاء' if is_new else 'تحديث'} مسودة تظلم ({draft.grievance_number}) "
            f"لمؤسسة ({institution.name}) على القرار ({decision.decree_number}) "
            f"بواسطة ({_display_name(author)})."
        ),
    )

    if is_new and author.role == User.Roles.INSTITUTION_OFFICER:
        for president in User.objects.filter(
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=institution, is_active=True
        ):
            send_notification(
                user=president,
                title="مسودة تظلم بانتظار مراجعتكم واعتمادكم",
                message=(
                    f"أعدّ عميد مركز الجودة ({_display_name(author)}) مسودة تظلم "
                    f"على القرار ({decision.decree_number}). التقديم الرسمي من صلاحيتكم حصراً."
                ),
                url=f"/grievances/{draft.pk}/",
            )
    return draft


@transaction.atomic
def submit_grievance_draft(*, submitter, grievance) -> 'apps.grievances.models.GrievanceAppeal':
    """
    The University President reviews a draft and files it officially:
    assigns the official reference, stamps the submission date and the
    statutory-deadline check, and moves DRAFT -> SUBMITTED.
    """
    from apps.grievances.models import GrievanceAppeal

    if submitter.role != User.Roles.UNIVERSITY_PRESIDENT:
        raise PermissionError(
            "يقتصر حق التقديم الرسمي لعرائض التظلمات على رئيس الجامعة بصفته الممثل القانوني للمؤسسة."
        )
    _assert_institution_owns_decision(submitter, grievance.decision)
    if grievance.status != GrievanceAppeal.AppealStatus.DRAFT:
        raise ValueError("هذه العريضة مقدمة رسمياً بالفعل.")

    missing = []
    if not grievance.ground_category:
        missing.append('تصنيف الطعن')
    if not (grievance.petition_summary or '').strip():
        missing.append('ملخص الأسباب')
    if not grievance.petition_document:
        missing.append('العريضة الموقعة')
    if not grievance.fee_receipt_document:
        missing.append('سند سداد الرسوم')
    if missing:
        raise ValueError("لا يمكن التقديم الرسمي قبل استكمال: " + '، '.join(missing) + '.')

    deadline_data = check_statutory_deadline(grievance.decision)
    grievance.grievance_number = generate_grievance_number()
    grievance.submitted_by = submitter
    grievance.submission_date = timezone.now()
    grievance.is_within_statutory_deadline = deadline_data['within_deadline']
    grievance.days_elapsed_at_submission = deadline_data['days_elapsed']
    grievance.save()

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.SUBMITTED,
        actor=submitter,
        notes=(
            f"تقديم رسمي من رئيس الجامعة لمسودة أعدّها ({_display_name(grievance.prepared_by)}). "
            f"الأيام المنقضية منذ القرار: {deadline_data['days_elapsed']} يوماً."
        ),
    )
    return grievance


@transaction.atomic
def discard_grievance_draft(*, user, grievance) -> None:
    """Deletes a DRAFT petition and its uploaded files. Institution roles only."""
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if user.role not in DRAFT_AUTHOR_ROLES or user.institution_id != grievance.institution_id:
        raise PermissionError("لا تملكون صلاحية حذف هذه المسودة.")
    if grievance.status != GrievanceAppeal.AppealStatus.DRAFT:
        raise ValueError("لا يمكن حذف عريضة مقدمة رسمياً.")

    number, pk = grievance.grievance_number, grievance.pk
    for f in (grievance.petition_document, grievance.fee_receipt_document, grievance.supporting_evidence_zip):
        if f:
            f.delete(save=False)
    grievance.delete()
    record_audit_log(
        user=user,
        action='GRIEVANCE_DRAFT_DISCARDED',
        target_model='GrievanceAppeal',
        target_id=pk,
        details=f"حذف مسودة التظلم ({number}) قبل تقديمها.",
    )


# ──────────────────────────────────────────────────────────────────────────────
# 4. STATE-MACHINE TRANSITION ENGINE
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def transition_grievance_status(
    *,
    grievance,
    new_status: str,
    actor,
    notes: str = '',
) -> None:
    """
    Validates and executes a state-machine transition.
    Raises ValueError on illegal transitions.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    allowed = GrievanceAppeal.VALID_TRANSITIONS.get(grievance.status, [])
    if new_status not in allowed:
        raise ValueError(
            f"الانتقال من الحالة «{grievance.get_status_display()}» "
            f"إلى «{GrievanceAppeal.AppealStatus(new_status).label}» "
            f"غير مسموح به وفق آلية سير العمل القانوني."
        )

    old_status = grievance.status
    grievance.status = new_status

    # Closed terminal states
    if new_status in [
        GrievanceAppeal.AppealStatus.FORMALLY_REJECTED,
        GrievanceAppeal.AppealStatus.FINAL_UPHELD,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
    ]:
        grievance.is_closed = True
        grievance.resolved_at = timezone.now()
        grievance.resolved_by = actor

    grievance.save()

    record_audit_log(
        user=actor,
        action='GRIEVANCE_STATUS_CHANGED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"تحويل حالة التظلم ({grievance.grievance_number}) "
            f"من «{GrievanceAppeal.AppealStatus(old_status).label}» "
            f"إلى «{GrievanceAppeal.AppealStatus(new_status).label}». "
            f"المسؤول: {actor.get_full_name() or actor.username}. "
            f"الملاحظات: {notes or 'لا توجد'}"
        ),
    )

    _notify_grievance_stakeholders(grievance, event=new_status)


# ──────────────────────────────────────────────────────────────────────────────
# 5. LEGAL ADMISSIBILITY REVIEW SERVICE
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def conduct_legal_admissibility_review(
    *,
    grievance,
    legal_director,
    standing_verified: bool,
    deadline_verified: bool,
    documents_complete: bool,
    admissibility_recommendation: str,
    legal_notes: str,
) -> 'apps.grievances.models.GrievanceLegalReview':
    """
    LEGAL_DIRECTOR records formal admissibility examination.
    Automatically transitions grievance status.
    """
    from apps.grievances.models import GrievanceLegalReview, GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if legal_director.role != User.Roles.LEGAL_DIRECTOR:
        raise PermissionError("الفحص القانوني مقتصر حصراً على مدير الشؤون القانونية والطعون.")

    if grievance.status != GrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW:
        raise ValueError("لا يمكن إجراء الفحص القانوني إلا بعد إحالة التظلم لمرحلة الفحص الشكلي.")

    review, _ = GrievanceLegalReview.objects.update_or_create(
        grievance=grievance,
        defaults=dict(
            reviewed_by=legal_director,
            standing_verified=standing_verified,
            deadline_verified=deadline_verified,
            documents_complete=documents_complete,
            admissibility_recommendation=admissibility_recommendation,
            legal_notes=legal_notes,
        )
    )

    # Auto-transition based on recommendation
    from apps.grievances.models import GrievanceLegalReview as GLR
    if admissibility_recommendation == GLR.Recommendation.ACCEPT_FORMALLY:
        new_status = GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED
    else:
        new_status = GrievanceAppeal.AppealStatus.FORMALLY_REJECTED

    transition_grievance_status(
        grievance=grievance,
        new_status=new_status,
        actor=legal_director,
        notes=f"نتيجة الفحص القانوني الشكلي: {review.get_admissibility_recommendation_display()}",
    )

    record_audit_log(
        user=legal_director,
        action='GRIEVANCE_LEGAL_REVIEW_COMPLETED',
        target_model='GrievanceLegalReview',
        target_id=review.pk,
        details=(
            f"أتم مدير الشؤون القانونية الفحص الشكلي للتظلم ({grievance.grievance_number}). "
            f"الصفة القانونية: {'✓' if standing_verified else '✗'} | "
            f"الميعاد: {'✓' if deadline_verified else '✗'} | "
            f"اكتمال الوثائق: {'✓' if documents_complete else '✗'}. "
            f"التوصية: {review.get_admissibility_recommendation_display()}"
        ),
    )
    return review


# ──────────────────────────────────────────────────────────────────────────────
# 6. COMMITTEE FORMATION SERVICE  (Independence Hard Gate)
# ──────────────────────────────────────────────────────────────────────────────

def get_eligible_committee_members(grievance) -> 'QuerySet':
    """
    Returns eligible users for the Independent Grievance Committee.
    Hard-blocks:
      1. Any member who sat on the original ReviewTeam for this application.
      2. Any auditor who participated in a SurveillanceVisit for this decision.
      3. Users from the same institution (tenant isolation).
    """
    from apps.accreditation.models import ReviewTeamMember
    from apps.surveillance.models import SurveillanceVisit

    application = grievance.decision.application
    institution_id = grievance.institution_id

    # Collect disqualified user PKs
    original_reviewer_pks = set(
        ReviewTeamMember.objects
        .filter(team__application=application)
        .values_list('user_id', flat=True)
    )

    surveillance_auditor_pks = set(
        User.objects
        .filter(surveillance_audits__decision=grievance.decision)
        .values_list('pk', flat=True)
    )

    disqualified_pks = original_reviewer_pks | surveillance_auditor_pks

    # Also include any previously blacklisted reviewers for this application
    from apps.grievances.models import BlacklistedReviewerForApplication
    blacklisted_pks = set(
        BlacklistedReviewerForApplication.objects
        .filter(application=application)
        .values_list('reviewer_id', flat=True)
    )
    disqualified_pks |= blacklisted_pks

    return User.objects.filter(
        role__in=[
            User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            User.Roles.EXTERNAL_REVIEWER,
        ],
        is_active=True,
    ).exclude(
        pk__in=disqualified_pks
    ).exclude(
        institution_id=institution_id
    )


@transaction.atomic
def form_grievance_committee(
    *,
    grievance,
    chairman_user,
    chairperson_user,
    member_pks: list,
) -> 'apps.grievances.models.GrievanceCommittee':
    """
    COUNCIL_CHAIRMAN forms the Independent Grievance Committee.
    Enforces eligibility check; raises ValueError if any member is disqualified.
    """
    from apps.grievances.models import GrievanceCommittee, GrievanceCommitteeMember, GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if chairman_user.role not in [User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN, User.Roles.ADMIN]:
        raise PermissionError("تشكيل لجنة التظلمات يقتصر حصراً على رئيس أو نائب رئيس المجلس.")

    if grievance.status != GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED:
        raise ValueError("لا يمكن تشكيل اللجنة إلا بعد القبول الشكلي للتظلم من قبل الشؤون القانونية.")

    eligible_qs = get_eligible_committee_members(grievance)
    eligible_pks = set(eligible_qs.values_list('pk', flat=True))

    all_proposed = set(member_pks) | {chairperson_user.pk}
    disqualified = all_proposed - eligible_pks
    if disqualified:
        names = ', '.join(
            User.objects.filter(pk__in=disqualified).values_list('username', flat=True)
        )
        raise ValueError(
            f"المستخدمون التاليون مستبعدون قانونياً من عضوية لجنة التظلم "
            f"(شاركوا في التقييم الأصلي أو ينتمون للمؤسسة المتظلمة): {names}"
        )

    committee = GrievanceCommittee.objects.create(
        grievance=grievance,
        formed_by=chairman_user,
        chairperson=chairperson_user,
    )

    # Add chairperson as member
    GrievanceCommitteeMember.objects.create(
        committee=committee,
        user=chairperson_user,
        role_in_committee=GrievanceCommitteeMember.MemberRole.CHAIRPERSON,
    )

    # Add other members
    for pk in member_pks:
        if pk == chairperson_user.pk:
            continue
        GrievanceCommitteeMember.objects.create(
            committee=committee,
            user=User.objects.get(pk=pk),
            role_in_committee=GrievanceCommitteeMember.MemberRole.MEMBER,
        )

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED,
        actor=chairman_user,
        notes=f"تم تشكيل لجنة التظلمات المستقلة برئاسة {chairperson_user.get_full_name()}",
    )

    record_audit_log(
        user=chairman_user,
        action='GRIEVANCE_COMMITTEE_FORMED',
        target_model='GrievanceCommittee',
        target_id=committee.pk,
        details=(
            f"تم تشكيل لجنة التظلمات المستقلة للتظلم ({grievance.grievance_number}) "
            f"برئاسة ({chairperson_user.get_full_name()}) "
            f"بقرار من رئيس المجلس ({chairman_user.get_full_name()})."
        ),
    )

    _notify_grievance_stakeholders(grievance, event='COMMITTEE_FORMED')
    return committee


# ──────────────────────────────────────────────────────────────────────────────
# 7. COI DECLARATION SERVICE  (Level 5 Gate)
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def declare_committee_member_coi(
    *,
    committee_member_record,  # GrievanceCommitteeMember instance
    coi_statement: str,
) -> None:
    """
    Records a COI digital declaration for one committee member.
    When ALL members have signed, unlocks the case workspace and
    transitions grievance to UNDER_COMMITTEE_INVESTIGATION.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    member_record = committee_member_record
    member_record.coi_signed = True
    member_record.coi_statement = coi_statement
    member_record.coi_signed_at = timezone.now()
    member_record.save()

    committee = member_record.committee
    all_signed = not committee.members.filter(coi_signed=False).exists()

    if all_signed and not committee.coi_declared:
        committee.coi_declared = True
        committee.coi_declared_at = timezone.now()
        committee.save()

        grievance = committee.grievance
        if grievance.status == GrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED:
            transition_grievance_status(
                grievance=grievance,
                new_status=GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION,
                actor=member_record.user,
                notes="اكتمل توقيع جميع أعضاء اللجنة على إقرارات النزاهة والحياد — فُتح مجال التحقيق.",
            )

    record_audit_log(
        user=member_record.user,
        action='GRIEVANCE_COI_DECLARED',
        target_model='GrievanceCommitteeMember',
        target_id=member_record.pk,
        details=(
            f"وقّع العضو ({member_record.user.get_full_name()}) إقرار النزاهة وعدم تعارض المصالح "
            f"للتظلم ({committee.grievance.grievance_number}). "
            f"اكتمال اللجنة: {'✓ كامل' if all_signed else '⏳ جزئي'}"
        ),
    )


# ──────────────────────────────────────────────────────────────────────────────
# 8. COMMITTEE REPORT SUBMISSION
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def submit_committee_report(
    *,
    committee,
    submitter,
    recommendation: str,
    reasoned_opinion: str,
    report_document=None,
) -> None:
    """
    Committee chairperson submits the final technical report and recommendation.
    Transitions to COMMITTEE_REPORT_SUBMITTED → REFERRED_TO_COUNCIL.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    grievance = committee.grievance

    if submitter.pk != committee.chairperson_id:
        raise PermissionError("رفع تقرير اللجنة مقتصر حصراً على رئيس لجنة التظلمات.")

    if not committee.coi_declared:
        raise PermissionError(
            "لا يمكن رفع تقرير اللجنة قبل اكتمال توقيع كافة أعضاء اللجنة على إقرارات النزاهة."
        )

    committee.committee_recommendation = recommendation
    committee.reasoned_opinion = reasoned_opinion
    committee.submitted_at = timezone.now()
    if report_document:
        committee.committee_report_document = report_document
    committee.save()

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
        actor=submitter,
        notes=f"تقرير اللجنة: {committee.get_committee_recommendation_display()}",
    )

    # Auto-refer to Council
    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL,
        actor=submitter,
        notes="تمت الإحالة التلقائية إلى مجلس الإدارة للمداولة والبت النهائي.",
    )

    record_audit_log(
        user=submitter,
        action='GRIEVANCE_COMMITTEE_REPORT_SUBMITTED',
        target_model='GrievanceCommittee',
        target_id=committee.pk,
        details=(
            f"أودع رئيس لجنة التظلمات ({submitter.get_full_name()}) التقرير النهائي "
            f"للتظلم ({grievance.grievance_number}). "
            f"التوصية: {committee.get_committee_recommendation_display()}"
        ),
    )
    _notify_grievance_stakeholders(grievance, event='REFERRED_TO_COUNCIL')


# ──────────────────────────────────────────────────────────────────────────────
# 9. BOARD VOTE & FINAL RULING  (Post-Ruling Automated Hooks)
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def cast_board_vote(
    *,
    grievance,
    voter,
    vote_choice: str,
    justification: str = '',
) -> 'apps.grievances.models.GrievanceVote':
    """Records an individual Board Member vote."""
    from apps.grievances.models import GrievanceVote, GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if voter.role not in [User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN]:
        raise PermissionError("حق التصويت على التظلم مقتصر على أعضاء مجلس الإدارة.")

    if grievance.status != GrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL:
        raise ValueError("التصويت متاح فقط بعد إحالة ملف التظلم رسمياً إلى جلسة المجلس.")

    if GrievanceVote.objects.filter(grievance=grievance, voter=voter).exists():
        raise ValueError("لقد سجّل سعادتكم صوتاً مسبقاً على هذا التظلم.")

    vote = GrievanceVote.objects.create(
        grievance=grievance,
        voter=voter,
        vote_choice=vote_choice,
        justification=justification,
    )

    record_audit_log(
        user=voter,
        action='GRIEVANCE_BOARD_VOTE_CAST',
        target_model='GrievanceVote',
        target_id=vote.pk,
        details=(
            f"أدلى العضو ({voter.get_full_name()}) بصوته على التظلم ({grievance.grievance_number}): "
            f"{vote.get_vote_choice_display()}"
        ),
    )
    return vote


@transaction.atomic
def finalize_council_ruling(
    *,
    grievance,
    chairman,
    final_decree_number: str,
    final_resolution_notes: str,
) -> None:
    """
    Council Chairman finalizes the grievance ruling based on vote tallies.
    Executes post-ruling side-effects automatically.
    """
    from apps.grievances.models import GrievanceVote, GrievanceAppeal, BlacklistedReviewerForApplication
    from apps.accreditation.models import ReviewTeamMember
    from apps.accounts.models import record_audit_log, send_notification

    if chairman.role not in [User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN, User.Roles.ADMIN]:
        raise PermissionError("إصدار الحكم النهائي مقتصر حصراً على رئيس المجلس أو نائبه.")

    # Tally votes
    votes = GrievanceVote.objects.filter(grievance=grievance)
    if not votes.exists():
        raise ValueError("لم يتم تسجيل أي أصوات بعد. لا يمكن إصدار الحكم دون اقتراع.")

    tally = {}
    for v in votes:
        tally[v.vote_choice] = tally.get(v.vote_choice, 0) + 1

    winning_choice = max(tally, key=tally.get)
    choice_to_status = {
        GrievanceVote.VoteChoice.UPHOLD_ORIGINAL: GrievanceAppeal.AppealStatus.FINAL_UPHELD,
        GrievanceVote.VoteChoice.OVERTURN_GRANT: GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
        GrievanceVote.VoteChoice.OVERTURN_REEVALUATE: GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
    }
    final_status = choice_to_status[winning_choice]

    grievance.final_decree_number = final_decree_number
    grievance.final_resolution_notes = final_resolution_notes
    grievance.save(update_fields=['final_decree_number', 'final_resolution_notes'])

    transition_grievance_status(
        grievance=grievance,
        new_status=final_status,
        actor=chairman,
        notes=f"القرار: {GrievanceAppeal.AppealStatus(final_status).label} | الأصوات: {dict(tally)}",
    )

    # ── Post-Ruling Side-Effects ──────────────────────────────────────────────
    _execute_post_ruling_hooks(
        grievance=grievance,
        final_status=final_status,
        chairman=chairman,
    )

    record_audit_log(
        user=chairman,
        action='GRIEVANCE_FINAL_RULING_ISSUED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"أصدر رئيس المجلس ({chairman.get_full_name()}) الحكم النهائي على التظلم "
            f"({grievance.grievance_number}) بقرار رقم ({final_decree_number}). "
            f"النتيجة: {GrievanceAppeal.AppealStatus(final_status).label}. "
            f"توزيع الأصوات: {dict(tally)}"
        ),
    )
    _notify_grievance_stakeholders(grievance, event='FINAL_RULING')


# ──────────────────────────────────────────────────────────────────────────────
# 10. POST-RULING AUTOMATED HOOKS
# ──────────────────────────────────────────────────────────────────────────────

def _execute_post_ruling_hooks(*, grievance, final_status: str, chairman) -> None:
    """
    Executes all required automated side-effects after the Council issues final ruling.
    """
    from apps.grievances.models import GrievanceAppeal, BlacklistedReviewerForApplication
    from apps.accreditation.models import ReviewTeamMember

    application = grievance.decision.application

    if final_status == GrievanceAppeal.AppealStatus.FINAL_UPHELD:
        # Lock grievance — permanently non-appealable administratively
        grievance.is_closed = True
        grievance.save(update_fields=['is_closed'])

    elif final_status == GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED:
        # Update AccreditationDecision — amend to FULL_ACCREDITATION
        try:
            from apps.decisions.models import AccreditationDecision, AccreditationCertificate
            decision = grievance.decision
            decision.legal_justifications = (
                f"[معدّل بموجب حكم التظلم {grievance.grievance_number}] "
                + decision.legal_justifications
            )
            decision.decision_type = AccreditationDecision.DecisionType.FULL_ACCREDITATION
            decision.save(update_fields=['legal_justifications', 'decision_type'])

            # Update certificate status if exists
            if hasattr(decision, 'certificate'):
                cert = decision.certificate
                cert.status = AccreditationCertificate.CertificateStatus.ACTIVE
                cert.is_revoked = False
                cert.save(update_fields=['status', 'is_revoked'])
        except Exception:
            pass  # Non-fatal; will be corrected manually

    elif final_status == GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE:
        # 1. Reset application stage back to External Review Team Nomination (Stage 3)
        application.current_stage = 3
        application.save(update_fields=['current_stage'])

        # 2. Blacklist previous ReviewTeam members from re-nomination
        previous_members = ReviewTeamMember.objects.filter(
            team__application=application
        ).select_related('user')

        for member in previous_members:
            BlacklistedReviewerForApplication.objects.get_or_create(
                application=application,
                reviewer=member.user,
                defaults={
                    'grievance': grievance,
                    'reason': (
                        f"استبعاد قانوني بموجب قرار مجلس الإدارة رقم ({grievance.final_decree_number}) "
                        f"القاضي بقبول التظلم ({grievance.grievance_number}) وإعادة التقييم بفريق محايد جديد."
                    ),
                }
            )


# ──────────────────────────────────────────────────────────────────────────────
# 11. NOTIFICATION DISPATCHER
# ──────────────────────────────────────────────────────────────────────────────

def _notify_grievance_stakeholders(grievance, event: str) -> None:
    """
    Routes notifications to the correct role-based recipients for each event.
    """
    from apps.accounts.models import send_notification
    from apps.grievances.models import GrievanceAppeal

    grv_num = grievance.grievance_number
    inst_name = grievance.institution.name

    if event == 'SUBMITTED':
        # Notify Unified Secretariat (القسم 6: طلبات التظلم) so Secretariat routes to Grievance Chair
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
            send_notification(
                user=u,
                title=f"وصول طلب تظلم جديد من جامعة: {grv_num} ({inst_name})",
                message=(
                    f"وصلت عريضة تظلم رسمية رقم ({grv_num}) من مؤسسة ({inst_name}) "
                    f"إلى القسم السادس (طلبات التظلم) بسكرتارية الأمانة لإرسالها إلى رئيس لجنة التظلمات والطعون."
                ),
                url="/accreditation/secretariat-hub/?section=6",
            )
        # Notify LEGAL_DIRECTOR
        for u in User.objects.filter(role=User.Roles.LEGAL_DIRECTOR, is_active=True):
            send_notification(
                user=u,
                title=f"طعن جديد مقيد للفحص القانوني: {grv_num}",
                message=(
                    f"تم تقديم عريضة تظلم رسمية برقم ({grv_num}) "
                    f"من مؤسسة ({inst_name}). "
                    f"يستلزم الأمر إجراء الفحص القانوني الشكلي للقبول أو الرد."
                    + ('' if grievance.is_within_statutory_deadline
                       else f" ⚠️ تنبيه: تجاوز الطعن المهلة القانونية ({grievance.days_elapsed_at_submission} يوماً).")
                ),
                url=f"/grievances/{grievance.pk}/legal-review/",
            )
        # Notify submitter (confirmation)
        send_notification(
            user=grievance.submitted_by,
            title=f"تأكيد قيد عريضة التظلم: {grv_num}",
            message=(
                f"تم استلام وقيد عريضة تظلمكم برقم ({grv_num}) رسمياً. "
                f"{'الملف مستوفٍ للميعاد القانوني.' if grievance.is_within_statutory_deadline else '⚠️ تنبيه: تجاوز الطعن المهلة القانونية — سيخضع للفحص الشكلي بشأن الميعاد.'}"
            ),
            url=f"/grievances/{grievance.pk}/",
        )

    elif event == GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED:
        for u in User.objects.filter(
            role__in=[User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True
        ):
            send_notification(
                user=u,
                title=f"تظلم مقبول شكلاً — يستلزم تشكيل اللجنة: {grv_num}",
                message=(
                    f"قبل مدير الشؤون القانونية التظلم ({grv_num}) من ({inst_name}) شكلاً. "
                    f"يرجى تشكيل لجنة التظلمات المستقلة."
                ),
                url=f"/grievances/{grievance.pk}/form-committee/",
            )

    elif event == 'COMMITTEE_FORMED':
        try:
            for cm in grievance.committee.members.all().select_related('user'):
                send_notification(
                    user=cm.user,
                    title=f"تكليف بعضوية لجنة التظلم: {grv_num}",
                    message=(
                        f"تم تكليفكم عضواً في لجنة التظلمات المستقلة للتظلم ({grv_num}). "
                        f"يستلزم توقيع إقرار النزاهة وعدم تعارض المصالح قبل الاطلاع على الملف."
                    ),
                    url=f"/grievances/{grievance.pk}/coi-declaration/",
                )
        except Exception:
            pass

    elif event == 'REFERRED_TO_COUNCIL':
        for u in User.objects.filter(
            role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True
        ):
            send_notification(
                user=u,
                title=f"ملف تظلم معروض على المجلس للبت: {grv_num}",
                message=(
                    f"أُحيل ملف التظلم ({grv_num}) من ({inst_name}) إلى مجلس الإدارة "
                    f"للمداولة والتصويت والبت النهائي."
                ),
                url=f"/grievances/{grievance.pk}/council-vote/",
            )

    elif event == 'FINAL_RULING':
        # Notify Unified Secretariat (القسم 6: طلبات التظلم) to dispatch final Council ruling to Institution
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
            send_notification(
                user=u,
                title=f"وصول قرار المجلس النهائي في التظلم ({grv_num}) لإرساله للمؤسسة",
                message=(
                    f"صدر قرار المجلس النهائي في التظلم رقم ({grv_num}) لمؤسسة ({inst_name}): "
                    f"{grievance.get_status_display()}. اضغط لإرسال القرار النهائي رسمياً للمؤسسة المتظلمة."
                ),
                url="/accreditation/secretariat-hub/?section=6",
            )
        # Notify university president of outcome
        send_notification(
            user=grievance.submitted_by,
            title=f"الحكم النهائي في عريضة تظلمكم: {grv_num}",
            message=(
                f"أصدر مجلس الإدارة حكمه النهائي على عريضة التظلم ({grv_num}): "
                f"{grievance.get_status_display()}. "
                f"رقم قرار المجلس: {grievance.final_decree_number or 'قيد الإصدار'}."
            ),
            url=f"/grievances/{grievance.pk}/",
        )
