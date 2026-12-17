"""
Unified Lifecycle Engine for Policies, Regulations, Official Circulars & Compliance Tracking
============================================================================================
يدير الدورة الكاملة للوائح والسياسات والتعاميم والوثائق التنظيمية من لحظة الإنشاء كمسودة
حتى المراجعة القانونية وإقرار المجلس والمصادقة الوزارية والنشر والتنفيذ والإقرار بالعلم:

  1. الإنشاء كمسودة (DRAFT) من الإدارات المختصة / السكرتارية / القيادة العليا -> إشعار السكرتارية (القسم 7).
  2. التوزيع المركزي عبر سكرتارية الأمانة (القسم 7) -> مدير الشؤون القانونية (UNDER_LEGAL_REVIEW).
  3. الرأي القانوني (LEGAL_CLEARED / NEEDS_LEGAL_REVISION) -> العودة للسكرتارية (القسم 7).
  4. الرفع التنفيذي من الأمين العام -> رئيس المجلس (SUBMITTED_TO_COUNCIL).
  5. الإدراج في جلسة المجلس / إقرار رئيس المجلس -> المصادقة الوزارية (PENDING_RATIFICATION + SovereignTransaction).
  6. المصادقة الوزارية (RATIFIED) بقرار وزاري وتاريخ سريان.
  7. النشر والتعميم والنفاذ الفعلي (EFFECTIVE):
     - أرشفة الإصدار السابق تلقائياً (SUPERSEDED).
     - مزامنة الوثيقة في "مكتبتي" ومستودع المؤسسات حسب نطاق النشر المستهدف.
     - تفعيل إشعارات التنفيذ التشغيلي (المالية لرسوم الخدمات، التقييم لأدلة المعايير، القانونية للحوكمة).
     - فتح سجل الإقرار بالعلم والتنفيذ (PolicyAcknowledgment) لجميع الجهات المستهدفة.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, UserDocument, DocumentShare, record_audit_log, send_notification
from apps.accreditation.phase1_views import _dedupe_users
from apps.accreditation.phase2_views import get_council_secretary_users
from apps.accreditation.secretariat_hub_views import _log_sec_action
from apps.standards.models import StandardVersion
from .models import (
    CouncilPolicy,
    PolicyAcknowledgment,
    OfficialCircular,
    CircularAcknowledgment,
    CouncilMeeting,
    CouncilAgendaItem,
    SovereignTransaction,
)


POLICY_DRAFT_CREATOR_ROLES = {
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_FINANCE_ADMIN,
    User.Roles.DG_QUALITY,
    User.Roles.LEGAL_DIRECTOR,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.MINISTER,
    User.Roles.PRIME_MINISTER,
    User.Roles.ADMIN,
}

POLICY_PUBLISHER_ROLES = {
    User.Roles.MINISTER,
    User.Roles.PRIME_MINISTER,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.ADMIN,
}

CIRCULAR_ISSUER_ROLES = {
    User.Roles.MINISTER,
    User.Roles.PRIME_MINISTER,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.ADMIN,
}

GOVERNANCE_OVERSIGHT_ROLES = POLICY_DRAFT_CREATOR_ROLES | {User.Roles.BOARD_MEMBER}

UNIVERSITY_ROLES = {
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_DEAN,
    User.Roles.COLLEGE_QUALITY_OFFICER,
}

INTERNAL_DIRECTORATE_ROLES = {
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_FINANCE_ADMIN,
    User.Roles.DG_QUALITY,
    User.Roles.LEGAL_DIRECTOR,
    User.Roles.IT_DIRECTOR,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
}

COUNCIL_GOVERNANCE_ROLES = {
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.MINISTER,
    User.Roles.PRIME_MINISTER,
}


def can_create_policy_draft(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in POLICY_DRAFT_CREATOR_ROLES))


def can_publish_policy(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in POLICY_PUBLISHER_ROLES))


def can_issue_circular(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in CIRCULAR_ISSUER_ROLES))


def get_audience_roles(target_audience):
    if target_audience == CouncilPolicy.TargetAudience.UNIVERSITIES_ONLY:
        return UNIVERSITY_ROLES | COUNCIL_GOVERNANCE_ROLES
    if target_audience == CouncilPolicy.TargetAudience.INTERNAL_DIRECTORATES:
        return INTERNAL_DIRECTORATE_ROLES | COUNCIL_GOVERNANCE_ROLES
    if target_audience == CouncilPolicy.TargetAudience.EXTERNAL_REVIEWERS:
        return {User.Roles.EXTERNAL_REVIEWER, User.Roles.DG_EVALUATION} | COUNCIL_GOVERNANCE_ROLES
    if target_audience == CouncilPolicy.TargetAudience.COUNCIL_GOVERNANCE:
        return COUNCIL_GOVERNANCE_ROLES | {User.Roles.LEGAL_DIRECTOR}
    # ALL_STAKEHOLDERS
    return (
        UNIVERSITY_ROLES
        | INTERNAL_DIRECTORATE_ROLES
        | COUNCIL_GOVERNANCE_ROLES
        | {User.Roles.EXTERNAL_REVIEWER}
    )


def is_user_in_audience(user, target_audience):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.role in [User.Roles.ADMIN, User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.COUNCIL_SECRETARY, User.Roles.MINISTER, User.Roles.PRIME_MINISTER]:
        return True
    return user.role in get_audience_roles(target_audience)


def get_audience_users(target_audience):
    roles = list(get_audience_roles(target_audience))
    return _dedupe_users(
        User.objects.filter(
            role__in=roles,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def sync_single_policy_to_library(policy, actor=None):
    """مزامنة فورية للائحة/السياسة النافذة في مكتبتي ومستودع المؤسسات للجهات المستهدفة."""
    owner = (
        policy.published_by
        or policy.ratified_by
        or actor
        or User.objects.filter(role=User.Roles.COUNCIL_CHAIRMAN, is_active=True).first()
        or User.objects.filter(is_superuser=True).first()
    )
    if not owner:
        return None

    decree_tag = f" [قرار وزاري: {policy.ministerial_decree_number}]" if policy.ministerial_decree_number else ""
    title = f"لائحة / سياسة نافذة: {policy.title} (v{policy.version_number}){decree_tag}"
    desc = (
        f"نوع الوثيقة: {policy.get_policy_type_display()} | "
        f"الحالة: {policy.get_status_display()} | "
        f"نطاق التطبيق: {policy.get_target_audience_display()} | "
        f"الخلاصة: {policy.summary[:240]}"
    )

    doc, created = UserDocument.objects.get_or_create(
        title=title,
        doc_type=UserDocument.DocumentType.OFFICIAL_LETTER,
        defaults={
            'owner': owner,
            'description': desc,
            'system_source_url': "/decisions/policies/registry/",
            'file': policy.document_file if policy.document_file else None,
        },
    )
    if not created:
        doc.description = desc
        doc.system_source_url = "/decisions/policies/registry/"
        if policy.document_file and not doc.file:
            doc.file = policy.document_file
        doc.save(update_fields=['description', 'system_source_url', 'file'])

    for recipient in get_audience_users(policy.target_audience):
        if recipient.pk != owner.pk:
            DocumentShare.objects.get_or_create(
                document=doc,
                sender=owner,
                recipient=recipient,
                defaults={
                    'notes': f"تعميم ونشر رسمي للائحة/السياسة النافذة ({policy.title} v{policy.version_number}) للاطلاع والتنفيذ."
                },
            )
    return doc


def sync_single_circular_to_library(circular, actor=None):
    """مزامنة فورية للتعميم الرسمي المنشور في مكتبتي ومستودع المؤسسات للجهات المستهدفة."""
    owner = (
        circular.issued_by
        or actor
        or User.objects.filter(role=User.Roles.COUNCIL_CHAIRMAN, is_active=True).first()
        or User.objects.filter(is_superuser=True).first()
    )
    if not owner:
        return None

    title = f"تعميم رسمي [{circular.circular_number}]: {circular.title}"
    desc = (
        f"التصنيف: {circular.get_circular_type_display()} | "
        f"تاريخ الإصدار: {circular.issue_date} | "
        f"{circular.body[:240]}"
    )
    doc, created = UserDocument.objects.get_or_create(
        title=title,
        doc_type=UserDocument.DocumentType.OFFICIAL_LETTER,
        defaults={
            'owner': owner,
            'description': desc,
            'system_source_url': "/decisions/policies/registry/?tab=circulars",
            'file': circular.attachment if circular.attachment else None,
        },
    )
    if not created:
        doc.description = desc
        if circular.attachment and not doc.file:
            doc.file = circular.attachment
        doc.save(update_fields=['description', 'file'])

    for recipient in get_audience_users(circular.target_audience):
        if recipient.pk != owner.pk:
            DocumentShare.objects.get_or_create(
                document=doc,
                sender=owner,
                recipient=recipient,
                defaults={
                    'notes': f"تعميم رسمي رقم ({circular.circular_number}): {circular.title}"
                },
            )
    return doc


# ==============================================================================
# 1. إنشاء مسودة لائحة / سياسة جديدة (المرحلة 1 من الدورة)
# ==============================================================================

@login_required
def policy_create_draft(request):
    """
    إنشاء مسودة لائحة أو سياسة جديدة (DRAFT) من الإدارات المختصة أو السكرتارية أو القيادة العليا.
    تُسجّل وتُحال تلقائياً إلى سكرتارية الأمانة العامة (القسم 7) لبدء مسار المراجعة القانونية والإقرار.
    """
    if not can_create_policy_draft(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنشاء مسودات اللوائح والسياسات مخصص حصراً للإدارات العامة وسكرتارية الأمانة وقيادة المجلس والوزارة."
        )

    if request.method == 'POST':
        from apps.accreditation.views import _validate_uploaded_file

        title = request.POST.get('title', '').strip()
        policy_type = request.POST.get('policy_type', CouncilPolicy.PolicyType.EXECUTIVE_REGULATION).strip()
        version_number = request.POST.get('version_number', '1.0').strip() or '1.0'
        target_audience = request.POST.get('target_audience', CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS).strip()
        summary = request.POST.get('summary', '').strip()
        supersedes_id = request.POST.get('supersedes_policy_id', '').strip()
        standard_version_id = request.POST.get('linked_standard_version_id', '').strip()
        doc_file = request.FILES.get('document_file')
        next_url = _safe_policy_next_url(request, '/decisions/policies/registry/?tab=drafts')

        if doc_file:
            ok_f, err_f = _validate_uploaded_file(doc_file)
            if not ok_f:
                messages.error(request, err_f)
                return redirect(next_url)

        if not title or not summary:
            messages.error(request, "يرجى إدخال عنوان اللائحة/السياسة وخلاصة الأهداف والمواد الأساسية.")
            return redirect(next_url)

        if policy_type not in dict(CouncilPolicy.PolicyType.choices):
            policy_type = CouncilPolicy.PolicyType.EXECUTIVE_REGULATION
        if target_audience not in dict(CouncilPolicy.TargetAudience.choices):
            target_audience = CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS

        supersedes_obj = CouncilPolicy.objects.filter(pk=supersedes_id).first() if supersedes_id.isdigit() else None
        std_ver_obj = StandardVersion.objects.filter(pk=standard_version_id).first() if standard_version_id.isdigit() else None

        with transaction.atomic():
            seq = CouncilPolicy.objects.count() + 1
            ref_code = f"POL-{timezone.now().year}-{seq:03d}"
            policy = CouncilPolicy.objects.create(
                reference_code=ref_code,
                title=title,
                policy_type=policy_type,
                version_number=version_number,
                proposed_by=request.user,
                proposing_department=request.user.get_role_display(),
                target_audience=target_audience,
                supersedes_policy=supersedes_obj,
                linked_standard_version=std_ver_obj,
                council_session_ref="",
                submission_date=timezone.now().date(),
                summary=summary,
                document_file=doc_file,
                status=CouncilPolicy.RatificationStatus.DRAFT,
            )

            _log_sec_action(
                section_number=7,
                action_code='POLICY_DRAFT_CREATED',
                title=f"إنشاء مسودة لائحة/سياسة جديدة ({ref_code}): {policy.title} v{policy.version_number}",
                actor=request.user,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=f"الجهة المقترحة: {policy.proposing_department} | نطاق النشر: {policy.get_target_audience_display()}",
            )
            record_audit_log(
                user=request.user,
                action='COUNCIL_POLICY_DRAFT_CREATED',
                target_model='CouncilPolicy',
                target_id=policy.pk,
                details=f"إنشاء مسودة لائحة/سياسة ({ref_code} - {policy.title}) بواسطة ({request.user.get_role_display()}).",
                request=request,
            )

            # إشعار حصري لسكرتارية الأمانة العامة (القسم 7) لاستلام المسودة وإحالتها للشؤون القانونية
            for sec in get_council_secretary_users():
                if sec.pk != request.user.pk:
                    send_notification(
                        user=sec,
                        title=f"مسودة لائحة/سياسة جديدة واردة للقسم 7 ({ref_code})",
                        message=(
                            f"أعدّ ({request.user.get_full_name() or request.user.username} — {request.user.get_role_display()}) "
                            f"مسودة ({policy.get_policy_type_display()}) بعنوان: ({policy.title} v{policy.version_number}). "
                            f"يرجى مراجعتها وإحالتها من القسم 7 إلى الشؤون القانونية."
                        ),
                        url="/accreditation/secretariat-hub/?section=7",
                    )

        messages.success(
            request,
            f"تم تسجيل مسودة اللائحة/السياسة ({policy.reference_code}: {policy.title}) وإحالتها إلى سكرتارية الأمانة العامة (القسم 7) بنجاح."
        )
        return redirect(next_url)

    return redirect('/decisions/policies/registry/?tab=drafts')


def _safe_policy_next_url(request, default_url):
    from django.utils.http import url_has_allowed_host_and_scheme
    candidate = (request.POST.get('next_url') or request.GET.get('next_url') or '').strip()
    if candidate and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return candidate
    return default_url


LOCKED_POLICY_STATUSES = {
    CouncilPolicy.RatificationStatus.RATIFIED,
    CouncilPolicy.RatificationStatus.EFFECTIVE,
    CouncilPolicy.RatificationStatus.SUPERSEDED,
}


@login_required
def policy_revise_draft(request, policy_pk):
    """
    تعديل مسودة لائحة معادة من الشؤون القانونية أو من معالي الوزير وإعادة رفعها للسكرتارية (القسم 7).
    """
    from apps.accreditation.views import _validate_uploaded_file

    if not can_create_policy_draft(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل مسودات اللوائح والسياسات.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if policy.status in LOCKED_POLICY_STATUSES:
        return HttpResponseForbidden("اللائحة مصادق عليها أو نافذة رسمياً ولا يمكن تعديلها كمسودة (يرجى إنشاء إصدار جديد بديل).")

    if request.method == 'POST':
        new_summary = request.POST.get('summary', '').strip()
        new_version = request.POST.get('version_number', '').strip()
        new_file = request.FILES.get('document_file')
        revision_notes = request.POST.get('revision_notes', '').strip()
        next_url = _safe_policy_next_url(request, '/decisions/policies/registry/?tab=drafts')

        if new_file:
            ok_f, err_f = _validate_uploaded_file(new_file)
            if not ok_f:
                messages.error(request, err_f)
                return redirect(next_url)

        with transaction.atomic():
            if new_summary:
                policy.summary = new_summary
            if new_version:
                policy.version_number = new_version
            if new_file:
                policy.document_file = new_file
            policy.status = CouncilPolicy.RatificationStatus.DRAFT
            policy.save()

            _log_sec_action(
                section_number=7,
                action_code='POLICY_DRAFT_REVISED',
                title=f"تحديث وإعادة رفع مسودة اللائحة ({policy.title} v{policy.version_number}) بعد الملاحظات",
                actor=request.user,
                target_role=User.Roles.COUNCIL_SECRETARY,
                notes=revision_notes,
            )
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"إعادة رفع مسودة لائحة معدلة: {policy.title}",
                    message=f"تم تعديل اللائحة ({policy.title} v{policy.version_number}) استجابةً للملاحظات وإعادتها للقسم 7. {revision_notes}",
                    url="/accreditation/secretariat-hub/?section=7",
                )
        messages.success(request, f"تم تحديث مسودة ({policy.title} v{policy.version_number}) وإعادة إرسالها لسكرتارية الأمانة العامة.")
        return redirect(next_url)

    return redirect('/decisions/policies/registry/?tab=drafts')


# ==============================================================================
# 2. إدراج اللائحة في جلسة مجلس الإدارة للتصويت (رئيس المجلس فقط)
# ==============================================================================

@login_required
def chairman_docket_policy_in_meeting(request, policy_pk):
    """
    إدراج لائحة أو سياسة كبند رسمي في جدول أعمال جلسة مجلس إدارة للتداول والتصويت عليها.
    """
    if not (request.user.is_superuser or request.user.role in [User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN]):
        return HttpResponseForbidden("غير مصرح لك: إدراج اللوائح في جلسات مجلس الإدارة مخصص حصراً لرئاسة المجلس.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if policy.status in LOCKED_POLICY_STATUSES:
        return HttpResponseForbidden("اللائحة مصادق عليها أو نافذة رسمياً ولا يمكن إعادة إدراجها في جلسة مجلس إدارة.")

    if request.method == 'POST':
        meeting_id = request.POST.get('meeting_id', '').strip()
        meeting = CouncilMeeting.objects.filter(pk=meeting_id).first() if meeting_id.isdigit() else None
        if not meeting:
            messages.error(request, "يرجى اختيار جلسة مجلس إدارة صالحة لإدراج اللائحة فيها.")
            return redirect('/decisions/chairman-hub/?section=4')
        if meeting.status in [
            CouncilMeeting.MeetingStatus.COMPLETED,
            CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
            CouncilMeeting.MeetingStatus.CANCELLED,
        ]:
            return HttpResponseForbidden("لا يمكن إدراج لائحة في جلسة منتهية أو ملغاة.")

        with transaction.atomic():
            order_num = meeting.agenda_items.count() + 1
            CouncilAgendaItem.objects.get_or_create(
                meeting=meeting,
                policy=policy,
                defaults={
                    'item_number': f"بند-{order_num}",
                    'position': order_num,
                    'title': f"إقرار لائحة/سياسة: {policy.title} (v{policy.version_number})",
                    'item_category': CouncilAgendaItem.ItemCategory.REGULATIONS_BYLAWS,
                    'referring_entity': policy.proposing_department or 'الأمانة العامة للمجلس',
                    'description': policy.summary,
                    'initial_recommendation': f"توصية الإدارة القانونية: {policy.legal_opinion_notes or 'مستوفية للعرض على المجلس'}",
                    'required_action': CouncilAgendaItem.RequiredAction.APPROVAL,
                    'status': CouncilAgendaItem.ItemStatus.SCHEDULED,
                },
            )
            policy.council_meeting = meeting
            policy.council_session_ref = f"جلسة رقم ({meeting.meeting_number}) بتاريخ {meeting.meeting_date}"
            policy.status = CouncilPolicy.RatificationStatus.SUBMITTED_TO_COUNCIL
            policy.save(update_fields=['council_meeting', 'council_session_ref', 'status', 'updated_at'])

            _log_sec_action(
                section_number=7,
                action_code='CHAIRMAN_DOCKETED_POLICY_IN_MEETING',
                title=f"إدراج اللائحة ({policy.title}) في جدول أعمال الجلسة ({meeting.meeting_number})",
                actor=request.user,
                target_role=User.Roles.BOARD_MEMBER,
                notes=policy.council_session_ref,
            )

        messages.success(request, f"تم إدراج اللائحة ({policy.title}) في جدول أعمال الجلسة ({meeting.meeting_number}) بنجاح.")
    return redirect('/decisions/chairman-hub/?section=4')


# ==============================================================================
# 3. النشر والتعميم والنفاذ الفعلي للائحة المصادق عليها (EFFECTIVE)
# ==============================================================================

@login_required
def publish_and_enforce_policy(request, policy_pk):
    """
    المرحلة 7: تفعيل النشر والتعميم الرسمي للائحة المصادق عليها وزارياً (RATIFIED -> EFFECTIVE):
      1. ترقية الحالة إلى EFFECTIVE وتثبيت تاريخ النشر والناشر.
      2. أرشفة الإصدار السابق (supersedes_policy) تلقائياً إلى SUPERSEDED.
      3. مزامنة الوثيقة في مكتبتي ومستودع المؤسسات لجميع الجهات ضمن target_audience.
      4. تفعيل إشعارات التنفيذ التشغيلي حسب نوع اللائحة (المالية / التقييم / القانونية).
      5. إشعار جميع الجهات المستهدفة لفتح الإقرار بالعلم والالتزام بالتنفيذ.
    """
    if not can_publish_policy(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: نشر وتعميم اللوائح والسياسات النافذة مخصص حصراً لمعالي الوزير أو رئيس المجلس أو الأمين العام أو سكرتارية الأمانة."
        )

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    next_url = _safe_policy_next_url(request, '/decisions/policies/registry/')

    if policy.status not in [
        CouncilPolicy.RatificationStatus.RATIFIED,
        CouncilPolicy.RatificationStatus.EFFECTIVE,
    ]:
        messages.error(request, "لا يمكن نشر وتعميم اللائحة قبل صدور المصادقة الوزارية الرسمية (RATIFIED).")
        return redirect(next_url)

    if request.method == 'POST':
        with transaction.atomic():
            policy.status = CouncilPolicy.RatificationStatus.EFFECTIVE
            policy.published_at = timezone.now()
            policy.published_by = request.user
            if not policy.effective_date:
                policy.effective_date = timezone.now().date()
            policy.save(update_fields=['status', 'published_at', 'published_by', 'effective_date', 'updated_at'])

            # أرشفة الإصدار السابق تلقائياً إن وجد
            if policy.supersedes_policy_id:
                old_pol = policy.supersedes_policy
                old_pol.status = CouncilPolicy.RatificationStatus.SUPERSEDED
                old_pol.save(update_fields=['status', 'updated_at'])

            # تفعيل إصدار المعايير الوطنية المرتبط باللائحة تلقائياً وتقاعد السابق (Phase 3 Live Wiring)
            activated_std_ver = None
            if policy.linked_standard_version_id:
                std_ver = policy.linked_standard_version
                if std_ver.is_weight_balanced or not std_ver.categories.exists():
                    StandardVersion.objects.filter(
                        track=std_ver.track,
                        academic_sector=std_ver.academic_sector,
                        status=StandardVersion.VersionStatus.ACTIVE,
                    ).exclude(pk=std_ver.pk).update(
                        status=StandardVersion.VersionStatus.RETIRED,
                        is_locked=True,
                    )
                    std_ver.status = StandardVersion.VersionStatus.ACTIVE
                    if policy.ministerial_decree_number:
                        std_ver.adoption_decree = policy.ministerial_decree_number
                    std_ver.effective_date = policy.effective_date or timezone.localdate()
                    if not std_ver.governing_regulation_ref:
                        std_ver.governing_regulation_ref = f"{policy.title} (v{policy.version_number})"
                    std_ver.save(update_fields=[
                        'status', 'adoption_decree', 'effective_date',
                        'governing_regulation_ref', 'updated_at',
                    ])
                    activated_std_ver = std_ver
                    record_audit_log(
                        user=request.user,
                        action='STANDARD_VERSION_ACTIVATED_BY_POLICY',
                        target_model='StandardVersion',
                        target_id=std_ver.pk,
                        details=(
                            f"تفعيل تلقائي لإصدار المعايير ({std_ver.title} v{std_ver.version_number}) "
                            f"وتقاعد الإصدار السابق بموجب نفاذ اللائحة الوزارية ({policy.title} — {policy.ministerial_decree_number or 'معتمدة'})."
                        ),
                        request=request,
                    )
                else:
                    messages.warning(
                        request,
                        f"تنبيه: تعذّر التفعيل التلقائي لإصدار المعايير المرتبط ({std_ver.title}) لأن مجموع أوزانه ({std_ver.total_weight}%) لا يساوي 100.00%."
                    )

            # مزامنة في مكتبتي ومستودع الجامعات
            sync_single_policy_to_library(policy, actor=request.user)

            # سجل الإجراء والتدقيق
            _log_sec_action(
                section_number=7,
                action_code='POLICY_PUBLISHED_EFFECTIVE',
                title=f"نشر وتعميم اللائحة النافذة ({policy.title} v{policy.version_number}) — {policy.get_target_audience_display()}",
                actor=request.user,
                target_role='ALL',
                notes=f"القرار الوزاري: {policy.ministerial_decree_number or 'معتمد'} | النفاذ: {policy.effective_date}",
            )
            record_audit_log(
                user=request.user,
                action='COUNCIL_POLICY_PUBLISHED_EFFECTIVE',
                target_model='CouncilPolicy',
                target_id=policy.pk,
                details=f"نشر وتعميم اللائحة النافذة ({policy.title} v{policy.version_number}) على ({policy.get_target_audience_display()}).",
                request=request,
            )

            # 1) إشعار جميع الجهات ضمن النطاق المستهدف
            recipients = get_audience_users(policy.target_audience)
            for recip in recipients:
                if recip.pk == request.user.pk:
                    continue
                send_notification(
                    user=recip,
                    title=f"تعميم ونشر لائحة/سياسة نافذة رسمياً: {policy.title}",
                    message=(
                        f"صدرت ونُشرت رسمياً ({policy.get_policy_type_display()}): ({policy.title} — الإصدار {policy.version_number}) "
                        f"بموجب القرار الوزاري ({policy.ministerial_decree_number or 'المعتمد'}) وتبدأ النفاذ من ({policy.effective_date}). "
                        f"يرجى فتح السجل الوطني للوائح وتأكيد العلم والالتزام بالتنفيذ."
                    ),
                    url="/decisions/policies/registry/",
                )

            # 2) ربط التنفيذ التشغيلي بالإدارة التنفيذية المختصة حسب نوع اللائحة
            if policy.policy_type == CouncilPolicy.PolicyType.FEES_SCHEDULE:
                for fin in User.objects.filter(role=User.Roles.DG_FINANCE_ADMIN, is_active=True, approval_status=User.ApprovalStatus.APPROVED):
                    send_notification(
                        user=fin,
                        title=f"توجيه تنفيذي مالي: تطبيق لائحة الرسوم الجديدة ({policy.title})",
                        message=f"يرجى تحديث جدول الرسوم وأجور الخدمات في النظام (FeeSchedule) وفقاً للائحة النافذة ({policy.title}) بالقرار الوزاري ({policy.ministerial_decree_number}).",
                        url="/accreditation/dg-finance-hub/?section=3",
                    )
            elif policy.policy_type == CouncilPolicy.PolicyType.ACCREDITATION_STANDARDS:
                for ev in User.objects.filter(
                    role__in=[User.Roles.DG_EVALUATION, User.Roles.DG_ACCREDITATION],
                    is_active=True,
                    approval_status=User.ApprovalStatus.APPROVED,
                ):
                    send_notification(
                        user=ev,
                        title=f"توجيه تنفيذي فني: تفعيل دليل المعايير المعتمد ({policy.title})",
                        message=f"تم نشر دليل المعايير ({policy.title} v{policy.version_number}) ليصبح المرجع المعتمد في التقييم الذاتي والمراجعة الخارجية.",
                        url="/standards/",
                    )

        messages.success(
            request,
            f"تم نشر وتعميم اللائحة ({policy.title} v{policy.version_number}) كوثيقة نافذة رسمياً وإشعار ({len(recipients)}) مستخدم/جهة ضمن النطاق المستهدف."
        )

    return redirect(next_url)


# ==============================================================================
# 4. الإقرار بالعلم والالتزام بالتنفيذ من الجهات المستهدفة
# ==============================================================================

@login_required
def policy_acknowledge(request, policy_pk):
    """
    تأكيد العلم والالتزام بالتنفيذ على لائحة/سياسة نافذة من قبل رئيس الجامعة أو مسؤول الجودة أو المدير العام أو المراجع.
    """
    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if not policy.is_published_effective:
        return HttpResponseForbidden("لا يمكن تسجيل إقرار العلم إلا على اللوائح المصادق عليها والنافذة رسمياً.")

    if not is_user_in_audience(request.user, policy.target_audience):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع أو الإقرار على هذه اللائحة خارج نطاقك المصرح.")

    if request.method == 'POST':
        impl_status = request.POST.get('implementation_status', PolicyAcknowledgment.ImplementationStatus.ACKNOWLEDGED).strip()
        if impl_status not in dict(PolicyAcknowledgment.ImplementationStatus.choices):
            impl_status = PolicyAcknowledgment.ImplementationStatus.ACKNOWLEDGED
        compliance_notes = request.POST.get('compliance_notes', '').strip()

        with transaction.atomic():
            ack, _ = PolicyAcknowledgment.objects.update_or_create(
                policy=policy,
                user=request.user,
                defaults={
                    'institution': getattr(request.user, 'institution', None),
                    'implementation_status': impl_status,
                    'compliance_notes': compliance_notes,
                },
            )
            record_audit_log(
                user=request.user,
                action='POLICY_ACKNOWLEDGED',
                target_model='PolicyAcknowledgment',
                target_id=ack.pk,
                details=f"تأكيد ({ack.get_implementation_status_display()}) للائحة ({policy.title}) بواسطة ({request.user.username}).",
                request=request,
            )

            if impl_status == PolicyAcknowledgment.ImplementationStatus.IMPLEMENTED:
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"تأكيد تنفيذ والتزام بلائحة نافذة: {policy.title}",
                        message=(
                            f"أكّد ({request.user.get_full_name() or request.user.username} — {request.user.get_role_display()}) "
                            f"اكتمال التنفيذ والالتزام الكامل باللائحة ({policy.title}). {compliance_notes}"
                        ),
                        url="/decisions/policies/registry/",
                    )

        messages.success(request, f"تم توثيق موقفك ({ack.get_implementation_status_display()}) بشأن اللائحة ({policy.title}) بنجاح.")

    return redirect('/decisions/policies/registry/')


# ==============================================================================
# 5. التعاميم والوثائق التنظيمية الرسمية (OfficialCircular)
# ==============================================================================

@login_required
def circular_create(request):
    """إنشاء (ونشر فوري اختياري) لتعميم أو وثيقة تنظيمية رسمية."""
    if not can_issue_circular(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إصدار التعاميم والوثائق التنظيمية الرسمية مخصص حصراً لمعالي الوزير أو رئيس المجلس أو الأمين العام أو سكرتارية الأمانة."
        )

    if request.method == 'POST':
        from apps.accreditation.views import _validate_uploaded_file

        title = request.POST.get('title', '').strip()
        circular_number = request.POST.get('circular_number', '').strip()
        circular_type = request.POST.get('circular_type', OfficialCircular.CircularType.COUNCIL_DIRECTIVE).strip()
        target_audience = request.POST.get('target_audience', CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS).strip()
        body = request.POST.get('body', '').strip()
        linked_policy_id = request.POST.get('linked_policy_id', '').strip()
        attachment = request.FILES.get('attachment')
        publish_now = request.POST.get('publish_now', '1') == '1'
        next_url = _safe_policy_next_url(request, '/decisions/policies/registry/?tab=circulars')

        if attachment:
            ok_f, err_f = _validate_uploaded_file(attachment)
            if not ok_f:
                messages.error(request, err_f)
                return redirect(next_url)

        if not title or not body:
            messages.error(request, "يرجى إدخال عنوان التعميم ونص التوجيه الرسمي.")
            return redirect(next_url)

        if circular_type not in dict(OfficialCircular.CircularType.choices):
            circular_type = OfficialCircular.CircularType.COUNCIL_DIRECTIVE
        if target_audience not in dict(CouncilPolicy.TargetAudience.choices):
            target_audience = CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS

        linked_pol = CouncilPolicy.objects.filter(pk=linked_policy_id).first() if linked_policy_id.isdigit() else None

        with transaction.atomic():
            if not circular_number:
                seq = OfficialCircular.objects.count() + 1
                circular_number = f"CIR-{timezone.now().year}-{seq:04d}"

            circular = OfficialCircular.objects.create(
                circular_number=circular_number,
                title=title,
                circular_type=circular_type,
                body=body,
                attachment=attachment,
                target_audience=target_audience,
                linked_policy=linked_pol,
                issued_by=request.user,
                issue_date=timezone.now().date(),
                effective_date=timezone.now().date() if publish_now else None,
                is_published=publish_now,
                published_at=timezone.now() if publish_now else None,
            )

            _log_sec_action(
                section_number=7,
                action_code='OFFICIAL_CIRCULAR_CREATED',
                title=f"إصدار تعميم رسمي ({circular.circular_number}): {circular.title}",
                actor=request.user,
                target_role='ALL' if publish_now else User.Roles.COUNCIL_SECRETARY,
                notes=f"النطاق: {circular.get_target_audience_display()} | منشور: {'نعم' if publish_now else 'مسودة'}",
            )
            record_audit_log(
                user=request.user,
                action='OFFICIAL_CIRCULAR_CREATED',
                target_model='OfficialCircular',
                target_id=circular.pk,
                details=f"إصدار تعميم رسمي ({circular.circular_number}): {circular.title}",
                request=request,
            )

            if publish_now:
                sync_single_circular_to_library(circular, actor=request.user)
                for recip in get_audience_users(circular.target_audience):
                    if recip.pk != request.user.pk:
                        send_notification(
                            user=recip,
                            title=f"تعميم رسمي جديد ({circular.circular_number}): {circular.title}",
                            message=f"صدر ({circular.get_circular_type_display()}) رقم ({circular.circular_number}): {circular.body[:180]}",
                            url="/decisions/policies/registry/?tab=circulars",
                        )

        messages.success(
            request,
            f"تم {'إصدار ونشر وتعميم' if publish_now else 'حفظ مسودة'} التعميم الرسمي ({circular.circular_number}: {circular.title}) بنجاح."
        )
        return redirect(next_url)

    return redirect('/decisions/policies/registry/?tab=circulars')


@login_required
def circular_publish(request, circular_pk):
    """نشر وتعميم مسودة تعميم رسمي محفوظة مسبقاً."""
    if not can_issue_circular(request.user):
        return HttpResponseForbidden("غير مصرح لك بنشر وتعميم التعاميم الرسمية.")

    circular = get_object_or_404(OfficialCircular, pk=circular_pk)
    if request.method == 'POST':
        with transaction.atomic():
            circular.is_published = True
            circular.published_at = timezone.now()
            circular.effective_date = circular.effective_date or timezone.now().date()
            circular.save(update_fields=['is_published', 'published_at', 'effective_date', 'updated_at'])

            sync_single_circular_to_library(circular, actor=request.user)
            for recip in get_audience_users(circular.target_audience):
                if recip.pk != request.user.pk:
                    send_notification(
                        user=recip,
                        title=f"تعميم رسمي جديد ({circular.circular_number}): {circular.title}",
                        message=f"صدر ({circular.get_circular_type_display()}) رقم ({circular.circular_number}): {circular.body[:180]}",
                        url="/decisions/policies/registry/?tab=circulars",
                    )
        messages.success(request, f"تم نشر وتعميم ({circular.circular_number}) بنجاح.")
    return redirect('/decisions/policies/registry/?tab=circulars')


@login_required
def circular_acknowledge(request, circular_pk):
    """تأكيد الاطلاع والعلم بالتعميم الرسمي."""
    circular = get_object_or_404(OfficialCircular, pk=circular_pk, is_published=True)
    if not is_user_in_audience(request.user, circular.target_audience):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على هذا التعميم.")

    if request.method == 'POST':
        notes = request.POST.get('notes', '').strip()
        CircularAcknowledgment.objects.update_or_create(
            circular=circular,
            user=request.user,
            defaults={
                'institution': getattr(request.user, 'institution', None),
                'notes': notes,
            },
        )
        messages.success(request, f"تم تأكيد اطلاعك وعلمك بالتعميم الرسمي ({circular.circular_number}).")
    return redirect('/decisions/policies/registry/?tab=circulars')


# ==============================================================================
# 6. السجل الوطني الموحد للوائح والسياسات والتعاميم النافذة (لكل أدوار النظام)
# ==============================================================================

@login_required
def published_policies_registry(request):
    """
    السجل الوطني الرسمي للوائح والسياسات والتعاميم والوثائق التنظيمية:
    - يرى كل مستخدم اللوائح والتعاميم النافذة ضمن نطاقه مع زر تأكيد العلم والالتزام.
    - ترى القيادة والإدارات وسكرتارية الأمانة المسودات قيد الدورة الـ 7 وإحصائيات الامتثال.
    """
    user = request.user
    active_tab = request.GET.get('tab', 'effective').strip()
    search_q = request.GET.get('q', '').strip()
    is_governance = bool(user.is_superuser or user.role in GOVERNANCE_OVERSIGHT_ROLES)

    all_policies_qs = CouncilPolicy.objects.select_related(
        'proposed_by', 'legal_reviewed_by', 'ratified_by', 'published_by', 'council_meeting', 'supersedes_policy', 'linked_standard_version'
    ).prefetch_related('acknowledgments__user', 'acknowledgments__institution').order_by('-effective_date', '-updated_at')

    if search_q:
        all_policies_qs = all_policies_qs.filter(
            Q(title__icontains=search_q) | Q(reference_code__icontains=search_q) | Q(summary__icontains=search_q)
        )

    effective_policies = []
    for p in all_policies_qs.filter(status__in=[CouncilPolicy.RatificationStatus.EFFECTIVE, CouncilPolicy.RatificationStatus.RATIFIED]):
        if is_user_in_audience(user, p.target_audience):
            my_ack = p.acknowledgments.filter(user=user).first()
            effective_policies.append({
                'policy': p,
                'my_ack': my_ack,
                'ack_count': p.acknowledgments.count(),
                'impl_count': p.acknowledgments.filter(implementation_status=PolicyAcknowledgment.ImplementationStatus.IMPLEMENTED).count(),
            })

    draft_and_active_pipeline = []
    if is_governance:
        pipeline_statuses = [
            CouncilPolicy.RatificationStatus.DRAFT,
            CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW,
            CouncilPolicy.RatificationStatus.LEGAL_CLEARED,
            CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION,
            CouncilPolicy.RatificationStatus.SUBMITTED_TO_COUNCIL,
            CouncilPolicy.RatificationStatus.COUNCIL_APPROVED,
            CouncilPolicy.RatificationStatus.PENDING_RATIFICATION,
            CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS,
        ]
        draft_and_active_pipeline = list(all_policies_qs.filter(status__in=pipeline_statuses))

    archived_policies = []
    for p in all_policies_qs.filter(status__in=[CouncilPolicy.RatificationStatus.SUPERSEDED, CouncilPolicy.RatificationStatus.REJECTED]):
        if is_governance or is_user_in_audience(user, p.target_audience):
            archived_policies.append(p)

    # التعاميم الرسمية
    circulars_qs = OfficialCircular.objects.select_related('issued_by', 'linked_policy').prefetch_related('acknowledgments').order_by('-issue_date', '-created_at')
    if search_q:
        circulars_qs = circulars_qs.filter(
            Q(title__icontains=search_q) | Q(circular_number__icontains=search_q) | Q(body__icontains=search_q)
        )
    if not is_governance:
        circulars_qs = circulars_qs.filter(is_published=True, is_active=True)

    visible_circulars = []
    for c in circulars_qs:
        if is_governance or is_user_in_audience(user, c.target_audience):
            visible_circulars.append({
                'circular': c,
                'my_ack': c.acknowledgments.filter(user=user).first(),
                'ack_count': c.acknowledgments.count(),
            })

    context = {
        'active_tab': active_tab,
        'search_q': search_q,
        'is_governance': is_governance,
        'can_create_draft': can_create_policy_draft(user),
        'can_publish_policy': can_publish_policy(user),
        'can_issue_circular': can_issue_circular(user),
        'effective_policies': effective_policies,
        'draft_and_active_pipeline': draft_and_active_pipeline,
        'archived_policies': archived_policies,
        'visible_circulars': visible_circulars,
        'policy_types': CouncilPolicy.PolicyType.choices,
        'audience_choices': CouncilPolicy.TargetAudience.choices,
        'circular_types': OfficialCircular.CircularType.choices,
        'impl_choices': PolicyAcknowledgment.ImplementationStatus.choices,
        'existing_effective_for_supersede': CouncilPolicy.objects.filter(
            status__in=[CouncilPolicy.RatificationStatus.EFFECTIVE, CouncilPolicy.RatificationStatus.RATIFIED]
        ).order_by('-updated_at')[:30],
        'standard_versions': StandardVersion.objects.order_by('-id')[:15],
    }
    return render(request, 'decisions/policies_registry.html', context)
