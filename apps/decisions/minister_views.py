from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.http import HttpResponseForbidden, JsonResponse
from django.db import transaction
from django.db.models import Count, Q

from apps.accounts.models import User, record_audit_log, send_notification, notify_role
from apps.institutions.models import Institution, AcademicProgram
from apps.decisions.models import (
    CouncilMeeting,
    AccreditationDecision,
    AccreditationCertificate,
    BoardNomination,
    CouncilPolicy,
    SovereignTransaction,
)


def _check_ministerial_access(user):
    """
    Ensures user is the Prime Minister, Minister of Higher Education, System Administrator, or Superuser.
    """
    return (
        user.is_authenticated and (
            user.is_superuser or
            user.role in [User.Roles.MINISTER, User.Roles.PRIME_MINISTER, User.Roles.ADMIN]
        )
    )


def _check_policy_and_council_access(user):
    """
    Allows Prime Minister, Minister, Council Leadership (Chairman, Vice Chairman, Secretary General), Board Members, and Admin
    to review and submit policies and regulations for Ministerial Ratification and track board nominations.
    """
    return (
        user.is_authenticated and (
            user.is_superuser or
            user.role in [
                User.Roles.PRIME_MINISTER,
                User.Roles.MINISTER,
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.BOARD_MEMBER,
                User.Roles.ADMIN
            ]
        )
    )


@login_required
def minister_dashboard(request):
    """
    Automatic Sovereign Portal Router:
    - PRIME_MINISTER -> Dedicated 4-Section Prime Minister Hub (pm_hub_dashboard)
    - MINISTER / ADMIN / Superuser -> Dedicated 5-Section Minister Hub (minister_hub_dashboard)
    """
    if not _check_ministerial_access(request.user):
        messages.error(request, "غير مصرح لك: هذه الواجهة مخصصة حصراً لمعالي وزير التعليم العالي والبحث العلمي وديوان رئاسة الوزراء.")
        return HttpResponseForbidden("غير مصرح لك: هذه الواجهة مخصصة حصراً لمعالي وزير التعليم العالي والبحث العلمي وديوان رئاسة الوزراء.")

    from .sovereign_hubs_views import minister_hub_dashboard, pm_hub_dashboard
    if request.user.role == User.Roles.PRIME_MINISTER:
        return pm_hub_dashboard(request)
    return minister_hub_dashboard(request)


@login_required
def minister_nominations_list(request):
    """
    Lists all board nominations for Council Leadership and Board of Directors,
    tracked from nomination to Prime Minister to issuance of Republican Decree.
    Accessible to Minister and Council Leadership/Board for governance visibility.
    """
    if not _check_policy_and_council_access(request.user):
        messages.error(request, "غير مصرح لك باستعراض سجل ترشيحات مجلس الإدارة.")
        return redirect('core_dashboard')

    status_filter = request.GET.get('status', '')
    nominations = BoardNomination.objects.all().order_by('-nomination_date', '-created_at')
    if status_filter:
        nominations = nominations.filter(status=status_filter)

    return render(request, 'decisions/minister_nominations.html', {
        'nominations': nominations,
        'status_filter': status_filter,
        'status_choices': BoardNomination.NominationStatus.choices,
        'position_choices': BoardNomination.ProposedPosition.choices,
    })


@login_required
def minister_nomination_create(request):
    """
    Form allowing the Minister to register and submit a new nomination for CAQA Board of Directors
    to be forwarded to the Prime Minister.
    """
    if not _check_ministerial_access(request.user):
        messages.error(request, "غير مصرح لك بإنشاء ترشيحات مجلس الإدارة.")
        return redirect('core_dashboard')

    if request.method == 'POST':
        name = request.POST.get('nominee_name', '').strip()
        academic_rank = request.POST.get('academic_rank', '').strip() or 'أستاذ دكتور (بروفيسور)'
        position = request.POST.get('proposed_position', BoardNomination.ProposedPosition.BOARD_MEMBER_EXPERT)
        spec = request.POST.get('specialization', '').strip()
        current_inst = request.POST.get('current_institution', '').strip()
        cv = request.POST.get('cv_summary', '').strip()
        letter_ref = request.POST.get('nomination_letter_ref', '').strip()
        date_str = request.POST.get('nomination_date', '').strip()
        status = request.POST.get('status', BoardNomination.NominationStatus.SUBMITTED_TO_PM)
        decree_num = request.POST.get('republican_decree_number', '').strip()
        decree_date_str = request.POST.get('decree_date', '').strip()
        notes = request.POST.get('minister_notes', '').strip()
        doc_file = request.FILES.get('nomination_document')

        if not name or not spec or not current_inst:
            messages.error(request, "يرجى تعبئة كافة الحقول الأساسية لملف المرشح (الاسم، التخصص، جهة العمل).")
            return redirect('decisions:minister_nominations_list')

        # Auto-generate statutory reference number if empty
        if not letter_ref:
            count = BoardNomination.objects.count() + 1
            letter_ref = f"NOM-2026-{count:03d}"

        with transaction.atomic():
            nomination = BoardNomination.objects.create(
                nominee_name=name,
                academic_rank=academic_rank,
                proposed_position=position,
                specialization=spec,
                current_institution=current_inst,
                cv_summary=cv,
                nomination_document=doc_file,
                nomination_letter_ref=letter_ref,
                nomination_date=date_str if date_str else timezone.now().date(),
                status=status,
                republican_decree_number=decree_num,
                decree_date=decree_date_str if decree_date_str else None,
                minister_notes=notes,
                created_by=request.user,
            )

            # Centralized Sovereign Transaction Record
            pm_user = User.objects.filter(role=User.Roles.PRIME_MINISTER, is_active=True).first()
            SovereignTransaction.objects.create(
                reference_number=nomination.nomination_letter_ref,
                transaction_type=SovereignTransaction.TransactionType.NOMINATION_MEMO,
                sender=request.user,
                recipient=pm_user,
                sending_authority="وزارة التعليم العالي والبحث العلمي - ديوان معالي الوزير",
                receiving_authority="رئاسة مجلس الوزراء - ديوان دولة رئيس الوزراء",
                subject=f"ترشيح ({nomination.nominee_name}) لمنصب ({nomination.get_proposed_position_display()})",
                description=nomination.cv_summary,
                official_document=doc_file,
                status=SovereignTransaction.TransactionStatus.SUBMITTED
            )

            record_audit_log(
                user=request.user,
                action='BOARD_NOMINATION_CREATED',
                target_model='BoardNomination',
                target_id=nomination.pk,
                details=f"رفع مذكرة ترشيح رسمية برقم ({nomination.nomination_letter_ref}) للمرشح ({nomination.nominee_name}) لمنصب ({nomination.get_proposed_position_display()}) لدولة رئيس الوزراء",
                request=request
            )

            # Statutory Notification to Prime Minister (Direct to PM Hub Section 1)
            pm_users = User.objects.filter(role=User.Roles.PRIME_MINISTER, is_active=True)
            for pm in pm_users:
                send_notification(
                    user=pm,
                    title=f"مذكرة ترشيح لعضوية مجلس إدارة الاعتماد: {nomination.nomination_letter_ref}",
                    message=f"رفع معالي وزير التعليم العالي والبحث العلمي مذكرة ترشيح رسمية برقم ({nomination.nomination_letter_ref}) لعضوية مجلس إدارة مجلس الاعتماد الأكاديمي (المرشح: {nomination.nominee_name} - {nomination.get_proposed_position_display()}).",
                    url="/decisions/pm-hub/?section=1"
                )

            # Automatic Mirror Documentation to Secretariat Section 7, SecGen Section 2 & Chairman Section 4
            try:
                from apps.accreditation.secretariat_hub_views import _log_sec_action
                _log_sec_action(
                    section_number=7,
                    action_code='MINISTER_NOMINATION_REFERRED_TO_PM',
                    title=f"رفع مذكرة ترشيح ({nomination.nominee_name} — {nomination.get_proposed_position_display()}) من معالي الوزير لرئاسة الوزراء",
                    actor=request.user,
                    target_role=User.Roles.PRIME_MINISTER,
                    notes=f"مرجع المذكرة: {nomination.nomination_letter_ref}",
                )
            except Exception:
                pass
            for sec in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
                send_notification(
                    user=sec,
                    title=f"نسخة إشعار سيادي — مذكرة ترشيح مرفوعة لرئاسة الوزراء ({nomination.nomination_letter_ref})",
                    message=f"رفع معالي الوزير ترشيح ({nomination.nominee_name}) لمنصب ({nomination.get_proposed_position_display()}) لدولة رئيس الوزراء (للقيد والمتابعة بالقسم 7).",
                    url="/accreditation/secretariat-hub/?section=7"
                )
            for sg in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY_GENERAL, is_active=True):
                send_notification(
                    user=sg,
                    title=f"نسخة إحاطة — مذكرة ترشيح لمجلس الإدارة ({nomination.nomination_letter_ref})",
                    message=f"رفع معالي الوزير ترشيح ({nomination.nominee_name}) لمنصب ({nomination.get_proposed_position_display()}) لدولة رئيس الوزراء.",
                    url="/accreditation/secgen-hub/?section=2"
                )

        messages.success(request, f"تم بنجاح رفع مذكرة ترشيح ({nomination.nominee_name}) برقم قيد ({nomination.nomination_letter_ref}) لدولة رئيس الوزراء وتوثيقها سيادياً.")
        if request.POST.get('from_hub'):
            return redirect('/decisions/minister-hub/?section=2')
        return redirect('decisions:minister_nominations_list')

    return redirect('decisions:minister_nominations_list')


@login_required
def minister_nomination_update(request, pk):
    """
    Updates the nomination status (e.g. recording the Republican Decree upon appointment).
    """
    if not _check_ministerial_access(request.user):
        messages.error(request, "غير مصرح لك بتحديث ترشيحات مجلس الإدارة.")
        return redirect('core_dashboard')

    nomination = get_object_or_404(BoardNomination, pk=pk)

    if request.method == 'POST':
        nomination.status = request.POST.get('status', nomination.status)
        nomination.nomination_letter_ref = request.POST.get('nomination_letter_ref', nomination.nomination_letter_ref).strip()
        nomination.republican_decree_number = request.POST.get('republican_decree_number', nomination.republican_decree_number).strip()
        decree_date_str = request.POST.get('decree_date', '').strip()
        if decree_date_str:
            nomination.decree_date = decree_date_str
        nomination.minister_notes = request.POST.get('minister_notes', nomination.minister_notes).strip()
        if request.FILES.get('nomination_document'):
            nomination.nomination_document = request.FILES.get('nomination_document')
        nomination.save()

        record_audit_log(
            user=request.user,
            action='BOARD_NOMINATION_UPDATED',
            target_model='BoardNomination',
            target_id=nomination.pk,
            details=f"تحديث موقف ترشيح ({nomination.nominee_name}) إلى ({nomination.get_status_display()}) - القرار الجمهوري: {nomination.republican_decree_number}",
            request=request
        )

        messages.success(request, f"تم تحديث بيانات وموقف ترشيح ({nomination.nominee_name}) بنجاح.")
        if request.POST.get('from_hub'):
            return redirect('/decisions/minister-hub/?section=2')
        return redirect('decisions:minister_nominations_list')

    return redirect('decisions:minister_nominations_list')


@login_required
def pm_nomination_decree(request, pk):
    """
    Empowers H.E. the Prime Minister (دولة رئيس مجلس الوزراء) to review nominations
    referred by the Minister of Higher Education, endorse them, issue Republican Decrees,
    or return them for completion.
    """
    can_pm_decree = (
        request.user.is_superuser or
        request.user.role in [User.Roles.PRIME_MINISTER, User.Roles.MINISTER, User.Roles.ADMIN]
    )
    if not can_pm_decree:
        messages.error(request, "غير مصرح لك: اعتماد الترشيحات وإصدار القرارات الجمهورية مخصص لدولة رئيس مجلس الوزراء أو معالي الوزير.")
        return redirect('decisions:minister_nominations_list')

    nomination = get_object_or_404(BoardNomination, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action', 'issue_decree')
        pm_notes = request.POST.get('pm_notes', '').strip()

        if action == 'return_completion' or request.POST.get('status') == BoardNomination.NominationStatus.RETURNED_FOR_COMPLETION:
            with transaction.atomic():
                nomination.status = BoardNomination.NominationStatus.RETURNED_FOR_COMPLETION
                nomination.pm_notes = pm_notes
                nomination.pm_endorsed_by = request.user
                nomination.pm_endorsed_at = timezone.now()
                nomination.save()

                record_audit_log(
                    user=request.user,
                    action='BOARD_NOMINATION_PM_RETURNED',
                    target_model='BoardNomination',
                    target_id=nomination.pk,
                    details=f"إعادة ملف ترشيح ({nomination.nominee_name}) لمعالي الوزير للاستكمال بملاحظات: {pm_notes}",
                    request=request
                )

                # Notify Minister of return for completion (Direct to Minister Hub Section 2) + Mirror to Secretariat Section 7
                minister_users = User.objects.filter(role=User.Roles.MINISTER, is_active=True)
                for min_u in minister_users:
                    send_notification(
                        user=min_u,
                        title="إعادة مذكرة ترشيح للاستكمال من ديوان رئاسة الوزراء",
                        message=f"أعاد دولة رئيس مجلس الوزراء مذكرة ترشيح ({nomination.nominee_name}) للاستكمال واستيفاء المتطلبات بملاحظات: ({pm_notes or 'استكمال مسوغات الترشيح'}).",
                        url="/decisions/minister-hub/?section=2"
                    )
                for sec in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
                    send_notification(
                        user=sec,
                        title=f"نسخة إشعار — إعادة مذكرة ترشيح للاستكمال ({nomination.nomination_letter_ref})",
                        message=f"أعاد ديوان رئاسة الوزراء مذكرة ترشيح ({nomination.nominee_name}) إلى معالي الوزير للاستكمال.",
                        url="/accreditation/secretariat-hub/?section=7"
                    )

            messages.warning(request, f"تمت إعادة مذكرة ترشيح ({nomination.nominee_name}) إلى وزارة التعليم العالي للاستكمال.")
            if request.POST.get('from_hub'):
                return redirect('/decisions/pm-hub/?section=1' if request.user.role == User.Roles.PRIME_MINISTER else '/decisions/minister-hub/?section=2')
            return redirect('decisions:minister_nominations_list')

        # Otherwise: Proceed with appointment decree
        decree_number = request.POST.get('republican_decree_number', '').strip()
        decree_date_str = request.POST.get('decree_date', '').strip()
        start_date_str = request.POST.get('appointment_start_date', '').strip()
        end_date_str = request.POST.get('appointment_end_date', '').strip()
        term_years = int(request.POST.get('term_years', 4))
        decree_doc = request.FILES.get('decree_document')
        status = request.POST.get('status', BoardNomination.NominationStatus.DECREE_ISSUED)

        if not decree_number:
            messages.error(request, "يرجى إدخال رقم القرار الجمهوري / قرار التعيين الصادر.")
            return redirect('decisions:minister_nominations_list')

        with transaction.atomic():
            from datetime import datetime
            nomination.republican_decree_number = decree_number
            if decree_date_str and isinstance(decree_date_str, str):
                try:
                    nomination.decree_date = datetime.strptime(decree_date_str, '%Y-%m-%d').date()
                except ValueError:
                    nomination.decree_date = timezone.now().date()
            else:
                nomination.decree_date = timezone.now().date()

            if start_date_str and isinstance(start_date_str, str):
                try:
                    start_dt = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                except ValueError:
                    start_dt = nomination.decree_date
            else:
                start_dt = nomination.decree_date
            nomination.appointment_start_date = start_dt

            if end_date_str and isinstance(end_date_str, str):
                try:
                    nomination.appointment_end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
                except ValueError:
                    nomination.appointment_end_date = None
            else:
                from apps.operations.deadline_engine import calculate_calendar_anniversary
                nomination.appointment_end_date = calculate_calendar_anniversary(start_dt, term_years)

            nomination.term_years = term_years
            if decree_doc:
                nomination.decree_document = decree_doc
            nomination.pm_notes = pm_notes
            nomination.status = status
            nomination.pm_endorsed_by = request.user
            nomination.pm_endorsed_at = timezone.now()

            # Smart Optional Account Provisioning / Linking (Option A2)
            position_to_role = {
                BoardNomination.ProposedPosition.CHAIRMAN: User.Roles.COUNCIL_CHAIRMAN,
                BoardNomination.ProposedPosition.VICE_CHAIRMAN: User.Roles.COUNCIL_VICE_CHAIRMAN,
            }
            target_role = position_to_role.get(nomination.proposed_position, User.Roles.BOARD_MEMBER)
            account_action = request.POST.get('account_action', 'NONE').strip()
            linked_account_msg = ""

            if account_action == 'LINK_EXISTING':
                app_uid = request.POST.get('appointed_user_id', '').strip()
                if app_uid.isdigit():
                    target_user = User.objects.filter(pk=int(app_uid)).first()
                    if target_user:
                        target_user.role = target_role
                        target_user.is_active = True
                        target_user.approval_status = User.ApprovalStatus.APPROVED
                        target_user.approved_by = request.user
                        target_user.approved_at = timezone.now()
                        target_user.save(update_fields=['role', 'is_active', 'approval_status', 'approved_by', 'approved_at'])
                        nomination.appointed_user = target_user
                        linked_account_msg = f" وتم ربط وتفعيل حساب ({target_user.username}) بدور ({target_user.get_role_display()})"
                        send_notification(
                            user=target_user,
                            title=f"تهنئة — صدور القرار الجمهوري ({decree_number}) وتفعيل صلاحياتكم القيادية",
                            message=f"تم تفعيل حسابكم بدور ({target_user.get_role_display()}) بموجب القرار الجمهوري رقم ({decree_number}) حتى ({nomination.appointment_end_date}).",
                            url="/decisions/chairman-hub/" if target_role == User.Roles.COUNCIL_CHAIRMAN else "/decisions/board-member-hub/",
                        )
            elif account_action == 'CREATE_NEW':
                new_username = request.POST.get('new_username', '').strip()
                new_email = request.POST.get('new_email', '').strip()
                new_password = request.POST.get('new_password', '').strip() or 'CAQA@2026'
                if new_username and not User.objects.filter(username=new_username).exists():
                    new_user = User.objects.create_user(
                        username=new_username,
                        email=new_email,
                        password=new_password,
                        first_name=nomination.nominee_name[:150],
                        role=target_role,
                        academic_title=nomination.academic_rank[:50],
                        specialization=nomination.specialization[:150],
                        is_active=True,
                        approval_status=User.ApprovalStatus.APPROVED,
                        approved_by=request.user,
                        approved_at=timezone.now(),
                    )
                    nomination.appointed_user = new_user
                    linked_account_msg = f" وتم إنشاء وتفعيل الحساب الجديد ({new_user.username}) بدور ({new_user.get_role_display()})"
                    send_notification(
                        user=new_user,
                        title=f"تفعيل حسابكم القيادي بموجب القرار الجمهوري ({decree_number})",
                        message=f"مرحباً بكم في بوابة مجلس الاعتماد الأكاديمي؛ تم إنشاء وتفعيل حسابكم بدور ({new_user.get_role_display()}) بموجب القرار الجمهوري ({decree_number}).",
                        url="/decisions/chairman-hub/" if target_role == User.Roles.COUNCIL_CHAIRMAN else "/decisions/board-member-hub/",
                    )

            nomination.save()

            # Record in Centralized Sovereign Transactions
            trx = SovereignTransaction.objects.filter(reference_number=nomination.nomination_letter_ref).first()
            if trx:
                trx.transition_to(
                    SovereignTransaction.TransactionStatus.APPROVED,
                    actor=request.user,
                    reason=f"صدور القرار الجمهوري رقم ({decree_number}){linked_account_msg}"
                )
            else:
                SovereignTransaction.objects.create(
                    reference_number=f"DEC-{decree_number}",
                    transaction_type=SovereignTransaction.TransactionType.PRESIDENTIAL_DECREE,
                    sender=request.user,
                    sending_authority="رئاسة مجلس الوزراء - ديوان رئيس الوزراء",
                    receiving_authority="وزارة التعليم العالي ومجلس الاعتماد الأكاديمي",
                    subject=f"قرار تعيين جمهوري ({nomination.nominee_name}) - {nomination.get_proposed_position_display()}",
                    description=f"القرار الجمهوري رقم ({decree_number}) وتاريخ ({nomination.decree_date}) للمدة ({term_years} سنوات){linked_account_msg}",
                    official_document=nomination.decree_document,
                    status=SovereignTransaction.TransactionStatus.COMPLETED
                )

            try:
                from apps.accreditation.secretariat_hub_views import _log_sec_action
                _log_sec_action(
                    section_number=7,
                    action_code='PM_REPUBLICAN_DECREE_ISSUED',
                    title=f"صدور القرار الجمهوري ({decree_number}) بتعيين ({nomination.nominee_name}) — {nomination.get_proposed_position_display()}",
                    actor=request.user,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=f"سريان التعيين حتى: {nomination.appointment_end_date}{linked_account_msg}",
                )
            except Exception:
                pass

            record_audit_log(
                user=request.user,
                action='BOARD_NOMINATION_PM_DECREED',
                target_model='BoardNomination',
                target_id=nomination.pk,
                details=f"اعتماد وتوثيق القرار الجمهوري برقم ({decree_number}) لتعيين المرشح ({nomination.nominee_name}) بمنصب ({nomination.get_proposed_position_display()}) بواسطة ({request.user.get_role_display()}) (فترة السريان حتى: {nomination.appointment_end_date}){linked_account_msg}",
                request=request
            )

            # Targeted Hub Notifications (Direct + Automatic Mirror to Secretariat Sec 7, SecGen Sec 2, Chairman Sec 4)
            role_url_map = [
                (User.Roles.MINISTER, "/decisions/minister-hub/?section=2"),
                (User.Roles.COUNCIL_CHAIRMAN, "/decisions/chairman-hub/?section=4"),
                (User.Roles.COUNCIL_VICE_CHAIRMAN, "/decisions/board-member-hub/?section=3"),
                (User.Roles.COUNCIL_SECRETARY_GENERAL, "/accreditation/secgen-hub/?section=2"),
                (User.Roles.COUNCIL_SECRETARY, "/accreditation/secretariat-hub/?section=7"),
            ]
            for r_code, r_url in role_url_map:
                for recip in User.objects.filter(role=r_code, is_active=True):
                    send_notification(
                        user=recip,
                        title=f"صدور قرار تعيين جمهوري لمجلس إدارة الاعتماد ({decree_number})",
                        message=f"صدر القرار الجمهوري برقم ({decree_number}) بتعيين ({nomination.nominee_name}) في منصب ({nomination.get_proposed_position_display()}) بمجلس إدارة الاعتماد{linked_account_msg}.",
                        url=r_url,
                    )

            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()

        messages.success(request, f"تم اعتماد الترشيح وتوثيق صدور القرار الجمهوري برقم ({decree_number}) ونفاذ فترة التعيين حتى ({nomination.appointment_end_date}){linked_account_msg} بنجاح.")
        if request.POST.get('from_hub'):
            return redirect('/decisions/pm-hub/?section=1' if request.user.role == User.Roles.PRIME_MINISTER else '/decisions/minister-hub/?section=2')
        return redirect('decisions:minister_nominations_list')

    return redirect('decisions:minister_nominations_list')


@login_required
def minister_policies_list(request):
    """
    Lists council policies, regulations, and standards manuals submitted for Ministerial Ratification.
    """
    if not _check_policy_and_council_access(request.user):
        messages.error(request, "غير مصرح لك باستعراض لوائح وسياسات المجلس.")
        return redirect('core_dashboard')

    status_filter = request.GET.get('status', '')
    policies = CouncilPolicy.objects.all().order_by('-submission_date', '-created_at')
    if status_filter:
        policies = policies.filter(status=status_filter)

    return render(request, 'decisions/minister_policies.html', {
        'policies': policies,
        'status_filter': status_filter,
        'status_choices': CouncilPolicy.RatificationStatus.choices,
        'type_choices': CouncilPolicy.PolicyType.choices,
        'can_ratify': _check_ministerial_access(request.user),
    })


@login_required
def minister_policy_create(request):
    """
    Registers a new policy or executive regulation referred from the Council Presidency/Secretariat
    to the Minister for Ratification.
    CB-2: Individual BOARD_MEMBER cannot bypass Council governance to submit policies directly to the Minister.
    """
    from django.http import HttpResponseForbidden
    from apps.accreditation.views import _validate_uploaded_file

    can_refer_policy = (
        request.user.is_superuser
        or request.user.role in [
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.MINISTER,
            User.Roles.ADMIN,
        ]
    )
    if not can_refer_policy:
        return HttpResponseForbidden("غير مصرح لك بإحالة لوائح للمصادقة الوزارية؛ الإحالة محصورة برئاسة المجلس والأمين العام ومعالي الوزير.")

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        p_type = request.POST.get('policy_type', CouncilPolicy.PolicyType.EXECUTIVE_REGULATION)
        session_ref = request.POST.get('council_session_ref', '').strip()
        date_str = request.POST.get('submission_date', '').strip()
        summary = request.POST.get('summary', '').strip()
        doc_file = request.FILES.get('document_file')

        if doc_file:
            ok_f, err_f = _validate_uploaded_file(doc_file)
            if not ok_f:
                messages.error(request, err_f)
                return redirect('decisions:minister_policies_list')

        if not title or not session_ref or not summary:
            messages.error(request, "يرجى استيفاء كافة بيانات الوثيقة (العنوان، مرجع جلسة المجلس، الخلاصة).")
            return redirect('decisions:minister_policies_list')

        with transaction.atomic():
            policy = CouncilPolicy.objects.create(
                title=title,
                policy_type=p_type,
                council_session_ref=session_ref,
                submission_date=date_str if date_str else timezone.now().date(),
                summary=summary,
                document_file=doc_file,
                status=CouncilPolicy.RatificationStatus.PENDING_RATIFICATION,
            )

            # Centralized Sovereign Transaction Record
            min_user = User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
            trx_ref = f"POL-2026-{policy.pk:03d}"
            SovereignTransaction.objects.create(
                reference_number=trx_ref,
                transaction_type=SovereignTransaction.TransactionType.POLICY_RATIFICATION,
                sender=request.user,
                recipient=min_user,
                sending_authority="مجلس الاعتماد الأكاديمي - رئاسة المجلس والأمانة العامة",
                receiving_authority="وزارة التعليم العالي - ديوان معالي الوزير",
                subject=f"إحالة ({policy.title}) للمصادقة الوزارية والنفاذ",
                description=f"وثيقة ({policy.get_policy_type_display()}) بموجب إقرار جلسة المجلس ({policy.council_session_ref})",
                official_document=policy.document_file,
                status=SovereignTransaction.TransactionStatus.SUBMITTED
            )

            record_audit_log(
                user=request.user,
                action='COUNCIL_POLICY_SUBMITTED',
                target_model='CouncilPolicy',
                target_id=policy.pk,
                details=f"إحالة ({policy.title}) لمعالي الوزير للمصادقة الوزارية بموجب جلسة المجلس ({policy.council_session_ref})",
                request=request
            )

            # Statutory Notification to H.E. Minister
            minister_users = User.objects.filter(role=User.Roles.MINISTER, is_active=True)
            for m in minister_users:
                send_notification(
                    user=m,
                    title="إحالة لائحة/سياسة صادرة عن المجلس للمصادقة الوزارية",
                    message=f"أحال مجلس الاعتماد الأكاديمي وثيقة ({policy.title}) بموجب إقرار جلسة المجلس ({policy.council_session_ref}) للمصادقة الوزارية وإصدار القرار التنفيذي.",
                    url="/decisions/minister/policies/"
                )

            # Sync to My Library
            try:
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

        messages.success(request, f"تم بنجاح تسجيل وإحالة ({policy.title}) للعرض والمصادقة الوزارية وإشعار معالي الوزير.")
        if request.POST.get('from_hub'):
            return redirect('/decisions/minister-hub/?section=1')
        return redirect('decisions:minister_policies_list')

    return redirect('decisions:minister_policies_list')


@login_required
def minister_policy_ratify(request, pk):
    """
    Ministerial Ratification Action: H.E. the Minister officially ratifies the policy,
    issues the Ministerial Decree number, sets the effective date, returns with directives,
    or formally rejects.
    """
    if not _check_ministerial_access(request.user):
        messages.error(request, "غير مصرح لك بالمصادقة على لوائح وسياسات المجلس.")
        return redirect('core_dashboard')

    policy = get_object_or_404(CouncilPolicy, pk=pk)

    if request.method == 'POST':
        action_decision = request.POST.get('action_decision')  # 'RATIFY' or 'RETURN_REVISION' or 'REJECT'
        decree_num = request.POST.get('ministerial_decree_number', '').strip()
        ratif_date_str = request.POST.get('ratification_date', '').strip()
        effective_date_str = request.POST.get('effective_date', '').strip()
        directive = request.POST.get('minister_directive', '').strip()

        with transaction.atomic():
            trx = SovereignTransaction.objects.filter(
                transaction_type=SovereignTransaction.TransactionType.POLICY_RATIFICATION,
                subject__icontains=policy.title
            ).first()

            if action_decision == 'RATIFY':
                if not decree_num:
                    messages.error(request, "يرجى إدخال رقم وتاريخ القرار الوزاري الصادر بالمصادقة والنفاذ.")
                    return redirect('decisions:minister_policies_list')
                policy.status = CouncilPolicy.RatificationStatus.RATIFIED
                policy.ministerial_decree_number = decree_num
                policy.ratification_date = ratif_date_str if ratif_date_str else timezone.now().date()
                policy.effective_date = effective_date_str if effective_date_str else policy.ratification_date
                policy.minister_directive = directive
                policy.ratified_by = request.user
                policy.save()

                if trx:
                    trx.transition_to(
                        SovereignTransaction.TransactionStatus.APPROVED,
                        actor=request.user,
                        reason=f"المصادقة بالقرار الوزاري رقم ({decree_num})"
                    )

                record_audit_log(
                    user=request.user,
                    action='POLICY_MINISTERIAL_RATIFIED',
                    target_model='CouncilPolicy',
                    target_id=policy.pk,
                    details=f"المصادقة الوزارية على ({policy.title}) بموجب القرار الوزاري ({decree_num})",
                    request=request
                )

                # Broadcast official notification to Council Leadership & Board Members
                # Targeted Hub Notifications (Direct + Automatic Mirror to Chairman Sec 4, SecGen Sec 2, Secretariat Sec 7)
                try:
                    from apps.accreditation.secretariat_hub_views import _log_sec_action
                    _log_sec_action(
                        section_number=7,
                        action_code='MINISTER_POLICY_RATIFIED',
                        title=f"المصادقة الوزارية بالقرار ({decree_num}) على اللائحة: {policy.title}",
                        actor=request.user,
                        target_role=User.Roles.COUNCIL_CHAIRMAN,
                        notes=directive,
                    )
                except Exception:
                    pass
                for r_code, r_url in [
                    (User.Roles.COUNCIL_CHAIRMAN, "/decisions/chairman-hub/?section=4"),
                    (User.Roles.COUNCIL_VICE_CHAIRMAN, "/decisions/board-member-hub/?section=3"),
                    (User.Roles.BOARD_MEMBER, "/decisions/board-member-hub/?section=3"),
                    (User.Roles.COUNCIL_SECRETARY_GENERAL, "/accreditation/secgen-hub/?section=2"),
                    (User.Roles.COUNCIL_SECRETARY, "/accreditation/secretariat-hub/?section=7"),
                ]:
                    for recip in User.objects.filter(role=r_code, is_active=True):
                        send_notification(
                            user=recip,
                            title="المصادقة الوزارية على لائحة/سياسة صادرة عن المجلس ونفاذها",
                            message=f"أصدر معالي الوزير القرار الوزاري ({decree_num}) بالمصادقة على وثيقة ({policy.title}) وبدء سريانها ونفاذها.",
                            url=r_url,
                        )

                # Sync ratified policy to My Library
                try:
                    from apps.accounts.library_service import sync_system_assets_to_library
                    from apps.decisions.policy_lifecycle_views import sync_single_policy_to_library, get_audience_users
                    sync_single_policy_to_library(policy, actor=request.user)
                    sync_system_assets_to_library()
                except Exception:
                    pass

                # Optional instant publish & enforcement when requested from Ministerial form
                if request.POST.get('publish_immediately') == '1':
                    policy.status = CouncilPolicy.RatificationStatus.EFFECTIVE
                    policy.published_at = timezone.now()
                    policy.published_by = request.user
                    policy.save(update_fields=['status', 'published_at', 'published_by', 'updated_at'])
                    if policy.supersedes_policy_id:
                        old_pol = policy.supersedes_policy
                        old_pol.status = CouncilPolicy.RatificationStatus.SUPERSEDED
                        old_pol.save(update_fields=['status', 'updated_at'])
                    try:
                        from apps.decisions.policy_lifecycle_views import get_audience_users
                        for recip in get_audience_users(policy.target_audience):
                            if recip.pk != request.user.pk:
                                send_notification(
                                    user=recip,
                                    title=f"نشر ونفاذ لائحة/سياسة رسمية: {policy.title}",
                                    message=f"صادق معالي الوزير بالقرار ({decree_num}) ونُشرت اللائحة ({policy.title} v{policy.version_number}) للتطبيق الفوري.",
                                    url="/decisions/policies/registry/",
                                )
                    except Exception:
                        pass

                messages.success(request, f"تمت المصادقة الوزارية بنجاح وإصدار القرار الوزاري ({decree_num}) ونفاذ ({policy.title}).")

            elif action_decision == 'RETURN_REVISION':
                policy.status = CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS
                policy.minister_directive = directive
                policy.save()

                if trx:
                    trx.transition_to(
                        SovereignTransaction.TransactionStatus.RETURNED_FOR_COMPLETION,
                        actor=request.user,
                        reason=f"إعادة بملاحظات للتعديل: {directive}"
                    )

                record_audit_log(
                    user=request.user,
                    action='POLICY_RETURNED_FOR_REVISION',
                    target_model='CouncilPolicy',
                    target_id=policy.pk,
                    details=f"إعادة وثيقة ({policy.title}) للمجلس لإجراء تعديلات وملاحظات معالي الوزير",
                    request=request
                )

                try:
                    from apps.accreditation.secretariat_hub_views import _log_sec_action
                    _log_sec_action(
                        section_number=7,
                        action_code='MINISTER_POLICY_RETURNED',
                        title=f"إعادة اللائحة ({policy.title}) بملاحظات من معالي الوزير",
                        actor=request.user,
                        target_role=User.Roles.COUNCIL_CHAIRMAN,
                        notes=directive,
                    )
                except Exception:
                    pass
                for r_code, r_url in [
                    (User.Roles.COUNCIL_CHAIRMAN, "/decisions/chairman-hub/?section=4"),
                    (User.Roles.COUNCIL_VICE_CHAIRMAN, "/decisions/board-member-hub/?section=3"),
                    (User.Roles.COUNCIL_SECRETARY_GENERAL, "/accreditation/secgen-hub/?section=2"),
                    (User.Roles.COUNCIL_SECRETARY, "/accreditation/secretariat-hub/?section=7"),
                ]:
                    for recip in User.objects.filter(role=r_code, is_active=True):
                        send_notification(
                            user=recip,
                            title="إعادة وثيقة لائحة/سياسة بملاحظات وتوجيهات معالي الوزير",
                            message=f"أعاد معالي الوزير وثيقة ({policy.title}) للمجلس لاستيفاء الملاحظات: ({directive or 'تعديل الصياغة والمواد'}).",
                            url=r_url,
                        )

                messages.warning(request, f"تمت إعادة وثيقة ({policy.title}) إلى المجلس مع توجيهات وملاحظات معالي الوزير.")

            elif action_decision == 'REJECT':
                policy.status = CouncilPolicy.RatificationStatus.REJECTED
                policy.minister_directive = directive
                policy.save()

                if trx:
                    trx.transition_to(
                        SovereignTransaction.TransactionStatus.REJECTED,
                        actor=request.user,
                        reason=f"رفض المصادقة: {directive}"
                    )

                record_audit_log(
                    user=request.user,
                    action='POLICY_MINISTERIAL_REJECTED',
                    target_model='CouncilPolicy',
                    target_id=policy.pk,
                    details=f"رفض المصادقة الوزارية على وثيقة ({policy.title}): {directive}",
                    request=request
                )

                notify_role(
                    [
                        User.Roles.COUNCIL_CHAIRMAN,
                        User.Roles.COUNCIL_SECRETARY_GENERAL
                    ],
                    title="قرار معالي الوزير حيال اللائحة/السياسة المعروضة",
                    message=f"تقرر عدم المصادقة على وثيقة ({policy.title}) للأسباب: ({directive or 'غير معتمد'}).",
                    url="/decisions/minister/policies/"
                )

                messages.error(request, f"تم توثيق عدم المصادقة على وثيقة ({policy.title}) وإشعار قيادة المجلس.")

        if request.POST.get('from_hub'):
            return redirect('/decisions/minister-hub/?section=1')
        return redirect('decisions:minister_policies_list')

    return redirect('decisions:minister_policies_list')
