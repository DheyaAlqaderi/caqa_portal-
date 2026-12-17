"""
System Administrator Exclusive Deletion & Cleanup Engine for Drafts & Board Nominations.

STRICT RBAC:
  - Accessible ONLY to System Administrator (User.Roles.ADMIN or is_superuser).
  - Strictly returns 403 Forbidden for EVERY other role (including IT_DIRECTOR, MINISTER,
    PRIME_MINISTER, COUNCIL_CHAIRMAN, COUNCIL_SECRETARY_GENERAL, BOARD_MEMBER, UNIVERSITY_PRESIDENT).

GLOBAL REMOVAL ACROSS ALL STAKEHOLDERS:
  - Deletes the target BoardNomination, CouncilPolicy (draft/under-review/policy), OfficialCircular,
    or Draft record (CouncilMeeting/AccreditationApplication/OpeningRequest in DRAFT state) atomically,
    along with its uploaded files, Secretariat dispatches, PolicyAcknowledgments, linked agenda items,
    stakeholder Notifications, and Library UserDocument copies so it disappears immediately for EVERY
    stakeholder in the portal, while preserving an immutable AuditLog record.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.accounts.models import Notification, User, UserDocument, record_audit_log
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.decisions.models import (
    BoardNomination,
    CouncilAgendaItem,
    CouncilMeeting,
    CouncilPolicy,
    OfficialCircular,
)
from apps.institutions.models import OpeningRequest


def _is_strict_system_admin(user) -> bool:
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.ADMIN))


def _safe_next_redirect(request, fallback_url: str):
    nxt = request.POST.get('next', '').strip() or request.GET.get('next', '').strip()
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(fallback_url)


def _safe_delete_file(file_field):
    if file_field and getattr(file_field, 'name', ''):
        try:
            file_field.delete(save=False)
        except Exception:
            pass


@login_required
def admin_drafts_nominations_hub(request):
    """Central System Admin Hub to inspect & permanently delete Nominations, Policy Drafts, and System Drafts."""
    if not _is_strict_system_admin(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: صلاحية حذف المسودات والترشيحات مخصصة حصراً لمدير النظام فقط."
        )

    active_tab = request.GET.get('tab', 'nominations').strip()
    if active_tab not in ('nominations', 'policies', 'other_drafts'):
        active_tab = 'nominations'

    nominations = BoardNomination.objects.select_related('created_by', 'appointed_user', 'pm_endorsed_by').order_by('-created_at')
    policies = CouncilPolicy.objects.select_related('proposed_by', 'ratified_by', 'legal_reviewed_by').order_by('-updated_at', '-created_at')
    circulars = OfficialCircular.objects.select_related('issued_by').order_by('-created_at')
    draft_meetings = CouncilMeeting.objects.filter(status=CouncilMeeting.MeetingStatus.DRAFT).order_by('-created_at')
    draft_apps = AccreditationApplication.objects.filter(status=ApplicationStatus.DRAFT).select_related('institution', 'college', 'program', 'applicant_user').order_by('-created_at')
    draft_openings = OpeningRequest.objects.filter(stage=OpeningRequest.Stage.STAGE_1_DRAFT).select_related('institution', 'target_college', 'submitted_by').order_by('-created_at')

    other_count = circulars.count() + draft_meetings.count() + draft_apps.count() + draft_openings.count()

    return render(request, 'decisions/admin_drafts_nominations_hub.html', {
        'active_tab': active_tab,
        'nominations': nominations,
        'policies': policies,
        'circulars': circulars,
        'draft_meetings': draft_meetings,
        'draft_apps': draft_apps,
        'draft_openings': draft_openings,
        'nominations_count': nominations.count(),
        'policies_count': policies.count(),
        'other_count': other_count,
    })


@login_required
@require_POST
def admin_delete_nomination(request, pk):
    """Permanently deletes a BoardNomination across ALL stakeholders (ADMIN / Superuser ONLY)."""
    if not _is_strict_system_admin(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: حذف الترشيحات من النظام إجراء حصري لمدير النظام فقط."
        )

    nom = get_object_or_404(BoardNomination, pk=pk)
    nom_id = nom.pk
    nominee_name = nom.nominee_name
    letter_ref = nom.nomination_letter_ref or ''
    status_label = nom.get_status_display()
    pos_label = nom.get_proposed_position_display()

    with transaction.atomic():
        # 1. Remove related stakeholder Notifications pointing to this nomination
        notif_q = Q(message__icontains=nominee_name, url__icontains='nominations') | (
            Q(title__icontains=nominee_name) & Q(title__icontains='ترشيح')
        )
        if letter_ref:
            notif_q |= Q(message__icontains=letter_ref) | Q(title__icontains=letter_ref)
        Notification.objects.filter(notif_q).delete()

        # 2. Remove related UserDocument library copies across all users
        doc_q = Q(doc_type='NOMINATION', title__icontains=nominee_name)
        if letter_ref:
            doc_q |= Q(title__icontains=letter_ref) | Q(description__icontains=letter_ref)
        UserDocument.objects.filter(doc_q).delete()

        # 3. Clean uploaded files & delete the BoardNomination (cascades SecretariatItemDispatch)
        _safe_delete_file(nom.nomination_document)
        _safe_delete_file(nom.decree_document)
        nom.delete()

        record_audit_log(
            user=request.user,
            action='ADMIN_DELETED_BOARD_NOMINATION',
            target_model='BoardNomination',
            target_id=nom_id,
            details=(
                f"حذف نهائي شامل لملف الترشيح رقم (#{nom_id}) للمرشح ({nominee_name} — {pos_label} — "
                f"الحالة السابقة: {status_label} — مرجع: {letter_ref or 'بدون'}) من النظام لدى جميع المستهدفين بواسطة مدير النظام (@{request.user.username})."
            ),
            request=request,
        )

    messages.success(
        request,
        f"تم الحذف النهائي لترشيح «{nominee_name}» وإزالة كافة آثاره وإشعاراته لدى جميع مستهدفي النظام بنجاح."
    )
    return _safe_next_redirect(request, reverse('decisions:admin_drafts_nominations_hub') + '?tab=nominations')


@login_required
@require_POST
def admin_delete_policy(request, pk):
    """Permanently deletes a CouncilPolicy / Draft Policy across ALL stakeholders (ADMIN / Superuser ONLY)."""
    if not _is_strict_system_admin(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: حذف مسودات اللوائح والسياسات من النظام إجراء حصري لمدير النظام فقط."
        )

    pol = get_object_or_404(CouncilPolicy, pk=pk)
    pol_id = pol.pk
    pol_title = pol.title
    ref_code = pol.reference_code or ''
    status_label = pol.get_status_display()
    pol_type = pol.get_policy_type_display()

    with transaction.atomic():
        # 1. Remove any meeting agenda items bound strictly to this policy
        CouncilAgendaItem.objects.filter(policy=pol).delete()

        # 2. Remove related stakeholder Notifications across all users
        notif_q = Q(message__icontains=pol_title) | Q(title__icontains=pol_title)
        if ref_code:
            notif_q |= Q(message__icontains=ref_code) | Q(title__icontains=ref_code)
        Notification.objects.filter(notif_q).delete()

        # 3. Remove related UserDocument library copies across all users
        doc_q = Q(doc_type='POLICY', title__icontains=pol_title)
        if ref_code:
            doc_q |= Q(title__icontains=ref_code) | Q(description__icontains=ref_code)
        UserDocument.objects.filter(doc_q).delete()

        # 4. Delete attached PDF file & delete the CouncilPolicy (cascades PolicyAcknowledgment & SecretariatItemDispatch)
        _safe_delete_file(pol.document_file)
        pol.delete()

        record_audit_log(
            user=request.user,
            action='ADMIN_DELETED_COUNCIL_POLICY',
            target_model='CouncilPolicy',
            target_id=pol_id,
            details=(
                f"حذف نهائي شامل لمسودة/وثيقة ({pol_type}: {pol_title} — مرجع: {ref_code or 'بدون'} — "
                f"الحالة السابقة: {status_label}) من النظام لدى جميع المستهدفين بواسطة مدير النظام (@{request.user.username})."
            ),
            request=request,
        )

    messages.success(
        request,
        f"تم الحذف النهائي لـ «{pol_title}» وإزالة كافة آثاره وإشعاراته لدى جميع مستهدفي النظام بنجاح."
    )
    return _safe_next_redirect(request, reverse('decisions:admin_drafts_nominations_hub') + '?tab=policies')


@login_required
@require_POST
def admin_delete_draft_record(request, record_type, pk):
    """
    Permanently deletes other draft records or circulars across ALL stakeholders (ADMIN / Superuser ONLY):
      - circular: OfficialCircular
      - meeting_draft: CouncilMeeting (DRAFT only)
      - application_draft: AccreditationApplication (DRAFT only)
      - opening_draft: OpeningRequest (STAGE_1_DRAFT only)
    """
    if not _is_strict_system_admin(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: حذف المسودات إجراء حصري لمدير النظام فقط."
        )

    with transaction.atomic():
        if record_type == 'circular':
            obj = get_object_or_404(OfficialCircular, pk=pk)
            label = f"تعميم ({obj.circular_number}: {obj.title})"
            Notification.objects.filter(Q(message__icontains=obj.circular_number) | Q(title__icontains=obj.title)).delete()
            _safe_delete_file(obj.attachment)
            obj.delete()
        elif record_type == 'meeting_draft':
            obj = get_object_or_404(CouncilMeeting, pk=pk, status=CouncilMeeting.MeetingStatus.DRAFT)
            label = f"مسودة جلسة مجلس الإدارة ({obj.meeting_number})"
            Notification.objects.filter(Q(message__icontains=obj.meeting_number) | Q(title__icontains=obj.meeting_number)).delete()
            obj.delete()
        elif record_type == 'application_draft':
            obj = get_object_or_404(AccreditationApplication, pk=pk, status=ApplicationStatus.DRAFT)
            label = f"مسودة طلب اعتماد ({obj.application_number})"
            Notification.objects.filter(Q(message__icontains=obj.application_number)).delete()
            obj.delete()
        elif record_type == 'opening_draft':
            obj = get_object_or_404(OpeningRequest, pk=pk, stage=OpeningRequest.Stage.STAGE_1_DRAFT)
            label = f"مسودة طلب افتتاح ({obj.request_number}: {obj.proposed_name})"
            Notification.objects.filter(Q(message__icontains=obj.request_number)).delete()
            obj.delete()
        else:
            return HttpResponseForbidden("نوع السجل المطلوب حذفه غير مدعوم.")

        record_audit_log(
            user=request.user,
            action='ADMIN_DELETED_DRAFT_RECORD',
            target_model=record_type,
            target_id=pk,
            details=f"حذف نهائي شامل لـ ({label}) من النظام لدى جميع المستهدفين بواسطة مدير النظام (@{request.user.username}).",
            request=request,
        )

    messages.success(request, f"تم الحذف النهائي لـ «{label}» وإزالته لدى جميع مستهدفي النظام بنجاح.")
    return _safe_next_redirect(request, reverse('decisions:admin_drafts_nominations_hub') + '?tab=other_drafts')
