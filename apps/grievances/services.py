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
# 3. GRIEVANCE SUBMISSION SERVICE & FEE SCHEDULE LOOKUP
# ──────────────────────────────────────────────────────────────────────────────

SUBMITTER_ALLOWED_ROLES = (
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_QUALITY_OFFICER,
)


def get_applicable_grievance_fee_schedule(decision):
    """Returns the active FeeSchedule for GRIEVANCE_APPEAL matching the decision's track."""
    from apps.operations.models import FeeSchedule
    track = getattr(getattr(decision, 'application', None), 'track', None)
    qs = FeeSchedule.objects.filter(
        fee_category=FeeSchedule.FeeCategory.GRIEVANCE_APPEAL,
        is_active=True,
    )
    if track:
        match = qs.filter(track=track).first()
        if match:
            return match
    return qs.first()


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
    fee_receipt_number: str = '',
) -> 'apps.grievances.models.GrievanceAppeal':
    """
    Creates and submits a grievance petition.
    Allowed for University President or Institution/College Quality Officer.
    Binds official Grievance FeeSchedule automatically and routes first to
    Unified Secretariat (Section 6) + DG Finance (for financial clearance).
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    # ── RBAC Hard Gate ────────────────────────────────────────────────────────
    if submitter.role not in SUBMITTER_ALLOWED_ROLES:
        raise PermissionError(
            "يقتصر حق تقديم عرائض التظلمات على رئيس الجامعة أو عميد/مسؤول ضمان الجودة بالمؤسسة."
        )

    institution = submitter.institution
    if not institution:
        raise ValueError("حساب مقدم الطلب غير مرتبط بأي مؤسسة تعليمية في النظام.")

    # Confirm institution matches decision
    if decision.application.institution_id != institution.pk:
        raise PermissionError("لا يمكن تقديم طعن على قرار لا يخص مؤسستك التعليمية.")

    # ── Deadline & Statutory Fee Computation ──────────────────────────────────
    deadline_data = check_statutory_deadline(decision)
    fee_sched = get_applicable_grievance_fee_schedule(decision)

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
        fee_schedule=fee_sched,
        fee_amount=fee_sched.amount_yer if fee_sched else None,
        fee_receipt_number=fee_receipt_number or '',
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
            f"من مؤسسة ({institution.name}) على القرار ({decision.decree_number}) "
            f"ووصلت لسكرتارية الأمانة (القسم 6). رسم التظلم: {grievance.fee_amount or 'وفق اللائحة'} ر.ي. "
            f"الأيام المنقضية منذ القرار: {deadline_data['days_elapsed']} يوماً."
        ),
    )

    # ── Dispatch Notifications (Secretariat Section 6 + DG Finance) ──────────
    _notify_grievance_stakeholders(grievance, event='SUBMITTED')

    return grievance


# ──────────────────────────────────────────────────────────────────────────────
# 3b. PETITION DRAFTS  (Quality Officer / President prepares & submits)
# ──────────────────────────────────────────────────────────────────────────────

DRAFT_AUTHOR_ROLES = SUBMITTER_ALLOWED_ROLES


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
    University President or Quality Officer reviews a draft and files it officially:
    assigns official reference, binds Grievance FeeSchedule, stamps submission date,
    and moves DRAFT -> SUBMITTED (routed first to Secretariat Section 6 + DG Finance).
    """
    from apps.grievances.models import GrievanceAppeal

    if submitter.role not in SUBMITTER_ALLOWED_ROLES:
        raise PermissionError(
            "يقتصر حق التقديم الرسمي لعرائض التظلمات على رئيس الجامعة أو عميد/مسؤول ضمان الجودة بالمؤسسة."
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
    fee_sched = get_applicable_grievance_fee_schedule(grievance.decision)
    grievance.grievance_number = generate_grievance_number()
    grievance.submitted_by = submitter
    grievance.submission_date = timezone.now()
    grievance.is_within_statutory_deadline = deadline_data['within_deadline']
    grievance.days_elapsed_at_submission = deadline_data['days_elapsed']
    if fee_sched and not grievance.fee_schedule_id:
        grievance.fee_schedule = fee_sched
        grievance.fee_amount = fee_sched.amount_yer
    grievance.save()

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.SUBMITTED,
        actor=submitter,
        notes=(
            f"تقديم رسمي من ({_display_name(submitter)}) لمسودة أعدّها ({_display_name(grievance.prepared_by)}). "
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
# 5. PHASE 2 STRICT ROUTING & FINANCIAL CLEARANCE SERVICES
#    University -> Secretariat (Sec 6) -> Legal Director -> Secretariat -> SecGen -> Chairman
#    + Parallel DG Finance Verification & Financial Clearance Certificate
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def secretariat_forward_grievance_to_legal(
    *,
    grievance,
    secretariat_user,
    notes: str = '',
) -> None:
    """Secretariat (COUNCIL_SECRETARY) forwards incoming grievance to LEGAL_DIRECTOR."""
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if secretariat_user.role != User.Roles.COUNCIL_SECRETARY and not secretariat_user.is_superuser:
        raise PermissionError("إحالة التظلم إلى مدير عام الشؤون القانونية مقتصرة حصراً على سكرتارية الأمانة العامة.")
    if grievance.status != GrievanceAppeal.AppealStatus.SUBMITTED:
        raise ValueError("لا يمكن إحالة التظلم للقانونية إلا وهو في حالة التقديم الأولي لدى السكرتارية.")

    grievance.sec_forwarded_legal_by = secretariat_user
    grievance.sec_forwarded_legal_at = timezone.now()
    grievance.save(update_fields=['sec_forwarded_legal_by', 'sec_forwarded_legal_at'])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.SENT_TO_LEGAL,
        actor=secretariat_user,
        notes=notes or "إحالة رسمية من سكرتارية الأمانة لمدير عام الشؤون القانونية للفحص والتوقيع",
    )
    record_audit_log(
        user=secretariat_user,
        action='GRIEVANCE_SEC_FORWARDED_TO_LEGAL',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=f"أحالت السكرتارية التظلم ({grievance.grievance_number}) لمدير عام الشؤون القانونية.",
    )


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
    LEGAL_DIRECTOR examines formal compliance with regulations/decrees and digitally signs.
    On ACCEPT_FORMALLY -> returns to Secretariat (LEGAL_SIGNED_RETURNED_SEC).
    On REJECT_FORMALLY -> closes as FORMALLY_REJECTED.
    """
    from apps.grievances.models import GrievanceLegalReview, GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if legal_director.role != User.Roles.LEGAL_DIRECTOR and not legal_director.is_superuser:
        raise PermissionError("الفحص والتوقيع القانوني مقتصر حصراً على مدير عام الشؤون القانونية والطعون.")

    if grievance.status == GrievanceAppeal.AppealStatus.SENT_TO_LEGAL:
        transition_grievance_status(
            grievance=grievance,
            new_status=GrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
            actor=legal_director,
            notes="استلام وبدء الفحص القانوني الشكلي لدى مدير عام الشؤون القانونية",
        )
    elif grievance.status != GrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW:
        raise ValueError("لا يمكن إجراء الفحص القانوني إلا بعد إحالة التظلم من سكرتارية الأمانة لمرحلة الفحص الشكلي.")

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

    from apps.grievances.models import GrievanceLegalReview as GLR
    if admissibility_recommendation == GLR.Recommendation.ACCEPT_FORMALLY:
        new_status = GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC
    else:
        new_status = GrievanceAppeal.AppealStatus.FORMALLY_REJECTED

    transition_grievance_status(
        grievance=grievance,
        new_status=new_status,
        actor=legal_director,
        notes=f"توقيع ونتيجة الفحص القانوني الشكلي: {review.get_admissibility_recommendation_display()}",
    )

    record_audit_log(
        user=legal_director,
        action='GRIEVANCE_LEGAL_REVIEW_COMPLETED',
        target_model='GrievanceLegalReview',
        target_id=review.pk,
        details=(
            f"وقّع وأتم مدير عام الشؤون القانونية الفحص الشكلي للتظلم ({grievance.grievance_number}). "
            f"الصفة القانونية: {'✓' if standing_verified else '✗'} | "
            f"الميعاد: {'✓' if deadline_verified else '✗'} | "
            f"اكتمال الوثائق: {'✓' if documents_complete else '✗'}. "
            f"التوصية: {review.get_admissibility_recommendation_display()}"
        ),
    )
    return review


@transaction.atomic
def secretariat_forward_grievance_to_secgen(
    *,
    grievance,
    secretariat_user,
    notes: str = '',
) -> None:
    """Secretariat forwards legally-signed grievance to Secretary General."""
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if secretariat_user.role != User.Roles.COUNCIL_SECRETARY and not secretariat_user.is_superuser:
        raise PermissionError("إحالة التظلم للأمين العام مقتصرة حصراً على سكرتارية الأمانة العامة.")
    if grievance.status not in (
        GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
        GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
    ):
        raise ValueError("يجب أن يكون التظلم موقّعاً ومقبولاً شكلاً من الشؤون القانونية أولاً.")

    grievance.sec_forwarded_secgen_by = secretariat_user
    grievance.sec_forwarded_secgen_at = timezone.now()
    grievance.save(update_fields=['sec_forwarded_secgen_by', 'sec_forwarded_secgen_at'])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.SENT_TO_SECGEN,
        actor=secretariat_user,
        notes=notes or "إحالة التظلم الموقع من الشؤون القانونية إلى أمين عام الأمانة العامة",
    )
    record_audit_log(
        user=secretariat_user,
        action='GRIEVANCE_SEC_FORWARDED_TO_SECGEN',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=f"أحالت السكرتارية التظلم الموقع ({grievance.grievance_number}) إلى الأمين العام.",
    )


@transaction.atomic
def secgen_elevate_grievance_to_chairman_service(
    *,
    grievance,
    secgen_user,
    memo: str = '',
) -> None:
    """Secretary General elevates legally-cleared grievance to Council Chairman (+ SecGen copy)."""
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if secgen_user.role != User.Roles.COUNCIL_SECRETARY_GENERAL and not secgen_user.is_superuser:
        raise PermissionError("رفع التظلم بمذكرة الأمين العام مقتصر حصراً على أمين عام الأمانة العامة.")
    if grievance.status not in (
        GrievanceAppeal.AppealStatus.SENT_TO_SECGEN,
        GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC,
        GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
    ):
        raise ValueError("لا يمكن رفع هذا التظلم لرئيس المجلس في مرحلته الحالية.")

    grievance.secgen_elevated_by = secgen_user
    grievance.secgen_elevated_at = timezone.now()
    grievance.secgen_elevation_memo = memo
    grievance.save(update_fields=['secgen_elevated_by', 'secgen_elevated_at', 'secgen_elevation_memo'])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN,
        actor=secgen_user,
        notes=memo or "رفع التظلم بمذكرة الأمين العام إلى رئيس المجلس لتشكيل لجنة التظلم",
    )
    record_audit_log(
        user=secgen_user,
        action='GRIEVANCE_SECGEN_ELEVATED_CHAIRMAN',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=f"رفع الأمين العام التظلم ({grievance.grievance_number}) إلى رئيس المجلس لتشكيل لجنة التظلم.",
    )


@transaction.atomic
def issue_grievance_financial_clearance(
    *,
    grievance,
    finance_user,
    clearance_number: str = '',
    notes: str = '',
    approved: bool = True,
) -> None:
    """DG Finance verifies grievance fee receipt and issues official Financial Clearance Certificate."""
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log, send_notification

    if finance_user.role != User.Roles.DG_FINANCE_ADMIN and not finance_user.is_superuser:
        raise PermissionError("إصدار سند الإخلاء المالي للتظلمات مقتصر حصراً على مدير عام الشؤون المالية والإدارية.")

    now = timezone.now()
    if approved:
        grievance.finance_clearance_status = GrievanceAppeal.FinanceClearanceStatus.CLEARED
        grievance.finance_clearance_number = (
            clearance_number.strip()
            or f"GRV-FIN-CLR-{now.year}-{grievance.pk:04d}"
        )
    else:
        grievance.finance_clearance_status = GrievanceAppeal.FinanceClearanceStatus.REJECTED

    grievance.finance_cleared_by = finance_user
    grievance.finance_cleared_at = now
    grievance.finance_clearance_notes = notes
    grievance.save(update_fields=[
        'finance_clearance_status',
        'finance_clearance_number',
        'finance_cleared_by',
        'finance_cleared_at',
        'finance_clearance_notes',
    ])

    record_audit_log(
        user=finance_user,
        action='GRIEVANCE_FINANCE_CLEARANCE_ISSUED' if approved else 'GRIEVANCE_FINANCE_CLEARANCE_REJECTED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"{'اعتماد وإصدار سند الإخلاء المالي' if approved else 'رفض سند رسوم التظلم'} "
            f"للتظلم ({grievance.grievance_number}) — رقم الإخلاء: {grievance.finance_clearance_number or '—'}. {notes}"
        ),
    )

    if approved:
        for u in User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_SECRETARY,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.COUNCIL_CHAIRMAN,
            ],
            is_active=True,
        ):
            send_notification(
                user=u,
                title=f"صدر سند الإخلاء المالي للتظلم: {grievance.grievance_number}",
                message=(
                    f"أصدر مدير عام الشؤون المالية سند الإخلاء المالي رقم ({grievance.finance_clearance_number}) "
                    f"للتظلم ({grievance.grievance_number}) — {grievance.institution.name} (جاهز للإدراج في جلسة المجلس)."
                ),
                url=f"/grievances/{grievance.pk}/",
            )
    else:
        send_notification(
            user=grievance.submitted_by,
            title=f"ملاحظات مالية على سند رسوم التظلم: {grievance.grievance_number}",
            message=f"أفادت الشؤون المالية بملاحظات على سند سداد رسوم التظلم ({grievance.grievance_number}): {notes}",
            url=f"/grievances/{grievance.pk}/",
        )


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
            User.Roles.BOARD_MEMBER,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
        ],
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).exclude(
        pk__in=disqualified_pks
    ).exclude(
        institution_id=institution_id
    ).order_by('first_name', 'username')


@transaction.atomic
def form_grievance_committee(
    *,
    grievance,
    chairman_user,
    chairperson_user,
    member_pks: list,
) -> 'apps.grievances.models.GrievanceCommittee':
    """
    COUNCIL_CHAIRMAN forms the Grievance Committee strictly from eligible Board Members:
    first assigning the Committee Chairperson, then assigning the Committee Members.
    Enforces independence & conflict-of-interest exclusion gate.
    """
    from apps.grievances.models import GrievanceCommittee, GrievanceCommitteeMember, GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if chairman_user.role not in [User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN, User.Roles.ADMIN] and not chairman_user.is_superuser:
        raise PermissionError("تشكيل لجنة التظلم من بين أعضاء المجلس يقتصر حصراً على رئيس المجلس أو نائبه.")

    if grievance.status not in (
        GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN,
        GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED,
    ):
        raise ValueError("لا يمكن تشكيل اللجنة إلا بعد توقيع الشؤون القانونية ورفع التظلم عبر الأمين العام إلى رئيس المجلس.")

    eligible_qs = get_eligible_committee_members(grievance)
    eligible_pks = set(eligible_qs.values_list('pk', flat=True))

    all_proposed = set(member_pks) | {chairperson_user.pk}
    disqualified = all_proposed - eligible_pks
    if disqualified:
        names = ', '.join(
            User.objects.filter(pk__in=disqualified).values_list('username', flat=True)
        )
        raise ValueError(
            f"الأعضاء التاليون غير مؤهلين لعضوية لجنة التظلم (يجب أن يكونوا من أعضاء مجلس الإدارة غير المرتبطين بالجامعة المتظلمة أو التقييم السابق): {names}"
        )

    committee = GrievanceCommittee.objects.create(
        grievance=grievance,
        formed_by=chairman_user,
        chairperson=chairperson_user,
    )

    # 1. Assign Committee Chairperson first
    GrievanceCommitteeMember.objects.create(
        committee=committee,
        user=chairperson_user,
        role_in_committee=GrievanceCommitteeMember.MemberRole.CHAIRPERSON,
    )

    # 2. Assign Committee Members from Board Members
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
        notes=f"تم تشكيل لجنة التظلم من أعضاء المجلس برئاسة {chairperson_user.get_full_name() or chairperson_user.username}",
    )

    record_audit_log(
        user=chairman_user,
        action='GRIEVANCE_COMMITTEE_FORMED',
        target_model='GrievanceCommittee',
        target_id=committee.pk,
        details=(
            f"شكّل رئيس المجلس ({chairman_user.get_full_name() or chairman_user.username}) لجنة التظلم "
            f"من أعضاء المجلس للتظلم ({grievance.grievance_number}) برئاسة ({chairperson_user.get_full_name() or chairperson_user.username})."
        ),
    )

    _notify_grievance_stakeholders(grievance, event='COMMITTEE_FORMED')
    return committee


# ──────────────────────────────────────────────────────────────────────────────
# 7. COI DECLARATION SERVICE  (Accept Assignment + Sign COI -> Awaiting Dossier)
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def declare_committee_member_coi(
    *,
    committee_member_record,  # GrievanceCommitteeMember instance
    coi_statement: str,
) -> None:
    """
    Records assignment acceptance & COI digital declaration for one committee member.
    When ALL members have accepted and signed COI, transitions grievance to
    COI_COMPLETED_AWAITING_DOSSIER and notifies Chairman & Secretary General to
    dispatch the complete 4-file evaluation dossier to the committee.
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
                new_status=GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER,
                actor=member_record.user,
                notes="اكتمل قبول التكليف وتوقيع إقرارات النزاهة من جميع أعضاء اللجنة — بانتظار إرسال ملفات التقييم من رئيس المجلس أو الأمين العام.",
            )

    record_audit_log(
        user=member_record.user,
        action='GRIEVANCE_COI_DECLARED',
        target_model='GrievanceCommitteeMember',
        target_id=member_record.pk,
        details=(
            f"قبل العضو ({member_record.user.get_full_name() or member_record.user.username}) التكليف ووقّع إقرار النزاهة "
            f"للتظلم ({committee.grievance.grievance_number}). "
            f"اكتمال اللجنة: {'✓ كامل' if all_signed else '⏳ جزئي'}"
        ),
    )


# ──────────────────────────────────────────────────────────────────────────────
# 7b. EXPLICIT DISPATCH OF 4-FILE EVALUATION DOSSIER TO COMMITTEE
# ──────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def dispatch_evaluation_dossier_to_committee(
    *,
    grievance,
    dispatcher,
    notes: str = '',
) -> None:
    """
    Council Chairman or Secretary General explicitly dispatches the complete
    evaluation dossier (Grievance + Self-Study Report & Evidences + External
    Evaluation Report + Council Decision) to the COI-cleared Grievance Committee.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    allowed_roles = (
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
    )
    if dispatcher.role not in allowed_roles and not dispatcher.is_superuser:
        raise PermissionError("إرسال حزمة ملفات التقييم إلى لجنة التظلم مقتصر على رئيس المجلس أو الأمين العام.")

    committee = getattr(grievance, 'committee', None)
    if not committee or not committee.coi_declared:
        raise ValueError("لا يمكن إرسال ملفات التقييم للجنة قبل قبول جميع الأعضاء وتوقيع إقرارات النزاهة (COI).")

    if grievance.status != GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER:
        raise ValueError("حزمة ملفات التقييم مُرسلة بالفعل أو أن التظلم ليس في مرحلة انتظار تسليم الملفات.")

    grievance.dossier_dispatched_to_committee = True
    grievance.dossier_dispatched_by = dispatcher
    grievance.dossier_dispatched_at = timezone.now()
    grievance.dossier_dispatch_notes = notes
    grievance.save(update_fields=[
        'dossier_dispatched_to_committee',
        'dossier_dispatched_by',
        'dossier_dispatched_at',
        'dossier_dispatch_notes',
    ])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION,
        actor=dispatcher,
        notes=notes or "تم إرسال ملف التظلم والتقييم الذاتي والشواهد والتقرير الخارجي وقرار المجلس إلى لجنة التظلم.",
    )
    record_audit_log(
        user=dispatcher,
        action='GRIEVANCE_DOSSIER_DISPATCHED_TO_COMMITTEE',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=f"أرسل ({dispatcher.get_full_name() or dispatcher.username}) حزمة التقييم الكاملة للجنة التظلم ({grievance.grievance_number}).",
    )


# ──────────────────────────────────────────────────────────────────────────────
# 8. COMMITTEE REPORT SUBMISSION -> LEGAL DIRECTOR CO-SIGNATURE -> CHAIRMAN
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
    Transitions to COMMITTEE_REPORT_PENDING_LEGAL so LEGAL_DIRECTOR reviews and
    co-signs the committee report before it rises to Council Chairman.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    grievance = committee.grievance

    if submitter.pk != committee.chairperson_id and not submitter.is_superuser:
        raise PermissionError("رفع تقرير اللجنة مقتصر حصراً على رئيس لجنة التظلم.")

    if not committee.coi_declared:
        raise PermissionError(
            "لا يمكن رفع تقرير اللجنة قبل اكتمال توقيع كافة أعضاء اللجنة على إقرارات النزاهة."
        )

    if not grievance.dossier_dispatched_to_committee:
        raise PermissionError(
            "لا يمكن رفع تقرير اللجنة قبل استلام حزمة ملفات التقييم الكاملة من رئيس المجلس أو الأمين العام."
        )

    committee.committee_recommendation = recommendation
    committee.reasoned_opinion = reasoned_opinion
    committee.submitted_at = timezone.now()
    if report_document:
        committee.committee_report_document = report_document
    committee.save()

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL,
        actor=submitter,
        notes=f"تقرير لجنة التظلم مرفوع لتوقيع مدير عام الشؤون القانونية: {committee.get_committee_recommendation_display()}",
    )

    record_audit_log(
        user=submitter,
        action='GRIEVANCE_COMMITTEE_REPORT_SUBMITTED',
        target_model='GrievanceCommittee',
        target_id=committee.pk,
        details=(
            f"أودع رئيس لجنة التظلم ({submitter.get_full_name() or submitter.username}) التقرير النهائي "
            f"للتظلم ({grievance.grievance_number}) لتوقيع مدير عام الشؤون القانونية. "
            f"التوصية: {committee.get_committee_recommendation_display()}"
        ),
    )


@transaction.atomic
def legal_sign_committee_report(
    *,
    grievance,
    legal_director,
    notes: str = '',
) -> None:
    """
    LEGAL_DIRECTOR reviews & digitally signs the Grievance Committee's report,
    then elevates it to Council Chairman (COMMITTEE_REPORT_SUBMITTED) to convene
    the official voting meeting.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log

    if legal_director.role != User.Roles.LEGAL_DIRECTOR and not legal_director.is_superuser:
        raise PermissionError("التوقيع القانوني على تقرير لجنة التظلم مقتصر حصراً على مدير عام الشؤون القانونية.")

    committee = getattr(grievance, 'committee', None)
    if not committee or not committee.submitted_at:
        raise ValueError("لا يوجد تقرير مرفوع من لجنة التظلم للتوقيع عليه.")

    if grievance.status != GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL:
        raise ValueError("تقرير اللجنة ليس في مرحلة انتظار توقيع الشؤون القانونية.")

    committee.legal_signed = True
    committee.legal_signed_by = legal_director
    committee.legal_signed_at = timezone.now()
    committee.legal_signature_notes = notes
    committee.save(update_fields=[
        'legal_signed',
        'legal_signed_by',
        'legal_signed_at',
        'legal_signature_notes',
    ])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
        actor=legal_director,
        notes=notes or "تمت مراجعة وتوقيع تقرير لجنة التظلم من مدير عام الشؤون القانونية ورفعه لرئيس المجلس.",
    )
    record_audit_log(
        user=legal_director,
        action='GRIEVANCE_COMMITTEE_REPORT_LEGAL_SIGNED',
        target_model='GrievanceCommittee',
        target_id=committee.pk,
        details=(
            f"وقّع مدير عام الشؤون القانونية ({legal_director.get_full_name() or legal_director.username}) "
            f"على تقرير لجنة التظلم ({grievance.grievance_number}) ورفعه لرئيس المجلس لإنشاء جلسة التصويت."
        ),
    )


@transaction.atomic
def issue_grievance_ruling_from_meeting(
    *,
    grievance,
    chairman,
    proposed_final_status: str,
    final_decree_number: str,
    final_resolution_notes: str,
    overturn_target_decision_type: str = '',
) -> None:
    """
    Phase 4: After the formal CouncilMeeting voting session concludes and ballots are closed,
    Council Chairman issues the Grievance Ruling -> transitions to RULING_PENDING_LEGAL_SIGN
    and sends it to LEGAL_DIRECTOR for final legal signature before dispatching to University.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.decisions.models import CouncilMeeting, CouncilBallot
    from apps.accounts.models import record_audit_log

    if chairman.role not in (User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN) and not chairman.is_superuser:
        raise PermissionError("إصدار قرار المجلس حول التظلم مقتصر حصراً على رئيس المجلس أو نائبه.")

    if grievance.status != GrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL:
        raise ValueError("لا يمكن إصدار قرار التظلم إلا بعد إدراجه والتصويت عليه في جلسة رسمية للمجلس.")

    meeting = grievance.docketed_meeting
    if not meeting or meeting.status not in (
        CouncilMeeting.MeetingStatus.COMPLETED,
        CouncilMeeting.MeetingStatus.ADJOURNED,
        CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
    ):
        raise ValueError("يجب إنهاء جلسة المجلس واستخلاص محضرها ونتائج التصويت قبل إصدار قرار التظلم.")

    ballot = grievance.docketed_ballot
    if not ballot or ballot.status != CouncilBallot.BallotStatus.CLOSED:
        raise ValueError("يجب إغلاق صندوق الاقتراع وفرز الأصوات على بند التظلم قبل إصدار القرار.")

    if ballot.total_votes_cast() < 1:
        raise ValueError("لم يُسجل أي صوت في صندوق الاقتراع لهذا التظلم.")

    valid_outcomes = (
        GrievanceAppeal.AppealStatus.FINAL_UPHELD,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
    )
    if proposed_final_status not in valid_outcomes:
        raise ValueError("منطوق القرار المختار غير صالح.")

    if not final_decree_number.strip():
        final_decree_number = f"GRV-DEC-{timezone.now().year}-{grievance.pk:04d}"

    grievance.final_decree_number = final_decree_number.strip()
    grievance.final_resolution_notes = final_resolution_notes.strip()
    grievance.proposed_final_status = proposed_final_status
    grievance.overturn_target_decision_type = (
        overturn_target_decision_type.strip()
        if proposed_final_status == GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED
        else ''
    )
    grievance.resolved_by = chairman
    grievance.resolved_at = timezone.now()
    grievance.save(update_fields=[
        'final_decree_number',
        'final_resolution_notes',
        'proposed_final_status',
        'overturn_target_decision_type',
        'resolved_by',
        'resolved_at',
    ])

    transition_grievance_status(
        grievance=grievance,
        new_status=GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN,
        actor=chairman,
        notes=(
            f"صدر قرار المجلس رقم ({grievance.final_decree_number}) في الجلسة ({meeting.meeting_number}) "
            f"بمنطوق: {GrievanceAppeal.AppealStatus(proposed_final_status).label} — أُرسل لتوقيع مدير عام الشؤون القانونية."
        ),
    )

    record_audit_log(
        user=chairman,
        action='GRIEVANCE_MEETING_RULING_ISSUED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"أصدر رئيس المجلس ({chairman.get_full_name() or chairman.username}) قرار التظلم رقم ({grievance.final_decree_number}) "
            f"بناءً على نتائج الجلسة ({meeting.meeting_number}) وأرسله لمدير عام الشؤون القانونية للتوقيع. "
            f"المنطوق: {GrievanceAppeal.AppealStatus(proposed_final_status).label}."
        ),
    )


@transaction.atomic
def legal_sign_and_dispatch_final_ruling(
    *,
    grievance,
    legal_director,
    notes: str = '',
) -> None:
    """
    Phase 5: LEGAL_DIRECTOR reviews & digitally signs the Council's final Grievance Ruling
    and officially dispatches it to the appealing University.
    Immediately executes automated statutory side-effects:
      1. Updates AccreditationDecision, AccreditationApplication, AccreditationCertificate (QR),
         and National Registry (auto-creating/re-activating certificate when overturned & granted).
      2. If grievance is upheld in favor of the university (FINAL_OVERTURNED_GRANTED or
         FINAL_OVERTURNED_REEVALUATE), automatically issues a Fee Refund Directive to
         DG_FINANCE_ADMIN to refund the grievance fee to the University President.
      3. Dispatches official ruling notice to the University President & submitter.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log, send_notification

    if legal_director.role != User.Roles.LEGAL_DIRECTOR and not legal_director.is_superuser:
        raise PermissionError("التوقيع القانوني على قرار التظلم وإرساله للجامعة مقتصر حصراً على مدير عام الشؤون القانونية.")

    if grievance.status != GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN:
        raise ValueError("قرار التظلم ليس في مرحلة انتظار التوقيع القانوني النهائي.")

    final_status = grievance.proposed_final_status
    valid_outcomes = (
        GrievanceAppeal.AppealStatus.FINAL_UPHELD,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
        GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
    )
    if final_status not in valid_outcomes:
        raise ValueError("منطوق قرار المجلس المقترح غير محدد أو غير صالح.")

    now = timezone.now()
    grievance.ruling_legal_signed_by = legal_director
    grievance.ruling_legal_signed_at = now
    grievance.ruling_legal_notes = notes.strip()
    grievance.ruling_dispatched_to_uni_by = legal_director
    grievance.ruling_dispatched_to_uni_at = now
    grievance.save(update_fields=[
        'ruling_legal_signed_by',
        'ruling_legal_signed_at',
        'ruling_legal_notes',
        'ruling_dispatched_to_uni_by',
        'ruling_dispatched_to_uni_at',
    ])

    transition_grievance_status(
        grievance=grievance,
        new_status=final_status,
        actor=legal_director,
        notes=(
            f"وقّع مدير عام الشؤون القانونية على قرار التظلم رقم ({grievance.final_decree_number}) "
            f"وأرسله رسمياً للجامعة المتظلمة مع التنفيذ التلقائي في السجل الوطني."
        ),
    )

    # Execute automated Certificate / Decision / National Registry / Refund Directive hooks
    _execute_post_ruling_hooks(
        grievance=grievance,
        final_status=final_status,
        chairman=grievance.resolved_by or legal_director,
    )

    record_audit_log(
        user=legal_director,
        action='GRIEVANCE_FINAL_RULING_LEGAL_SIGNED_DISPATCHED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"وقّع مدير عام الشؤون القانونية ({legal_director.get_full_name() or legal_director.username}) "
            f"على قرار المجلس رقم ({grievance.final_decree_number}) في التظلم ({grievance.grievance_number}) "
            f"وأرسله للجامعة ({grievance.institution.name}) وتم التعديل في سجل القرارات والسجل الوطني. "
            f"النتيجة: {GrievanceAppeal.AppealStatus(final_status).label}."
        ),
    )

    # Notify University President + Submitter (deduplicated)
    uni_recipients = {}
    if grievance.submitted_by_id:
        uni_recipients[grievance.submitted_by_id] = grievance.submitted_by
    for pres in User.objects.filter(
        role=User.Roles.UNIVERSITY_PRESIDENT,
        institution=grievance.institution,
        is_active=True,
    ):
        uni_recipients[pres.pk] = pres

    refund_note = (
        " كما تم توجيه الشؤون المالية تلقائياً بإرجاع رسوم التظلم إلى رئيس الجامعة."
        if grievance.refund_status == GrievanceAppeal.RefundStatus.PENDING_REFUND
        else ""
    )
    for u in uni_recipients.values():
        send_notification(
            user=u,
            title=f"قرار المجلس النهائي الموقع في التظلم ({grievance.grievance_number}) — قرار رقم ({grievance.final_decree_number})",
            message=(
                f"صدر ووقّع مدير عام الشؤون القانونية قرار مجلس الإدارة النهائي رقم ({grievance.final_decree_number}) "
                f"بشأن تظلمكم ({grievance.grievance_number}): [{grievance.get_status_display()}]. "
                f"تم تحديث سجل قرارات المجلس والسجل الوطني تلقائياً.{refund_note}"
            ),
            url=f"/grievances/{grievance.pk}/",
        )

    # Notify Secretariat (Sec 6) + Chairman + SecGen
    for u in User.objects.filter(
        role__in=[
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
        ],
        is_active=True,
    ):
        send_notification(
            user=u,
            title=f"تم توقيع وتنفيذ قرار التظلم ({grievance.grievance_number}) وإرساله للجامعة",
            message=(
                f"وقّع مدير عام الشؤون القانونية قرار التظلم رقم ({grievance.final_decree_number}) "
                f"وأرسله لجامعة ({grievance.institution.name}) وتم تحديث السجل الوطني. "
                f"النتيجة: {grievance.get_status_display()}."
            ),
            url=f"/grievances/{grievance.pk}/",
        )

    # If Grievance Succeeded -> Official Fee Refund Directive to DG Finance!
    if grievance.refund_status == GrievanceAppeal.RefundStatus.PENDING_REFUND:
        for fin in User.objects.filter(role=User.Roles.DG_FINANCE_ADMIN, is_active=True):
            send_notification(
                user=fin,
                title=f"توجيه رسمي بإرجاع رسوم التظلم ({grievance.grievance_number}) إلى رئيس جامعة {grievance.institution.name}",
                message=(
                    f"بناءً على صحة التظلم وقرار المجلس النهائي رقم ({grievance.final_decree_number}) "
                    f"لجامعة ({grievance.institution.name})، يُوجَّه سعادة مدير عام الشؤون المالية بإرجاع رسوم التظلم "
                    f"({grievance.fee_amount or 'المبلغ المدفوع'} ر.ي — سند الإخلاء: {grievance.finance_clearance_number or '—'}) "
                    f"إلى رئيس الجامعة وتوثيق سند الصرف/الاسترداد."
                ),
                url="/accreditation/dg-finance-hub/?section=2",
            )


@transaction.atomic
def process_grievance_fee_refund(
    *,
    grievance,
    finance_user,
    refund_voucher_number: str = '',
    refund_notes: str = '',
) -> None:
    """
    Phase 5: DG_FINANCE_ADMIN executes the Fee Refund Directive and notifies the University President.
    """
    from apps.grievances.models import GrievanceAppeal
    from apps.accounts.models import record_audit_log, send_notification

    if finance_user.role != User.Roles.DG_FINANCE_ADMIN and not finance_user.is_superuser:
        raise PermissionError("تنفيذ إرجاع رسوم التظلم مقتصر حصراً على مدير عام الشؤون المالية والإدارية.")

    if grievance.refund_status != GrievanceAppeal.RefundStatus.PENDING_REFUND:
        raise ValueError("لا يوجد توجيه قائم لإرجاع رسوم هذا التظلم أو تم تنفيذ الاسترداد مسبقاً.")

    now = timezone.now()
    grievance.refund_status = GrievanceAppeal.RefundStatus.REFUNDED
    grievance.refund_processed_by = finance_user
    grievance.refund_processed_at = now
    grievance.refund_voucher_number = (
        refund_voucher_number.strip()
        or f"GRV-REFUND-{now.year}-{grievance.pk:04d}"
    )
    grievance.refund_notes = refund_notes.strip()
    grievance.save(update_fields=[
        'refund_status',
        'refund_processed_by',
        'refund_processed_at',
        'refund_voucher_number',
        'refund_notes',
    ])

    record_audit_log(
        user=finance_user,
        action='GRIEVANCE_FEE_REFUNDED',
        target_model='GrievanceAppeal',
        target_id=grievance.pk,
        details=(
            f"أتم مدير عام الشؤون المالية ({finance_user.get_full_name() or finance_user.username}) "
            f"إرجاع رسوم التظلم ({grievance.grievance_number}) إلى رئيس جامعة ({grievance.institution.name}) "
            f"بموجب سند استرداد رقم ({grievance.refund_voucher_number}). {refund_notes}"
        ),
    )

    uni_recipients = {}
    if grievance.submitted_by_id:
        uni_recipients[grievance.submitted_by_id] = grievance.submitted_by
    for pres in User.objects.filter(
        role=User.Roles.UNIVERSITY_PRESIDENT,
        institution=grievance.institution,
        is_active=True,
    ):
        uni_recipients[pres.pk] = pres

    for u in uni_recipients.values():
        send_notification(
            user=u,
            title=f"تم إرجاع رسوم التظلم ({grievance.grievance_number}) — سند رقم ({grievance.refund_voucher_number})",
            message=(
                f"أتمت الإدارة العامة للشؤون المالية إرجاع رسوم التظلم ({grievance.grievance_number}) "
                f"إلى رئاسة جامعة ({grievance.institution.name}) بموجب سند استرداد رقم ({grievance.refund_voucher_number}). "
                f"{refund_notes}"
            ),
            url=f"/grievances/{grievance.pk}/",
        )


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

    max_votes = max(tally.values())
    top_choices = [choice for choice, cnt in tally.items() if cnt == max_votes]
    if len(top_choices) > 1:
        # Article 6 Tie-Break: Chairman's recorded vote prevails among tied top choices
        chair_vote = votes.filter(voter=chairman).first() or votes.filter(voter__role=User.Roles.COUNCIL_CHAIRMAN).first()
        if chair_vote and chair_vote.vote_choice in top_choices:
            winning_choice = chair_vote.vote_choice
        else:
            raise ValueError("نتيجة التصويت متعادلة؛ يجب تسجيل صوت رئيس المجلس المرجح لفض التعادل قبل إصدار الحكم النهائي.")
    else:
        winning_choice = top_choices[0]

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
    XC-1: Full synchronization with AccreditationApplication, SecretariatHubState,
    and Phase 10 6-Stage ImprovementSurveillanceCycle.
    """
    from apps.grievances.models import GrievanceAppeal, BlacklistedReviewerForApplication
    from apps.accreditation.models import (
        ApplicationStatus,
        ReviewTeamMember,
        SecretariatHubState,
        StageChoices,
    )

    application = grievance.decision.application

    if final_status == GrievanceAppeal.AppealStatus.FINAL_UPHELD:
        # Lock grievance — permanently non-appealable administratively
        grievance.is_closed = True
        grievance.save(update_fields=['is_closed'])

    elif final_status == GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED:
        # Update AccreditationDecision, AccreditationApplication, Certificate (National Registry),
        # activate Improvement Cycle, and trigger Fee Refund Directive!
        from apps.decisions.models import AccreditationDecision, AccreditationCertificate
        from apps.surveillance.cycle_service import auto_activate_improvement_cycle

        now = timezone.now()
        today = timezone.localdate()
        target_type = (
            grievance.overturn_target_decision_type
            if grievance.overturn_target_decision_type in (
                AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            )
            else AccreditationDecision.DecisionType.FULL_ACCREDITATION
        )
        target_app_status = (
            ApplicationStatus.CONDITIONAL_ACCREDITATION
            if target_type == AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION
            else ApplicationStatus.FULL_ACCREDITATION
        )

        decision = grievance.decision
        decision.legal_justifications = (
            f"[معدّل بموجب قرار التظلم رقم {grievance.final_decree_number or grievance.grievance_number}] "
            + (decision.legal_justifications or '')
        )
        decision.decision_type = target_type
        decision.save(update_fields=['legal_justifications', 'decision_type'])

        application.status = target_app_status
        application.current_stage = StageChoices.STAGE_7
        application.save(update_fields=['status', 'current_stage'])

        # Update existing Certificate OR auto-create one & sync National Registry immediately
        cert = getattr(decision, 'certificate', None)
        if cert is None:
            reg_code = f"CAQA-NR-{today.year}-GRV-{decision.pk:04d}"
            if AccreditationCertificate.objects.filter(national_registry_code=reg_code).exists():
                reg_code = f"CAQA-NR-{today.year}-GRV-{decision.pk:04d}-{grievance.pk}"
            cert = AccreditationCertificate.objects.create(
                decision=decision,
                national_registry_code=reg_code,
                issue_date=today,
                status=AccreditationCertificate.CertificateStatus.ACTIVE,
                is_revoked=False,
                chairman_signed_by=chairman,
                chairman_signed_at=now,
                is_published_in_registry=True,
                published_in_registry_at=now,
                published_in_registry_by=chairman,
                registry_verification_notes=(
                    f"أُصدرت ونُشرت تلقائياً في السجل الوطني بموجب قرار التظلم النهائي رقم ({grievance.final_decree_number or grievance.grievance_number})."
                ),
            )
            cert.generate_qr_code(f"/decisions/verify/{cert.certificate_uuid}/")
            cert.save(update_fields=['qr_code_image'])
        else:
            cert.status = AccreditationCertificate.CertificateStatus.ACTIVE
            cert.is_revoked = False
            cert.is_published_in_registry = True
            cert.published_in_registry_at = now
            cert.registry_verification_notes = (
                f"[محدّثة بموجب قرار التظلم رقم {grievance.final_decree_number or grievance.grievance_number}] "
                + (cert.registry_verification_notes or '')
            )
            cert.save(update_fields=[
                'status',
                'is_revoked',
                'is_published_in_registry',
                'published_in_registry_at',
                'registry_verification_notes',
            ])

        try:
            auto_activate_improvement_cycle(decision, actor=chairman)
        except Exception:
            pass

        grievance.is_closed = True
        grievance.refund_status = GrievanceAppeal.RefundStatus.PENDING_REFUND
        grievance.refund_ordered_at = now
        grievance.refund_ordered_by = chairman
        grievance.save(update_fields=['is_closed', 'refund_status', 'refund_ordered_at', 'refund_ordered_by'])

    elif final_status == GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_REEVALUATE:
        # 1. Reset application status, stage & SecretariatHubState back to External Review Team Nomination (Stage 3)
        now = timezone.now()
        application.status = ApplicationStatus.DESK_ACCEPTED
        application.current_stage = StageChoices.STAGE_3
        application.save(update_fields=['status', 'current_stage'])

        hub = SecretariatHubState.for_app(application)
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
        hub.sent_to_secgen = False
        hub.ready_for_secgen = False
        hub.save(update_fields=['desk_status', 'sent_to_secgen', 'ready_for_secgen', 'updated_at'])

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
        # 3. Trigger automatic Fee Refund Directive to DG Finance
        grievance.is_closed = True
        grievance.refund_status = GrievanceAppeal.RefundStatus.PENDING_REFUND
        grievance.refund_ordered_at = now
        grievance.refund_ordered_by = chairman
        grievance.save(update_fields=['is_closed', 'refund_status', 'refund_ordered_at', 'refund_ordered_by'])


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
        # 1. Notify Unified Secretariat (القسم 6: طلبات التظلم) — Strict Central Broker
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
            send_notification(
                user=u,
                title=f"وصول طلب تظلم جديد من جامعة: {grv_num} ({inst_name})",
                message=(
                    f"وصلت عريضة تظلم رسمية رقم ({grv_num}) من مؤسسة ({inst_name}) "
                    f"إلى القسم السادس بسكرتارية الأمانة لإرسالها إلى مدير عام الشؤون القانونية للفحص والتوقيع."
                ),
                url="/accreditation/secretariat-hub/?section=6",
            )
        # 2. Notify DG Finance (القسم 2) to verify fee receipt & issue Financial Clearance Certificate
        for u in User.objects.filter(role=User.Roles.DG_FINANCE_ADMIN, is_active=True):
            send_notification(
                user=u,
                title=f"سند رسوم تظلم جديد بانتظار الإخلاء المالي: {grv_num}",
                message=(
                    f"أرفقت مؤسسة ({inst_name}) سند سداد رسوم التظلم ({grv_num}). "
                    f"يرجى مراجعة السند وفق اللائحة المالية وإصدار سند الإخلاء المالي."
                ),
                url="/accreditation/dg-finance-hub/?section=2",
            )
        # 3. Notify submitter (confirmation)
        send_notification(
            user=grievance.submitted_by,
            title=f"تأكيد قيد عريضة التظلم: {grv_num}",
            message=(
                f"تم استلام وقيد عريضة تظلمكم برقم ({grv_num}) لدى سكرتارية الأمانة العامة رسمياً. "
                f"{'الملف مستوفٍ للميعاد القانوني.' if grievance.is_within_statutory_deadline else '⚠️ تنبيه: تجاوز الطعن المهلة القانونية — سيخضع للفحص الشكلي بشأن الميعاد.'}"
            ),
            url=f"/grievances/{grievance.pk}/",
        )

    elif event == GrievanceAppeal.AppealStatus.SENT_TO_LEGAL:
        for u in User.objects.filter(role=User.Roles.LEGAL_DIRECTOR, is_active=True):
            send_notification(
                user=u,
                title=f"تظلم محال من السكرتارية للفحص والتوقيع القانوني: {grv_num}",
                message=(
                    f"أحالت سكرتارية الأمانة طلب التظلم ({grv_num}) من ({inst_name}) "
                    f"للتأكد من مطابقته للوائح والقرارات والتوقيع عليه وإعادته للسكرتارية."
                ),
                url="/accreditation/legal-hub/?section=1",
            )

    elif event == GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC:
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
            send_notification(
                user=u,
                title=f"عودة تظلم موقّع من الشؤون القانونية للترحيل للأمين العام: {grv_num}",
                message=(
                    f"وقّع مدير عام الشؤون القانونية على التظلم ({grv_num}) وأعاده للقسم 6 بالسكرتارية. "
                    f"يرجى إرساله إلى أمين عام الأمانة العامة."
                ),
                url="/accreditation/secretariat-hub/?section=6",
            )

    elif event == GrievanceAppeal.AppealStatus.SENT_TO_SECGEN:
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY_GENERAL, is_active=True):
            send_notification(
                user=u,
                title=f"ملف تظلم موقّع قانونياً وارد من السكرتارية للرفع لرئيس المجلس: {grv_num}",
                message=(
                    f"أحالت السكرتارية ملف التظلم ({grv_num}) لمؤسسة ({inst_name}) بعد توقيع الشؤون القانونية "
                    f"لرفعه بمذكرة الأمين العام إلى رئيس مجلس الإدارة لتشكيل لجنة التظلم."
                ),
                url="/accreditation/secgen-hub/?section=2",
            )

    elif event in (GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN, GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED):
        for u in User.objects.filter(
            role__in=[User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True
        ):
            send_notification(
                user=u,
                title=f"تظلم مرفوع من الأمين العام لتشكيل لجنة التظلم: {grv_num}",
                message=(
                    f"رفع الأمين العام التظلم ({grv_num}) لمؤسسة ({inst_name}) بعد توقيع الشؤون القانونية. "
                    f"يرجى تشكيل لجنة التظلم من بين أعضاء مجلس الإدارة."
                ),
                url=f"/grievances/{grievance.pk}/form-committee/",
            )
        for u in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY_GENERAL, is_active=True):
            send_notification(
                user=u,
                title=f"نسخة متابعة: رفع التظلم ({grv_num}) لرئيس المجلس لتشكيل اللجنة",
                message=f"تم إرسال التظلم ({grv_num}) إلى رئيس المجلس لتشكيل لجنة التظلم من أعضاء المجلس.",
                url="/accreditation/secgen-hub/?section=2",
            )

    elif event == 'COMMITTEE_FORMED':
        try:
            for cm in grievance.committee.members.all().select_related('user'):
                send_notification(
                    user=cm.user,
                    title=f"تكليف بعضوية لجنة التظلم: {grv_num}",
                    message=(
                        f"تم تكليفكم ({cm.get_role_in_committee_display()}) في لجنة التظلم للتظلم ({grv_num}) — ({inst_name}). "
                        f"يرجى قبول التكليف وتوقيع إقرار النزاهة وعدم تعارض المصالح."
                    ),
                    url=f"/grievances/{grievance.pk}/coi-declaration/",
                )
        except Exception:
            pass

    elif event == GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER:
        for u in User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
            ],
            is_active=True,
        ):
            target_url = (
                "/accreditation/secgen-hub/?section=2"
                if u.role == User.Roles.COUNCIL_SECRETARY_GENERAL
                else "/decisions/chairman-hub/?section=4"
            )
            send_notification(
                user=u,
                title=f"اكتمال إقرارات النزاهة للجنة التظلم — بانتظار إرسال ملفات التقييم: {grv_num}",
                message=(
                    f"قبل جميع أعضاء لجنة التظلم التكليف ووقّعوا إقرارات النزاهة للتظلم ({grv_num}) — ({inst_name}). "
                    f"يرجى إرسال حزمة ملفات التقييم (التظلم، التقييم الذاتي والشواهد، التقرير الخارجي، قرار المجلس) إلى اللجنة."
                ),
                url=target_url,
            )

    elif event == GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION:
        try:
            for cm in grievance.committee.members.all().select_related('user'):
                send_notification(
                    user=cm.user,
                    title=f"تم تسليم حزمة ملفات التقييم للجنة التظلم: {grv_num}",
                    message=(
                        f"أُرسلت حزمة ملفات التقييم الكاملة (التظلم، التقييم الذاتي، التقييم الخارجي، قرار المجلس) "
                        f"للتظلم ({grv_num}) — ({inst_name}). يمكنكم الآن فحص الملفات وإعداد تقرير اللجنة."
                    ),
                    url=f"/grievances/{grievance.pk}/workspace/",
                )
        except Exception:
            pass

    elif event == GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL:
        for u in User.objects.filter(role=User.Roles.LEGAL_DIRECTOR, is_active=True):
            send_notification(
                user=u,
                title=f"تقرير لجنة التظلم بانتظار التوقيع القانوني: {grv_num}",
                message=(
                    f"أودعت لجنة التظلم تقريرها النهائي للتظلم ({grv_num}) — ({inst_name}). "
                    f"يرجى مراجعة التقرير والتوقيع القانوني عليه لرفعه إلى رئيس المجلس."
                ),
                url="/accreditation/legal-hub/?section=1",
            )

    elif event == GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED:
        for u in User.objects.filter(
            role__in=[User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True,
        ):
            send_notification(
                user=u,
                title=f"تقرير لجنة التظلم موقّع قانونياً وجاهز لجلسة التصويت: {grv_num}",
                message=(
                    f"وقّع مدير عام الشؤون القانونية على تقرير لجنة التظلم ({grv_num}) — ({inst_name}). "
                    f"الملف جاهز الآن لدى رئيس المجلس لإنشاء جلسة تصويت وإدراج كافة التقارير وسند الإخلاء المالي."
                ),
                url="/decisions/chairman-hub/?section=4",
            )

    elif event == 'REFERRED_TO_COUNCIL':
        target_url = (
            f"/decisions/phase3/meetings/{grievance.docketed_meeting_id}/"
            if grievance.docketed_meeting_id
            else f"/grievances/{grievance.pk}/council-vote/"
        )
        for u in User.objects.filter(
            role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True
        ):
            send_notification(
                user=u,
                title=f"إدراج ملف التظلم في جلسة مجلس الإدارة: {grv_num}",
                message=(
                    f"أُدرج ملف التظلم ({grv_num}) لمؤسسة ({inst_name}) بكامل مرفقاته الـ 5 "
                    f"(بما فيها تقرير لجنة التظلم وسند الإخلاء المالي) في جدول أعمال جلسة مجلس الإدارة للبت والتصويت."
                ),
                url=target_url,
            )

    elif event == GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN:
        for u in User.objects.filter(role=User.Roles.LEGAL_DIRECTOR, is_active=True):
            send_notification(
                user=u,
                title=f"قرار المجلس حول التظلم ({grv_num}) بانتظار التوقيع القانوني والإرسال للجامعة",
                message=(
                    f"أصدر رئيس مجلس الإدارة القرار رقم ({grievance.final_decree_number}) بشأن التظلم ({grv_num}) "
                    f"لمؤسسة ({inst_name}) بناءً على نتائج التصويت في الجلسة الرسمية. "
                    f"يرجى مراجعته والتوقيع القانوني عليه لإرساله للجامعة المتظلمة وتنفيذ أثره."
                ),
                url="/accreditation/legal-hub/?section=1",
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
