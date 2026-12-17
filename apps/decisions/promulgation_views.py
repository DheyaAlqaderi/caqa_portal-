"""
Phase 9: Execution & Public Promulgation (مرحلة التنفيذ والإشهار) Views.

Implements the dual-track parallel lifecycle triggered when the Council Chairman
electronically signs the Final Accreditation Decision & Digital Certificate:

Track 1 — Internal Track (المسار الداخلي):
  - Secretariat (COUNCIL_SECRETARY_GENERAL / DG_ACCREDITATION / COUNCIL_SECRETARY)
    reviews certificate metadata (registry code, type, start/expiry dates) and
    activates "النشر في السجل الوطني وتفعيل QR" (`publish_certificate_to_registry`).

Track 2 — External Track (المسار الخارجي):
  - Official External Notices (`AccreditationExternalNotice`) to:
    * Ministry of Higher Education & Scientific Research (`MINISTRY_HIGHER_ED`)
    * Relevant Regulatory Bodies (`SUPREME_MEDICAL_COUNCIL`, `ENGINEERING_SYNDICATE`, etc.)
  - SecGen drafts/edits & submits to Chairman (`secgen_create_external_notice`, `secgen_submit_notice_to_chairman`).
  - Chairman signs & dispatches (`chairman_sign_dispatch_notice`) -> records `SovereignTransaction`
    and notifies Minister of Higher Education + Media Director.
  - Minister confirms receipt & inclusion in official accredited/admission lists (`minister_acknowledge_notice`).
  - Printable official letter (`notice_print_view`).
  - Dedicated 3-Section `MEDIA_DIRECTOR` Hub (`media_hub_dashboard`) & Press Release publisher
    (`media_publish_press_release`) strictly enforcing BOTH prerequisites:
      (1) certificate.is_published_in_registry == True
      (2) Ministry of Higher Education notice is SIGNED_AND_DISPATCHED or ACKNOWLEDGED_BY_MINISTRY
  - Public News / Press Releases page (`public_press_releases_view`).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationExternalNotice,
    AccreditationPressRelease,
    SovereignTransaction,
)
from apps.decisions.phase3_views import (
    _dedupe_users,
    get_chairman_users,
    get_secgen_users,
    get_university_decision_trio,
)


# ------------------------------------------------------------------------------
# Role Authorization Helpers (Strict RBAC)
# ------------------------------------------------------------------------------

REGISTRY_PUBLISHERS = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.DG_ACCREDITATION,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.ADMIN,
)

SECGEN_NOTICE_DRAFTERS = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.ADMIN,
)

MEDIA_HUB_ROLES = (
    User.Roles.MEDIA_DIRECTOR,
    User.Roles.ADMIN,
)


def _can_publish_registry(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in REGISTRY_PUBLISHERS))


def _can_draft_external_notice(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in SECGEN_NOTICE_DRAFTERS))


def _is_chairman_actor(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Roles.COUNCIL_CHAIRMAN))


def _is_minister_actor(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in [User.Roles.MINISTER, User.Roles.ADMIN]))


def _is_media_director_actor(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in MEDIA_HUB_ROLES))


def _get_active_users_by_roles(roles):
    return list(
        User.objects.filter(
            role__in=roles,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def _safe_redirect(request, default_url):
    from django.utils.http import url_has_allowed_host_and_scheme
    next_url = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(default_url)


# ==============================================================================
# 1. INTERNAL TRACK: SECRETARIAT REGISTRY PUBLICATION & QR ACTIVATION
# ==============================================================================

@login_required
def publish_certificate_to_registry(request, cert_pk):
    """
    Secretariat (COUNCIL_SECRETARY_GENERAL / DG_ACCREDITATION / COUNCIL_SECRETARY)
    reviews certificate metadata and activates public publication in the National
    Accreditation Registry + activates public QR verification.
    """
    if not _can_publish_registry(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تفعيل النشر في السجل الوطني ورمز التحقق QR مخصص حصراً للأمانة العامة "
            "(أمين عام المجلس، مدير عام الاعتماد والتراخيص، أو سكرتارية الأمانة)."
        )

    cert = get_object_or_404(
        AccreditationCertificate.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
        ),
        pk=cert_pk,
    )
    decision = cert.decision
    application = decision.application

    if request.method == 'POST':
        notes = request.POST.get('registry_verification_notes', '').strip()
        registry_code_override = request.POST.get('national_registry_code', '').strip()

        with transaction.atomic():
            if registry_code_override and registry_code_override != cert.national_registry_code:
                if not AccreditationCertificate.objects.exclude(pk=cert.pk).filter(
                    national_registry_code=registry_code_override
                ).exists():
                    cert.national_registry_code = registry_code_override

            cert.is_published_in_registry = True
            cert.published_in_registry_at = timezone.now()
            cert.published_in_registry_by = request.user
            cert.registry_verification_notes = (
                notes or "تمت مراجعة وتدقيق بيانات الشهادة (الرقم المرجعي، نوع الاعتماد، وتاريخ الانتهاء) وتفعيل النشر العام."
            )
            cert.generate_qr_code(request.build_absolute_uri(f"/decisions/verify/{cert.certificate_uuid}/"))
            cert.save()

            record_audit_log(
                user=request.user,
                action='CERTIFICATE_PUBLISHED_TO_NATIONAL_REGISTRY',
                target_model='AccreditationCertificate',
                target_id=cert.pk,
                details=(
                    f"تفعيل النشر في السجل الوطني العام ورمز التحقق QR للشهادة ({cert.national_registry_code}) "
                    f"لـ ({application.institution.name})."
                ),
                request=request,
            )

            # Log Secretariat action using exact SecretariatActionLog field names (M-1)
            try:
                from apps.accreditation.models import SecretariatActionLog
                SecretariatActionLog.objects.create(
                    application=application,
                    actor=request.user,
                    section_number=7,
                    action_code='REGISTRY_PUBLISHED',
                    title=f"تفعيل النشر في السجل الوطني العام وتفعيل رمز QR للشهادة ({cert.national_registry_code}).",
                )
            except Exception:
                pass

            # Notify University Trio
            for u in _dedupe_users(get_university_decision_trio(application)):
                send_notification(
                    user=u,
                    title=f"تم إدراج شهادتكم في السجل الوطني العام وتفعيل رمز QR ({cert.national_registry_code})",
                    message=(
                        f"أتمّت الأمانة العامة مراجعة شهادة الاعتماد رقم ({cert.national_registry_code}) لـ ({application.institution.name}) "
                        f"وأصبحت متاحة الآن للجمهور والجهات الخارجية في السجل الوطني العام للاعتماد الأكاديمي."
                    ),
                    url=f"/decisions/verify/{cert.certificate_uuid}/",
                )

            # Notify Chairman
            for chair in get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"تم تنفيذ النشر في السجل الوطني للشهادة ({cert.national_registry_code})",
                    message=(
                        f"فعّلت الأمانة العامة نشر الشهادة رقم ({cert.national_registry_code}) لـ ({application.institution.name}) "
                        f"في السجل الوطني العام وفعّلت رمز التحقق الرقمي QR."
                    ),
                    url=f"/decisions/certificate/{cert.pk}/",
                )

            # Notify Media Director (status update: ready if Ministry notice is also dispatched!)
            ready_now = cert.is_ready_for_press_release
            for media_user in _get_active_users_by_roles([User.Roles.MEDIA_DIRECTOR]):
                send_notification(
                    user=media_user,
                    title=(
                        f"جاهز للإعلان العام: اكتملت شروط نشر البيان الصحفي ({cert.national_registry_code})"
                        if ready_now else
                        f"تحديث المسار الداخلي: تم النشر في السجل الوطني ({cert.national_registry_code})"
                    ),
                    message=(
                        f"تم نشر الشهادة ({cert.national_registry_code}) لـ ({application.institution.name}) في السجل الوطني العام. "
                        + (
                            "ونظراً لاكتمال إخطار وزارة التعليم العالي، يمكنك الآن إصدار البيان الصحفي الرسمي للجمهور."
                            if ready_now else
                            "بانتظار توقيع وإرسال مذكرة إخطار وزارة التعليم العالي لفتح صلاحية إصدار البيان الصحفي."
                        )
                    ),
                    url="/decisions/media-hub/?section=1",
                )

        messages.success(
            request,
            f"تمت مراجعة الشهادة ({cert.national_registry_code}) وتفعيل نشرها في السجل الوطني العام وتفعيل رمز التحقق الرقمي (QR) بنجاح."
        )

    return _safe_redirect(request, f"/decisions/certificate/{cert.pk}/")


# ==============================================================================
# 2. EXTERNAL TRACK: OFFICIAL NOTICES TO MINISTRY & SOVEREIGN/REGULATORY BODIES
# ==============================================================================

@login_required
def secgen_create_external_notice(request, decision_pk):
    """
    Secretary General / Secretariat drafts an additional External Notice memo
    (e.g., for Supreme Medical Council, Engineering Syndicate, or Other Regulatory Body).
    """
    if not _can_draft_external_notice(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إعداد مذكرات الإخطار للوزارة والجهات السيادية مخصص لمكتب الأمين العام والأمانة العامة."
        )

    decision = get_object_or_404(
        AccreditationDecision.objects.select_related('application__institution', 'application__program'),
        pk=decision_pk,
    )
    cert = getattr(decision, 'certificate', None)
    application = decision.application

    if request.method == 'POST':
        authority_type = request.POST.get('target_authority_type', '').strip()
        authority_name = request.POST.get('target_authority_name', '').strip()
        memo_subject = request.POST.get('memo_subject', '').strip()
        memo_body = request.POST.get('memo_body', '').strip()
        send_immediately = request.POST.get('send_to_chairman') == '1'

        valid_types = dict(AccreditationExternalNotice.AuthorityType.choices)
        if authority_type not in valid_types:
            messages.error(request, "يرجى اختيار نوع الجهة المستلمة بشكل صحيح.")
            return _safe_redirect(request, "/accreditation/secgen-hub/?section=4")

        if not authority_name:
            authority_name = valid_types[authority_type]

        target_label = (
            f"برنامج ({application.program.name}) بجامعة ({application.institution.name})"
            if application.program else f"مؤسسة ({application.institution.name})"
        )
        if not memo_subject:
            memo_subject = f"إخطار رسمي بقرار الاعتماد الأكاديمي ({decision.decree_number}) لـ {target_label}"
        if not memo_body:
            cert_code = cert.national_registry_code if cert else decision.decree_number
            memo_body = (
                f"الأخ/ {authority_name} المحترم،\n"
                f"نحيطكم علماً بصدور قرار مجلس الاعتماد الأكاديمي رقم ({decision.decree_number}) "
                f"بمنح [{decision.get_decision_type_display()}] لـ {target_label} بموجب الشهادة رقم ({cert_code}) "
                f"السارية حتى ({decision.expiry_date or '—'})؛ مرفق صورة طبق الأصل من القرار والشهادة."
            )

        prefix_map = {
            AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED: 'MOHE',
            AccreditationExternalNotice.AuthorityType.SUPREME_MEDICAL_COUNCIL: 'MED',
            AccreditationExternalNotice.AuthorityType.ENGINEERING_SYNDICATE: 'ENG',
            AccreditationExternalNotice.AuthorityType.OTHER_REGULATORY_BODY: 'REG',
        }
        seq = AccreditationExternalNotice.objects.filter(decision=decision).count() + 1
        notice_number = f"EXT-{prefix_map.get(authority_type, 'REG')}-{timezone.now().year}-{application.pk:04d}-{seq}"

        with transaction.atomic():
            status_val = (
                AccreditationExternalNotice.NoticeStatus.SENT_FOR_CHAIRMAN_SIGN
                if send_immediately else
                AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN
            )
            notice = AccreditationExternalNotice.objects.create(
                decision=decision,
                certificate=cert,
                notice_number=notice_number,
                target_authority_type=authority_type,
                target_authority_name=authority_name,
                memo_subject=memo_subject,
                memo_body=memo_body,
                status=status_val,
                prepared_by=request.user,
            )

            record_audit_log(
                user=request.user,
                action='EXTERNAL_NOTICE_CREATED',
                target_model='AccreditationExternalNotice',
                target_id=notice.pk,
                details=f"إنشاء مذكرة إخطار خارجية ({notice.notice_number}) إلى ({authority_name}).",
                request=request,
            )

            if send_immediately:
                for chair in get_chairman_users():
                    send_notification(
                        user=chair,
                        title=f"مذكرة إخطار خارجية للتوقيع: {authority_name} ({notice.notice_number})",
                        message=(
                            f"أعدّ مكتب الأمين العام مذكرة الإخطار رقم ({notice.notice_number}) الموجهة إلى ({authority_name}) "
                            f"بشأن قرار الاعتماد ({decision.decree_number}) لـ ({application.institution.name})؛ بانتظار توقيعكم وإرسالها."
                        ),
                        url="/decisions/chairman-hub/?section=6",
                    )

        messages.success(
            request,
            f"تم إعداد مذكرة الإخطار الرسمية ({notice.notice_number}) إلى ({authority_name}) بنجاح."
        )

    return _safe_redirect(request, "/accreditation/secgen-hub/?section=4")


@login_required
def secgen_submit_notice_to_chairman(request, notice_pk):
    """
    Secretary General reviews/edits a draft External Notice memo and submits it
    to the Council Chairman for electronic signature & official dispatch.
    """
    if not _can_draft_external_notice(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: رفع مسودة مذكرة الإخطار لتوقيع رئيس المجلس مخصص لمكتب الأمين العام والأمانة العامة."
        )

    notice = get_object_or_404(
        AccreditationExternalNotice.objects.select_related(
            'decision__application__institution',
            'certificate',
        ),
        pk=notice_pk,
    )

    if notice.status in [
        AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
        AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
    ]:
        return HttpResponseForbidden("تم توقيع وإرسال هذه المذكرة رسمياً ولا يمكن تعديلها أو إعادة رفعها.")

    if request.method == 'POST':
        subject = request.POST.get('memo_subject', '').strip()
        body = request.POST.get('memo_body', '').strip()
        target_name = request.POST.get('target_authority_name', '').strip()

        with transaction.atomic():
            if subject:
                notice.memo_subject = subject
            if body:
                notice.memo_body = body
            if target_name:
                notice.target_authority_name = target_name
            notice.prepared_by = request.user
            notice.status = AccreditationExternalNotice.NoticeStatus.SENT_FOR_CHAIRMAN_SIGN
            notice.save()

            record_audit_log(
                user=request.user,
                action='EXTERNAL_NOTICE_SUBMITTED_TO_CHAIRMAN',
                target_model='AccreditationExternalNotice',
                target_id=notice.pk,
                details=f"رفع مذكرة الإخطار ({notice.notice_number}) إلى رئيس المجلس للتوقيع والإرسال لـ ({notice.target_authority_name}).",
                request=request,
            )

            for chair in get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"مذكرة إخطار جاهزة لتوقيعكم: {notice.target_authority_name} ({notice.notice_number})",
                    message=(
                        f"رفع أمين عام المجلس مسودة مذكرة الإخطار الرسمية رقم ({notice.notice_number}) "
                        f"الموجهة إلى ({notice.target_authority_name}) مرفقة بصورة طبق الأصل من قرار الاعتماد ({notice.decision.decree_number})."
                    ),
                    url="/decisions/chairman-hub/?section=6",
                )

        messages.success(
            request,
            f"تم رفع مذكرة الإخطار ({notice.notice_number}) إلى رئيس مجلس الاعتماد للتوقيع والإرسال الرسمي."
        )

    return _safe_redirect(request, "/accreditation/secgen-hub/?section=4")


@login_required
def chairman_sign_dispatch_notice(request, notice_pk):
    """
    ONLY COUNCIL_CHAIRMAN signs & dispatches an External Notice memo.
    - Records a formal SovereignTransaction
    - Notifies Minister of Higher Education if target_authority_type == MINISTRY_HIGHER_ED
    - Notifies Media Director (unlocking press release once registry publication is also done)
    - Notifies Secretary General & Secretariat
    """
    if not _is_chairman_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: توقيع وإرسال مذكرات الإخطار الرسمية للوزارة والجهات السيادية مخصص حصراً لرئيس مجلس الاعتماد."
        )

    notice = get_object_or_404(
        AccreditationExternalNotice.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
            'certificate',
        ),
        pk=notice_pk,
    )

    if notice.status in [
        AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
        AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
    ]:
        return HttpResponseForbidden("تم توقيع وإرسال هذه المذكرة رسمياً مسبقاً ولا يمكن إعادة توقيعها.")

    if request.method == 'POST':
        now_ts = timezone.now()
        with transaction.atomic():
            notice.signed_by = request.user
            notice.signed_at = now_ts
            notice.dispatched_at = now_ts
            notice.status = AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED
            notice.save()

            # Record SovereignTransaction for sovereign traceability
            minister_user = User.objects.filter(
                role=User.Roles.MINISTER, is_active=True
            ).first() if notice.target_authority_type == AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED else None

            tx_ref = f"SOV-EXT-{notice.pk:04d}-{now_ts.strftime('%Y%m%d%H%M')}"
            SovereignTransaction.objects.get_or_create(
                reference_number=tx_ref,
                defaults={
                    'transaction_type': SovereignTransaction.TransactionType.ACCREDITATION_DECISION,
                    'sender': request.user,
                    'recipient': minister_user,
                    'sending_authority': 'رئيس مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
                    'receiving_authority': notice.target_authority_name,
                    'subject': notice.memo_subject[:255],
                    'description': notice.memo_body,
                    'status': SovereignTransaction.TransactionStatus.SUBMITTED,
                },
            )

            record_audit_log(
                user=request.user,
                action='EXTERNAL_NOTICE_SIGNED_AND_DISPATCHED',
                target_model='AccreditationExternalNotice',
                target_id=notice.pk,
                details=f"توقيع وإرسال مذكرة الإخطار ({notice.notice_number}) إلى ({notice.target_authority_name}).",
                request=request,
            )

            # 1) If addressed to Ministry of Higher Education -> Notify H.E. Minister
            if notice.target_authority_type == AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED:
                for m_user in _get_active_users_by_roles([User.Roles.MINISTER]):
                    send_notification(
                        user=m_user,
                        title=f"مذكرة إخطار رسمية بقرار اعتماد أكاديمي ({notice.notice_number})",
                        message=(
                            f"وجّه رئيس مجلس الاعتماد الأكاديمي مذكرة إخطار رسمية رقم ({notice.notice_number}) "
                            f"مرفقة بصورة طبق الأصل من قرار الاعتماد ({notice.decision.decree_number}) "
                            f"لـ ({notice.decision.application.institution.name}) للإدراج في قوائم التعليم المعتمد والتنسيق والقبول."
                        ),
                        url="/decisions/minister-hub/?section=4",
                    )

            # 2) Notify Secretary General
            for sg in get_secgen_users():
                send_notification(
                    user=sg,
                    title=f"تم توقيع وإرسال مذكرة الإخطار الخارجية ({notice.notice_number})",
                    message=(
                        f"وقّع رئيس المجلس وأرسل مذكرة الإخطار ({notice.notice_number}) إلى ({notice.target_authority_name}) "
                        f"بشأن ({notice.decision.application.institution.name})."
                    ),
                    url="/accreditation/secgen-hub/?section=4",
                )

            # 3) Notify Media Director (especially when Ministry notice is dispatched!)
            cert = notice.certificate
            ready_now = bool(cert and cert.is_ready_for_press_release)
            for media_user in _get_active_users_by_roles([User.Roles.MEDIA_DIRECTOR]):
                send_notification(
                    user=media_user,
                    title=(
                        f"جاهز للنشر الإعلامي: اكتمل النشر بالسجل وإخطار الوزارة ({notice.notice_number})"
                        if ready_now else
                        f"تحديث المسار الخارجي: تم إخطار ({notice.target_authority_name})"
                    ),
                    message=(
                        f"وقّع رئيس المجلس وأرسل مذكرة الإخطار ({notice.notice_number}) إلى ({notice.target_authority_name}). "
                        + (
                            "اكتمل الشرطان النظاميان (النشر بالسجل الوطني + إخطار الوزارة)؛ يمكنك الآن إصدار البيان الصحفي الرسمي للجمهور."
                            if ready_now else
                            "بانتظار تفعيل النشر في السجل الوطني لدى الأمانة العامة لفتح صلاحية إصدار البيان الصحفي."
                        )
                    ),
                    url="/decisions/media-hub/?section=1",
                )

        messages.success(
            request,
            f"تم توقيع وإرسال مذكرة الإخطار الرسمية ({notice.notice_number}) إلى ({notice.target_authority_name}) وتسجيل المعاملة السيادية بنجاح."
        )

    return _safe_redirect(request, "/decisions/chairman-hub/?section=6")


@login_required
def minister_acknowledge_notice(request, notice_pk):
    """
    H.E. Minister of Higher Education confirms receipt of the accreditation notice
    and inclusion of the university/program in official accredited & admission lists.
    """
    if not _is_minister_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تأكيد استلام مذكرات الاعتماد والإدراج في قوائم التنسيق والقبول مخصص لمعالي وزير التعليم العالي."
        )

    notice = get_object_or_404(
        AccreditationExternalNotice.objects.select_related(
            'decision__application__institution',
            'certificate',
        ),
        pk=notice_pk,
    )

    if notice.status not in [
        AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
        AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
    ]:
        messages.error(request, "لا يمكن تأكيد استلام مذكرة قبل توقيعها وإرسالها من رئيس المجلس.")
        return _safe_redirect(request, "/decisions/minister-hub/?section=4")

    if request.method == 'POST':
        notes = request.POST.get('ministry_acknowledgment_notes', '').strip()
        with transaction.atomic():
            notice.status = AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY
            notice.acknowledged_by = request.user
            notice.acknowledged_at = timezone.now()
            notice.ministry_acknowledgment_notes = (
                notes or "تم الاستلام والتوجيه بإدراج المؤسسة/البرنامج ضمن قوائم التعليم العالي المعتمد رسمياً وتحديث بوابة التنسيق والقبول."
            )
            notice.save()

            record_audit_log(
                user=request.user,
                action='MINISTRY_ACKNOWLEDGED_ACCREDITATION_NOTICE',
                target_model='AccreditationExternalNotice',
                target_id=notice.pk,
                details=f"تأكيد معالي الوزير استلام المذكرة ({notice.notice_number}) والإدراج في قوائم التعليم المعتمد والتنسيق.",
                request=request,
            )

            # Phase 2 Interoperability: Auto-refer execution order to MOHE_ADMISSIONS_DIRECTOR
            from apps.decisions.mohe_caqa_sync import create_admissions_sync_order_on_minister_ack
            create_admissions_sync_order_on_minister_ack(
                notice=notice,
                actor=request.user,
                notes=notice.ministry_acknowledgment_notes,
                request=request,
            )

            # Notify Chairman, SecGen, and University Trio
            recipients = _dedupe_users(
                get_chairman_users()
                + get_secgen_users()
                + get_university_decision_trio(notice.decision.application)
            )
            for u in recipients:
                send_notification(
                    user=u,
                    title=f"إفادة وزارة التعليم العالي: تم الإدراج في قوائم التعليم المعتمد والتنسيق ({notice.notice_number})",
                    message=(
                        f"أكدت وزارة التعليم العالي والبحث العلمي استلام مذكرة الإخطار ({notice.notice_number}) "
                        f"وإدراج ({notice.decision.application.institution.name}) ضمن قوائم التعليم العالي المعتمد وتحديث بيانات التنسيق والقبول."
                    ),
                    url=f"/decisions/notices/{notice.pk}/print/",
                )

        messages.success(
            request,
            f"تم تسجيل إفادة استلام المذكرة ({notice.notice_number}) وإدراج المؤسسة/البرنامج في قوائم التعليم المعتمد والتنسيق والقبول."
        )

    return _safe_redirect(request, "/decisions/minister-hub/?section=4")


@login_required
def notice_print_view(request, notice_pk):
    """
    Printable Official External Notification Memo (صورة طبق الأصل) for Ministry,
    Supreme Medical Council, Engineering Syndicate, and Sovereign Entities.
    """
    notice = get_object_or_404(
        AccreditationExternalNotice.objects.select_related(
            'decision__application__institution',
            'decision__application__program__college',
            'certificate',
            'prepared_by',
            'signed_by',
            'acknowledged_by',
        ),
        pk=notice_pk,
    )
    allowed_roles = (
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.DG_ACCREDITATION,
        User.Roles.MINISTER,
        User.Roles.PRIME_MINISTER,
        User.Roles.MEDIA_DIRECTOR,
        User.Roles.ADMIN,
    )
    is_uni_owner = (
        request.user.is_institution_rep
        and request.user.institution_id == notice.decision.application.institution_id
    )
    if not (request.user.is_superuser or request.user.role in allowed_roles or is_uni_owner):
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على مذكرة الإخطار الرسمية هذه.")

    return render(request, 'decisions/notice_print.html', {
        'notice': notice,
        'decision': notice.decision,
        'cert': notice.certificate,
        'app': notice.decision.application,
    })


# ==============================================================================
# 3. MEDIA & PUBLIC RELATIONS HUB (MEDIA_DIRECTOR) + PUBLIC PRESS RELEASES
# ==============================================================================

@login_required
def media_hub_dashboard(request):
    """
    Dedicated 3-Section Executive Hub for MEDIA_DIRECTOR (مدير الإعلام والعلاقات العامة بالأمانة العامة):
      Section 1: الشهادات والقرارات الجاهزة وقيد استكمال شروط الإعلان العام (Strict 2-Prerequisite Checklist)
      Section 2: إصدار وتحرير البيانات الصحفية والأخبار الرسمية
      Section 3: أرشيف البيانات الصحفية المنشورة وقنوات النشر الرسمية
    """
    if not _is_media_director_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة الإعلام والعلاقات العامة مخصصة حصراً لمدير الإعلام والعلاقات العامة بالأمانة العامة."
        )

    active_section = request.GET.get('section', '1').strip()
    if active_section not in ['1', '2', '3', '4', '5', '6']:
        active_section = '1'

    all_certs = list(
        AccreditationCertificate.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
            'chairman_signed_by',
            'published_in_registry_by',
        ).prefetch_related('external_notices').order_by('-issue_date', '-pk')
    )

    cert_cards = []
    ready_to_announce = []
    pending_prerequisites = []
    published_releases = list(
        AccreditationPressRelease.objects.select_related(
            'certificate',
            'decision__application__institution',
            'decision__application__program',
            'published_by',
        ).filter(status=AccreditationPressRelease.ReleaseStatus.PUBLISHED).order_by('-published_at')
    )
    draft_releases = list(
        AccreditationPressRelease.objects.select_related(
            'certificate',
            'decision__application__institution',
            'decision__application__program',
        ).filter(status=AccreditationPressRelease.ReleaseStatus.DRAFT).order_by('-updated_at')
    )

    for cert in all_certs:
        ministry_notified = cert.is_ministry_notified
        registry_published = cert.is_published_in_registry
        ready = bool(registry_published and ministry_notified)
        pr = getattr(cert, 'press_release', None)
        is_published_pr = bool(pr and pr.status == AccreditationPressRelease.ReleaseStatus.PUBLISHED)
        card = {
            'cert': cert,
            'decision': cert.decision,
            'app': cert.decision.application,
            'registry_published': registry_published,
            'ministry_notified': ministry_notified,
            'is_ready': ready,
            'press_release': pr,
            'is_announced': is_published_pr,
        }
        cert_cards.append(card)
        if not is_published_pr:
            if ready:
                ready_to_announce.append(card)
            else:
                pending_prerequisites.append(card)

    selected_cert_pk = request.GET.get('cert')
    selected_card = None
    if selected_cert_pk:
        for c in cert_cards:
            if str(c['cert'].pk) == str(selected_cert_pk):
                selected_card = c
                break
    if not selected_card and ready_to_announce:
        selected_card = ready_to_announce[0]

    # Section 4: Final Ministerial Licenses, Official Public Warning Alerts, and Council Branding
    from apps.institutions.models import HigherEducationLicense
    from apps.accounts.models import SystemConfiguration

    final_active_licenses = list(
        HigherEducationLicense.objects.filter(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).select_related('institution', 'college', 'program').order_by('-issue_date', '-pk')[:30]
    )
    warning_certs = list(
        AccreditationCertificate.objects.filter(
            status__in=[
                AccreditationCertificate.CertificateStatus.SUSPENDED,
                AccreditationCertificate.CertificateStatus.REVOKED,
            ]
        ).select_related('decision__application__institution', 'decision__application__program').order_by('-revocation_date', '-issue_date', '-pk')[:25]
    )
    warning_licenses = list(
        HigherEducationLicense.objects.filter(
            status__in=[
                HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
                HigherEducationLicense.LicenseStatus.REVOKED,
            ]
        ).select_related('institution', 'college', 'program').order_by('-issue_date', '-pk')[:25]
    )
    sys_config = SystemConfiguration.get_solo()

    # Section 5 & 6: Interactive News Posts, Comments Moderation & Bottom News Ticker
    from django.db.models import Count, Q as DjQ
    from .models import MediaNewsPost, MediaPostComment, MediaPostReaction, NewsTickerItem, NewsTickerSettings

    news_posts = list(
        MediaNewsPost.objects.select_related('author')
        .annotate(
            likes_cnt=Count('reactions', filter=DjQ(reactions__reaction_type=MediaPostReaction.ReactionType.LIKE), distinct=True),
            dislikes_cnt=Count('reactions', filter=DjQ(reactions__reaction_type=MediaPostReaction.ReactionType.DISLIKE), distinct=True),
            comments_cnt=Count('comments', filter=DjQ(comments__is_hidden=False), distinct=True),
        )
        .order_by('-is_pinned', '-published_at', '-pk')[:50]
    )
    recent_comments = list(
        MediaPostComment.objects.select_related('post', 'user', 'moderated_by')
        .order_by('-created_at', '-pk')[:30]
    )
    ticker_items = list(
        NewsTickerItem.objects.select_related('created_by').order_by('display_order', '-updated_at', '-pk')
    )
    ticker_settings = NewsTickerSettings.get_solo()
    active_ticker_items = [ti for ti in ticker_items if ti.is_active]

    return render(request, 'dashboard/roles/media_hub.html', {
        'active_section': active_section,
        'cert_cards': cert_cards,
        'ready_to_announce': ready_to_announce,
        'pending_prerequisites': pending_prerequisites,
        'published_releases': published_releases,
        'draft_releases': draft_releases,
        'selected_card': selected_card,
        'final_active_licenses': final_active_licenses,
        'warning_certs': warning_certs,
        'warning_licenses': warning_licenses,
        'sys_config': sys_config,
        'news_posts': news_posts,
        'recent_comments': recent_comments,
        'post_categories': MediaNewsPost.PostCategory.choices,
        'ticker_items': ticker_items,
        'active_ticker_items': active_ticker_items,
        'ticker_settings': ticker_settings,
        'ticker_preset_colors': NewsTickerItem.PRESET_COLORS,
        'ticker_speeds': NewsTickerSettings.TickerSpeed.choices,
        'stats': {
            'ready_count': len(ready_to_announce),
            'pending_count': len(pending_prerequisites),
            'published_count': len(published_releases),
            'total_certs': len(all_certs),
            'final_licenses_count': len(final_active_licenses),
            'warnings_count': len(warning_certs) + len(warning_licenses),
            'news_posts_count': len(news_posts),
            'active_ticker_count': len(active_ticker_items),
        },
    })


@login_required
def media_publish_press_release(request, cert_pk):
    """
    MEDIA_DIRECTOR creates/saves a draft or PUBLISHES an official press release.
    STRICT STATUTORY GATE (A3):
      Publishing (`action == 'publish'`) is STRICTLY BLOCKED (HTTP 403 Forbidden)
      unless BOTH prerequisites are satisfied:
        1. cert.is_published_in_registry == True
        2. Ministry of Higher Education notice is SIGNED_AND_DISPATCHED or ACKNOWLEDGED_BY_MINISTRY
    """
    if not _is_media_director_actor(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إصدار ونشر البيانات الصحفية مخصص حصراً لمدير الإعلام والعلاقات العامة بالأمانة العامة."
        )

    cert = get_object_or_404(
        AccreditationCertificate.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
        ),
        pk=cert_pk,
    )
    decision = cert.decision
    application = decision.application

    if request.method == 'POST':
        action = request.POST.get('action', 'publish').strip()
        headline = request.POST.get('headline', '').strip()
        summary = request.POST.get('summary', '').strip()
        full_body = request.POST.get('full_body', '').strip()
        channels = request.POST.get(
            'channels_published',
            'الموقع الإلكتروني الرسمي للمجلس، الصفحات الرسمية الموثقة، وكالة الأنباء الرسمية'
        ).strip()

        # STRICT 2-PREREQUISITE ENFORCEMENT GATE BEFORE PUBLIC PUBLICATION
        if action == 'publish':
            missing_reasons = []
            if not cert.is_published_in_registry:
                missing_reasons.append("لم يتم تفعيل النشر في السجل الوطني العام ورمز QR بعد من قِبل الأمانة العامة")
            if not cert.is_ministry_notified:
                missing_reasons.append("لم يتم توقيع وإرسال مذكرة إخطار وزارة التعليم العالي والبحث العلمي بعد")
            if missing_reasons:
                return HttpResponseForbidden(
                    "حظر نظامي — لا يجوز نشر البيان الصحفي للجمهور قبل استكمال الشرطين الإلزاميين: "
                    + " | ".join(missing_reasons)
                )

        target_label = (
            f"برنامج ({application.program.name}) بجامعة ({application.institution.name})"
            if application.program else f"جامعة / مؤسسة ({application.institution.name})"
        )
        if not headline:
            headline = f"مجلس الاعتماد الأكاديمي يمنح {decision.get_decision_type_display()} لـ {target_label}"
        if not summary:
            summary = (
                f"أعلن مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي حصول {target_label} على "
                f"{decision.get_decision_type_display()} بموجب القرار رقم ({decision.decree_number}) والشهادة رقم "
                f"({cert.national_registry_code}) السارية حتى ({decision.expiry_date})."
            )
        if not full_body:
            full_body = (
                f"{summary}\n\n"
                f"وقد تم إدراج المؤسسة/البرنامج رسمياً في السجل الوطني العام للاعتماد الأكاديمي وتفعيل رمز التحقق الرقمي (QR)، "
                f"كما جرى إخطار وزارة التعليم العالي والبحث العلمي رسمياً لإدراجه ضمن قوائم التعليم العالي المعتمد وتحديث بيانات التنسيق والقبول. "
                f"ويمكن للطلبة وأولياء الأمور وسوق العمل التحقق المباشر من سريان الاعتماد عبر السجل الوطني الإلكتروني."
            )

        with transaction.atomic():
            release_num = f"PR-CAQA-{timezone.now().year}-{cert.pk:04d}"
            pr, created = AccreditationPressRelease.objects.get_or_create(
                certificate=cert,
                defaults={
                    'decision': decision,
                    'release_number': release_num,
                    'headline': headline,
                    'summary': summary,
                    'full_body': full_body,
                    'channels_published': channels,
                    'authored_by': request.user,
                    'status': AccreditationPressRelease.ReleaseStatus.DRAFT,
                }
            )
            if not created:
                pr.headline = headline
                pr.summary = summary
                pr.full_body = full_body
                pr.channels_published = channels

            if action == 'publish':
                pr.status = AccreditationPressRelease.ReleaseStatus.PUBLISHED
                pr.published_by = request.user
                pr.published_at = timezone.now()
            else:
                pr.status = AccreditationPressRelease.ReleaseStatus.DRAFT
            pr.save()

            record_audit_log(
                user=request.user,
                action='PRESS_RELEASE_PUBLISHED' if action == 'publish' else 'PRESS_RELEASE_DRAFT_SAVED',
                target_model='AccreditationPressRelease',
                target_id=pr.pk,
                details=f"{'نشر رسمي' if action == 'publish' else 'حفظ مسودة'} للبيان الصحفي ({pr.release_number}): {pr.headline}",
                request=request,
            )

            if action == 'publish':
                # Notify University Trio, Chairman, Secretary General, and Minister
                recipients = _dedupe_users(
                    get_university_decision_trio(application)
                    + get_chairman_users()
                    + get_secgen_users()
                    + _get_active_users_by_roles([User.Roles.MINISTER])
                )
                for u in recipients:
                    send_notification(
                        user=u,
                        title=f"إعلان عام وبيان صحفي رسمي: {pr.headline[:120]}",
                        message=(
                            f"أصدرت إدارة الإعلام والعلاقات العامة بالأمانة العامة البيان الصحفي رقم ({pr.release_number}) "
                            f"للإعلان العام عن اعتماد ({application.institution.name}) عبر ({pr.channels_published})."
                        ),
                        url="/decisions/news/",
                    )

        if action == 'publish':
            messages.success(
                request,
                f"تم نشر البيان الصحفي الرسمي ({pr.release_number}) للجمهور ووسائل الإعلام وإدراجه في البوابة العامة والسجل الوطني بنجاح."
            )
            return redirect('/decisions/media-hub/?section=3')
        else:
            messages.info(request, f"تم حفظ مسودة البيان الصحفي ({pr.release_number}) بنجاح.")
            return redirect(f'/decisions/media-hub/?section=2&cert={cert.pk}')

    return redirect('/decisions/media-hub/?section=1')


def public_news_posts_feed_view(request):
    """Shortcut route opening the Media Center directly on the Interactive News Posts feed."""
    return public_press_releases_view(request, default_tab='posts')


def public_press_releases_view(request, default_tab='accreditation'):
    """
    Public unauthenticated Official Press Releases, Interactive Media News Posts,
    Ministerial Final Licenses Announcements, and Student/Parent Warning Alerts Center (/decisions/news/).
    Strictly enforces public visibility:
      - NEVER leaks DRAFT press releases, unpublished MediaNewsPosts, hidden comments, or unpublished certificates.
    """
    from django.db.models import Q
    from apps.institutions.models import HigherEducationLicense, Institution
    from apps.decisions.models import MediaNewsPost, MediaPostComment, MediaPostReaction
    from apps.decisions.public_transparency_helpers import (
        compute_certificate_validity,
        compute_license_validity,
        resolve_application_college,
    )

    today = timezone.localdate()
    active_tab = request.GET.get('tab', default_tab).strip()
    if active_tab not in ('posts', 'accreditation', 'licenses', 'alerts'):
        active_tab = default_tab

    q = request.GET.get('q', '').strip()
    post_category = request.GET.get('post_category', '').strip()
    institution_id = request.GET.get('institution_id', '').strip()
    governorate = request.GET.get('governorate', '').strip()
    track = request.GET.get('track', '').strip()
    validity_filter = request.GET.get('validity', '').strip()
    year_filter = request.GET.get('year', '').strip()

    # 0. INTERACTIVE MEDIA NEWS POSTS (strictly is_published=True)
    base_posts_qs = MediaNewsPost.objects.select_related('author').filter(
        is_published=True
    ).order_by('-is_pinned', '-published_at', '-pk')
    posts_qs = base_posts_qs
    if q:
        posts_qs = posts_qs.filter(
            Q(title__icontains=q) | Q(summary__icontains=q) | Q(body__icontains=q)
        )
    if post_category and post_category in dict(MediaNewsPost.PostCategory.choices):
        posts_qs = posts_qs.filter(category=post_category)

    posts_list = list(posts_qs[:60])
    post_ids = [p.pk for p in posts_list]
    user_reactions_map = {}
    if request.user.is_authenticated and post_ids:
        user_reactions_map = dict(
            MediaPostReaction.objects.filter(user=request.user, post_id__in=post_ids)
            .values_list('post_id', 'reaction_type')
        )

    likes_map = {}
    dislikes_map = {}
    if post_ids:
        from django.db.models import Count
        for row in (
            MediaPostReaction.objects.filter(post_id__in=post_ids)
            .values('post_id', 'reaction_type')
            .annotate(total=Count('id'))
        ):
            if row['reaction_type'] == MediaPostReaction.ReactionType.LIKE:
                likes_map[row['post_id']] = row['total']
            elif row['reaction_type'] == MediaPostReaction.ReactionType.DISLIKE:
                dislikes_map[row['post_id']] = row['total']

    comments_by_post = {pid: [] for pid in post_ids}
    is_media_mod = bool(
        request.user.is_authenticated
        and (request.user.is_superuser or request.user.role in (User.Roles.MEDIA_DIRECTOR, User.Roles.ADMIN))
    )
    if post_ids:
        for cm in (
            MediaPostComment.objects.filter(post_id__in=post_ids, is_hidden=False)
            .select_related('user')
            .order_by('-created_at', '-pk')
        ):
            comments_by_post[cm.post_id].append({
                'obj': cm,
                'can_delete': bool(
                    request.user.is_authenticated
                    and (is_media_mod or cm.user_id == request.user.pk)
                ),
            })

    news_post_items = []
    for p in posts_list:
        p_comments = comments_by_post.get(p.pk, [])
        news_post_items.append({
            'post': p,
            'likes_count': likes_map.get(p.pk, 0),
            'dislikes_count': dislikes_map.get(p.pk, 0),
            'user_reaction': user_reactions_map.get(p.pk),
            'comments': p_comments,
            'comments_count': len(p_comments),
        })

    # 1. TAB 1: Published Accreditation Press Releases (strictly PUBLISHED + published in registry)
    base_releases_qs = AccreditationPressRelease.objects.select_related(
        'certificate',
        'decision',
        'decision__application',
        'decision__application__institution',
        'decision__application__college',
        'decision__application__program',
        'decision__application__program__college',
        'published_by',
    ).filter(
        status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
        certificate__is_published_in_registry=True,
    ).order_by('-published_at', '-created_at')

    releases_qs = base_releases_qs
    if q:
        releases_qs = releases_qs.filter(
            Q(headline__icontains=q)
            | Q(summary__icontains=q)
            | Q(full_body__icontains=q)
            | Q(release_number__icontains=q)
            | Q(certificate__national_registry_code__icontains=q)
            | Q(decision__decree_number__icontains=q)
            | Q(decision__application__institution__name__icontains=q)
            | Q(decision__application__program__name__icontains=q)
        )
    if institution_id.isdigit():
        releases_qs = releases_qs.filter(decision__application__institution_id=int(institution_id))
    if governorate:
        releases_qs = releases_qs.filter(decision__application__institution__governorate=governorate)
    if track:
        releases_qs = releases_qs.filter(decision__application__track=track)
    if year_filter.isdigit():
        releases_qs = releases_qs.filter(published_at__year=int(year_filter))

    release_items = []
    for pr in releases_qs:
        val = compute_certificate_validity(pr.certificate, today=today)
        if validity_filter == 'active' and val['effective_status'] != 'FULL_ACTIVE':
            continue
        elif validity_filter == 'conditional' and val['effective_status'] != 'CONDITIONAL_ACTIVE':
            continue
        elif validity_filter == 'warning' and not val['is_warning']:
            continue

        app = pr.decision.application
        college = resolve_application_college(app)
        release_items.append({
            'pr': pr,
            'cert': pr.certificate,
            'decision': pr.decision,
            'application': app,
            'institution': app.institution,
            'college': college,
            'program': app.program,
            'validity': val,
        })

    # 2. TAB 2: Official Active Final Higher Education Licenses (opening new colleges/programs)
    base_licenses_qs = HigherEducationLicense.objects.select_related(
        'institution',
        'college',
        'department',
        'program',
    ).filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).order_by('-issue_date', '-created_at')

    licenses_qs = base_licenses_qs
    if q:
        licenses_qs = licenses_qs.filter(
            Q(license_number__icontains=q)
            | Q(entity_name__icontains=q)
            | Q(institution__name__icontains=q)
            | Q(admissions_portal_code__icontains=q)
        )
    if institution_id.isdigit():
        licenses_qs = licenses_qs.filter(institution_id=int(institution_id))
    if governorate:
        licenses_qs = licenses_qs.filter(institution__governorate=governorate)
    if year_filter.isdigit():
        licenses_qs = licenses_qs.filter(issue_date__year=int(year_filter))

    final_license_items = []
    for lic in licenses_qs:
        final_license_items.append({
            'license': lic,
            'validity': compute_license_validity(lic, today=today),
        })

    # 3. TAB 3: Student & Parent Warning Alerts (Suspended / Revoked / Expired published certs + suspended/revoked licenses)
    alert_certs_qs = AccreditationCertificate.objects.select_related(
        'decision',
        'decision__application',
        'decision__application__institution',
        'decision__application__college',
        'decision__application__program',
        'decision__application__program__college',
    ).filter(
        is_published_in_registry=True,
    ).filter(
        Q(status__in=[
            AccreditationCertificate.CertificateStatus.SUSPENDED,
            AccreditationCertificate.CertificateStatus.REVOKED,
            AccreditationCertificate.CertificateStatus.EXPIRED,
        ])
        | Q(is_revoked=True)
        | Q(decision__expiry_date__lt=today)
    ).order_by('-issue_date')

    if q:
        alert_certs_qs = alert_certs_qs.filter(
            Q(national_registry_code__icontains=q)
            | Q(decision__application__institution__name__icontains=q)
            | Q(decision__application__program__name__icontains=q)
            | Q(revocation_reason__icontains=q)
        )
    if institution_id.isdigit():
        alert_certs_qs = alert_certs_qs.filter(decision__application__institution_id=int(institution_id))
    if governorate:
        alert_certs_qs = alert_certs_qs.filter(decision__application__institution__governorate=governorate)

    alert_cert_items = []
    for cert in alert_certs_qs:
        val = compute_certificate_validity(cert, today=today)
        if not val['is_warning']:
            continue
        app = cert.decision.application
        alert_cert_items.append({
            'cert': cert,
            'decision': cert.decision,
            'institution': app.institution,
            'college': resolve_application_college(app),
            'program': app.program,
            'validity': val,
        })

    alert_licenses_qs = HigherEducationLicense.objects.select_related(
        'institution', 'college', 'program'
    ).filter(
        status__in=[
            HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
            HigherEducationLicense.LicenseStatus.REVOKED,
            HigherEducationLicense.LicenseStatus.EXPIRED,
        ]
    ).order_by('-updated_at')
    if q:
        alert_licenses_qs = alert_licenses_qs.filter(
            Q(license_number__icontains=q)
            | Q(entity_name__icontains=q)
            | Q(institution__name__icontains=q)
        )
    if institution_id.isdigit():
        alert_licenses_qs = alert_licenses_qs.filter(institution_id=int(institution_id))
    if governorate:
        alert_licenses_qs = alert_licenses_qs.filter(institution__governorate=governorate)

    alert_license_items = [
        {'license': lic, 'validity': compute_license_validity(lic, today=today)}
        for lic in alert_licenses_qs
    ]

    active_initial_licenses_count = HigherEducationLicense.objects.filter(
        license_type=HigherEducationLicense.LicenseType.INITIAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()

    # Filter dropdown data
    institutions_list = Institution.objects.order_by('name').only('id', 'name', 'governorate')
    governorates_list = sorted(
        {g for g in Institution.objects.values_list('governorate', flat=True).distinct() if g}
    )
    release_years = sorted(
        {
            dt.year
            for dt in base_releases_qs.values_list('published_at', flat=True)
            if dt is not None
        }
        | {
            dt.year
            for dt in base_licenses_qs.values_list('issue_date', flat=True)
            if dt is not None
        },
        reverse=True,
    )

    total_alerts_count = len(alert_cert_items) + len(alert_license_items)

    return render(request, 'decisions/public_news.html', {
        'active_tab': active_tab,
        'news_post_items': news_post_items,
        'post_categories': MediaNewsPost.PostCategory.choices,
        'releases': [item['pr'] for item in release_items],  # backward compat
        'release_items': release_items,
        'final_license_items': final_license_items,
        'alert_cert_items': alert_cert_items,
        'alert_license_items': alert_license_items,
        'active_initial_licenses_count': active_initial_licenses_count,
        'counts': {
            'posts': len(news_post_items),
            'total_posts_all': base_posts_qs.count(),
            'releases': len(release_items),
            'total_releases_all': base_releases_qs.count(),
            'licenses': len(final_license_items),
            'alerts': total_alerts_count,
        },
        'filters': {
            'q': q,
            'post_category': post_category,
            'institution_id': institution_id,
            'governorate': governorate,
            'track': track,
            'validity': validity_filter,
            'year': year_filter,
        },
        'institutions_list': institutions_list,
        'governorates_list': governorates_list,
        'release_years': release_years,
    })


def public_press_release_print_view(request, pk):
    """
    Printable Official Press Release & Accreditation Announcement View (/decisions/news/<pk>/print/).
    Strictly restricted to PUBLISHED releases whose certificate is published in the National Registry.
    Uses official Council/University/College letterhead logos, QR verification, and live validity check.
    """
    from django.urls import reverse
    from apps.decisions.public_transparency_helpers import (
        compute_certificate_validity,
        resolve_application_college,
    )

    pr = get_object_or_404(
        AccreditationPressRelease.objects.select_related(
            'certificate',
            'decision',
            'decision__application',
            'decision__application__institution',
            'decision__application__college',
            'decision__application__program',
            'decision__application__program__college',
            'published_by',
            'authored_by',
        ),
        pk=pk,
        status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
        certificate__is_published_in_registry=True,
    )
    cert = pr.certificate
    decision = pr.decision
    app = decision.application
    institution = app.institution
    college = resolve_application_college(app)
    validity = compute_certificate_validity(cert)
    verify_url = request.build_absolute_uri(
        reverse('decisions:verify_certificate_public', args=[cert.certificate_uuid])
    )

    return render(request, 'decisions/public_press_release_print.html', {
        'pr': pr,
        'cert': cert,
        'decision': decision,
        'application': app,
        'institution': institution,
        'college': college,
        'program': app.program,
        'validity': validity,
        'verify_url': verify_url,
    })
