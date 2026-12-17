from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import models, transaction
from django.http import HttpResponseForbidden
from .models import TrainingProgram, TrainingParticipant, SupportTicket, FeeSchedule, Invoice
from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.models import AccreditationApplication
from .services import (
    notify_invoice_issued,
    notify_payment_receipt_uploaded,
    notify_payment_receipt_acknowledged,
    notify_payment_confirmed,
    notify_payment_rejected,
    notify_finance_to_secretariat,
)

@login_required
def training_list(request):
    programs = TrainingProgram.objects.filter(is_active=True).prefetch_related('participants__user').order_by('-start_date')
    user_registrations = set(
        TrainingParticipant.objects.filter(user=request.user).values_list('program_id', flat=True)
    )
    is_dg_quality = request.user.role in [User.Roles.DG_QUALITY, User.Roles.ADMIN] or request.user.is_superuser
    return render(request, 'operations/training_list.html', {
        'programs': programs,
        'user_registrations': user_registrations,
        'is_dg_quality': is_dg_quality,
    })

@login_required
def training_create(request):
    if not (request.user.role in [User.Roles.DG_QUALITY, User.Roles.MINISTER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.ADMIN] or request.user.is_superuser):
        messages.error(request, "غير مصرح لك: إنشاء البرامج التدريبية واتفاقيات التأهيل اختصاص الإدارة العامة للجودة والقيادة العليا.")
        return redirect('operations:training_list')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        program_kind = request.POST.get('program_kind', TrainingProgram.ProgramKind.WORKSHOP).strip()
        if program_kind not in dict(TrainingProgram.ProgramKind.choices):
            program_kind = TrainingProgram.ProgramKind.WORKSHOP
        is_ministry_sponsored = request.POST.get('is_ministry_sponsored') in ('1', 'on', 'true', 'True') or request.user.role == User.Roles.MINISTER
        partner_inst_id = request.POST.get('partner_institution_id', '').strip()
        track = request.POST.get('track', '').strip() or None
        trainer = request.POST.get('trainer_name', '').strip()
        start_date = request.POST.get('start_date')
        end_date = request.POST.get('end_date')
        location = request.POST.get('location_or_online', '').strip() or 'مقر المجلس - قاعة التدريب'
        audience = request.POST.get('target_audience', '').strip()
        materials_url = request.POST.get('materials_url', '').strip()

        if not title or not trainer or not start_date or not end_date:
            messages.error(request, "يرجى تعبئة كافة الحقول الإلزامية للبرنامج التدريبي.")
            return redirect('operations:training_list')

        partner_inst = None
        if partner_inst_id.isdigit():
            from apps.institutions.models import Institution
            partner_inst = Institution.objects.filter(pk=int(partner_inst_id)).first()

        prog = TrainingProgram.objects.create(
            title=title,
            program_kind=program_kind,
            is_ministry_sponsored=is_ministry_sponsored,
            partner_institution=partner_inst,
            track=track,
            trainer_name=trainer,
            start_date=start_date,
            end_date=end_date,
            location_or_online=location,
            target_audience=audience,
            materials_url=materials_url,
            is_active=True
        )
        record_audit_log(
            user=request.user,
            action='TRAINING_PROGRAM_CREATED',
            target_model='TrainingProgram',
            target_id=prog.pk,
            details=f"إنشاء فعالية/اتفاقية تأهيل ({prog.get_program_kind_display()}): {title} (رعاية وزارية: {is_ministry_sponsored})",
            request=request
        )
        if is_ministry_sponsored:
            for min_u in User.objects.filter(role=User.Roles.MINISTER, is_active=True, approval_status=User.ApprovalStatus.APPROVED):
                if min_u.pk != request.user.pk:
                    send_notification(
                        user=min_u,
                        title=f"فعالية / اتفاقية تأهيل مشتركة برعاية الوزارة: {title}",
                        message=f"تم تسجيل ({prog.get_program_kind_display()}): {title} بالتعاون بين مجلس الاعتماد ووزارة التعليم العالي.",
                        url="/operations/training/",
                    )
        messages.success(request, f"تم إنشاء ونشر ({prog.get_program_kind_display()}) بنجاح: ({title}).")
    return redirect('operations:training_list')

@login_required
def training_register(request, pk):
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if request.user.role in [User.Roles.PUBLIC_VERIFIER, User.Roles.UNASSIGNED]:
        return HttpResponseForbidden("غير مصرح لك بالتسجيل في برامج التدريب التخصصية قبل توصيف دورك في المنظومة.")

    program = get_object_or_404(TrainingProgram, pk=pk, is_active=True)
    participant, created = TrainingParticipant.objects.get_or_create(
        program=program,
        user=request.user
    )
    if created:
        messages.success(request, f"تم تسجيلك بنجاح في البرنامج التدريبي: ({program.title}).")
    else:
        messages.info(request, "أنت مسجل بالفعل في هذا البرنامج التدريبي.")
    return redirect('operations:training_list')

@login_required
def support_tickets(request):
    if request.user.is_council or request.user.is_board or request.user.is_staff or request.user.is_superuser:
        tickets = SupportTicket.objects.select_related('institution', 'user').order_by('-created_at')
    elif request.user.role == User.Roles.PUBLIC_VERIFIER or not request.user.institution:
        tickets = SupportTicket.objects.filter(user=request.user).order_by('-created_at')
    else:
        tickets = SupportTicket.objects.filter(
            models.Q(institution=request.user.institution) | models.Q(user=request.user)
        ).select_related('institution', 'user').order_by('-created_at')

    if request.method == 'POST':
        subject = request.POST.get('subject', '').strip()
        category = request.POST.get('category', SupportTicket.TicketCategory.TECHNICAL)
        message = request.POST.get('message', '').strip()
        target_inst = request.POST.get('target_institution_name', '').strip()
        verif_code = request.POST.get('verification_code', '').strip()
        ticket_num = f"TCK-{timezone.now().year}-{SupportTicket.objects.count()+1:04d}"

        inst = request.user.institution

        ticket = SupportTicket.objects.create(
            institution=inst,
            user=request.user,
            ticket_number=ticket_num,
            category=category,
            subject=subject,
            message=message,
            target_institution_name=target_inst,
            verification_code=verif_code,
        )
        # XC-5: Notify the specialized Secretariat/IT directorate responsible for this ticket category
        cat_role_map = {
            SupportTicket.TicketCategory.STANDARDS: [User.Roles.DG_QUALITY],
            SupportTicket.TicketCategory.PROCEDURAL: [User.Roles.DG_QUALITY, User.Roles.COUNCIL_SECRETARY],
            SupportTicket.TicketCategory.QUALITY_COMPLAINT: [User.Roles.DG_QUALITY],
            SupportTicket.TicketCategory.FINANCIAL: [User.Roles.DG_FINANCE_ADMIN],
            SupportTicket.TicketCategory.TECHNICAL: [User.Roles.IT_DIRECTOR, User.Roles.ADMIN],
            SupportTicket.TicketCategory.VERIFICATION_REQUEST: [User.Roles.COUNCIL_SECRETARY, User.Roles.DG_ACCREDITATION],
        }
        target_roles = cat_role_map.get(category, [User.Roles.COUNCIL_SECRETARY])
        for staff_u in User.objects.filter(role__in=target_roles, is_active=True, approval_status=User.ApprovalStatus.APPROVED):
            if staff_u.pk != request.user.pk:
                send_notification(
                    user=staff_u,
                    title=f"تذكرة جديدة ({ticket.get_category_display()}): {ticket.ticket_number}",
                    message=f"وردت تذكرة بعنوان ({ticket.subject}) من ({request.user.get_full_name() or request.user.username}).",
                    url="/accreditation/dg-quality-hub/?section=4" if staff_u.role == User.Roles.DG_QUALITY else "/operations/support/",
                )
        record_audit_log(
            user=request.user,
            action='SUPPORT_TICKET_CREATED',
            target_model='SupportTicket',
            target_id=ticket.pk,
            details=f"فتح تذكرة استفسار/بلاغ جودة جديدة برقم ({ticket.ticket_number}) - التصنيف: {ticket.get_category_display()}",
            request=request
        )
        messages.success(request, f"تم إرسال تذكرتك بنجاح برقم ({ticket.ticket_number}) وسيتم الرد عليك وتدقيق طلبك رسمياً.")
        return redirect('operations:support_tickets')

    return render(request, 'operations/support_tickets.html', {'tickets': tickets, 'categories': SupportTicket.TicketCategory.choices})

@login_required
def invoices_list(request):
    can_manage_finance = (
        request.user.role in [
            User.Roles.DG_FINANCE_ADMIN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.ADMIN
        ]
        or request.user.has_perm_code('can_issue_financial_clearance')
        or request.user.has_perm_code('can_verify_payment')
        or request.user.is_superuser
    )

    if request.user.is_council or request.user.is_board or request.user.is_staff or can_manage_finance:
        invoices = Invoice.objects.select_related('application__institution', 'fee_schedule').order_by('-issued_at')
    else:
        invoices = Invoice.objects.filter(application__institution=request.user.institution).order_by('-issued_at')

    status_filter = request.GET.get('status', '').strip()
    if status_filter:
        invoices = invoices.filter(status=status_filter)

    applications = []
    fee_schedules = []
    is_dg_finance = (request.user.role == User.Roles.DG_FINANCE_ADMIN)
    pending_cost_apps = []
    if is_dg_finance:
        from apps.accreditation.models import ApplicationStatus
        pending_cost_apps = AccreditationApplication.objects.filter(
            status=ApplicationStatus.PENDING_FINANCE_ESTIMATION
        ).select_related('institution', 'college', 'program', 'referred_to_finance_by').order_by('-updated_at')

    if can_manage_finance:
        applications = AccreditationApplication.objects.select_related('institution', 'program').all().order_by('-created_at')[:50]
        fee_schedules = FeeSchedule.objects.filter(is_active=True).order_by('service_name')

    return render(request, 'operations/invoices_list.html', {
        'invoices': invoices,
        'status_filter': status_filter,
        'can_manage_finance': can_manage_finance,
        'is_dg_finance': is_dg_finance,
        'pending_cost_apps': pending_cost_apps,
        'applications': applications,
        'fee_schedules': fee_schedules,
    })


@login_required
def invoice_create(request):
    """
    Allows DG Finance & Administration to issue an official financial claim/invoice
    linked to an accreditation application and regulatory fee schedule.
    """
    can_manage_finance = (
        request.user.role in [
            User.Roles.DG_FINANCE_ADMIN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.ADMIN
        ]
        or request.user.has_perm_code('can_issue_financial_clearance')
        or request.user.has_perm_code('can_verify_payment')
        or request.user.is_superuser
    )
    if not can_manage_finance:
        messages.error(request, "غير مصرح لك: إصدار المطالبات وسندات الإبراء المالي مخصص حصراً للشؤون المالية والإدارية.")
        return redirect('operations:invoices_list')

    if request.method == 'POST':
        app_id = request.POST.get('application_id')
        fee_id = request.POST.get('fee_schedule_id')
        custom_amount = request.POST.get('custom_amount', '').strip()

        if not app_id or not fee_id:
            messages.error(request, "يرجى اختيار طلب الاعتماد ولائحة الرسوم المعتمدة.")
            return redirect('operations:invoices_list')

        app = get_object_or_404(AccreditationApplication, pk=app_id)
        fee = get_object_or_404(FeeSchedule, pk=fee_id)
        try:
            amount = float(custom_amount) if custom_amount else fee.amount_yer
        except ValueError:
            amount = fee.amount_yer

        inv_count = Invoice.objects.count() + 1
        inv_num = f"INV-{timezone.now().year}-{inv_count:04d}"

        with transaction.atomic():
            invoice = Invoice.objects.create(
                invoice_number=inv_num,
                application=app,
                fee_schedule=fee,
                total_amount=amount,
                status=Invoice.PaymentStatus.UNPAID
            )

            record_audit_log(
                user=request.user,
                action='INVOICE_CREATED',
                target_model='Invoice',
                target_id=invoice.pk,
                details=f"إصدار مطالبة مالية رسمية ({inv_num}) للمؤسسة ({app.institution.name}) بمبلغ ({amount} ر.ي)",
                request=request
            )

            from apps.accounts.library_service import sync_system_assets_to_library
            sync_system_assets_to_library()

            notify_invoice_issued(invoice)

        messages.success(request, f"تم إصدار المطالبة المالية بنجاح برقم ({inv_num}) للمؤسسة ({app.institution.name}).")
        return redirect('operations:invoice_detail', pk=invoice.pk)

    return redirect('operations:invoices_list')

@login_required
def invoice_detail(request, pk):
    from apps.accreditation.views import _validate_uploaded_file

    invoice = get_object_or_404(Invoice.objects.select_related('application__institution', 'fee_schedule'), pk=pk)

    # Strict Fail-Closed Read Authorization Guard (GS-3: fixes IDOR)
    user = request.user
    allowed_internal_roles = {
        User.Roles.ADMIN,
        User.Roles.DG_FINANCE_ADMIN,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.DG_ACCREDITATION,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.BOARD_MEMBER,
    }
    if user.is_superuser or user.role in allowed_internal_roles:
        pass
    elif user.is_institution_rep:
        if not user.institution_id or not invoice.application_id or invoice.application.institution_id != user.institution_id:
            return HttpResponseForbidden("غير مصرح لك بالاطلاع على مطالبات مالية لمؤسسة أخرى.")
    else:
        return HttpResponseForbidden("غير مصرح لك بالاطلاع على المطالبات والسندات المالية.")

    is_owner_president = (
        user.role == User.Roles.UNIVERSITY_PRESIDENT and
        bool(user.institution_id) and
        invoice.application_id is not None and
        user.institution_id == invoice.application.institution_id
    )
    is_dg_finance = (user.role == User.Roles.DG_FINANCE_ADMIN or user.is_superuser)

    if request.method == 'POST' and 'upload_proof' in request.POST:
        # Phase 2 Strict Rule: ONLY University President of the applicant institution can pay fees
        if not is_owner_president:
            return HttpResponseForbidden(
                "غير مصرح لك: تسديد رسوم الاعتماد ورفع إشعار السداد مخصص حصراً لرئيس الجامعة صاحبة الطلب فقط."
            )

        ref = request.POST.get('payment_reference', '').strip()
        proof_file = request.FILES.get('proof_of_payment')
        if not ref:
            messages.error(request, "يرجى إدخال رقم وتاريخ إشعار التوريد البنكي.")
            return redirect('operations:invoice_detail', pk=invoice.pk)

        if proof_file:
            ok_f, err_f = _validate_uploaded_file(proof_file)
            if not ok_f:
                messages.error(request, err_f)
                return redirect('operations:invoice_detail', pk=invoice.pk)

        with transaction.atomic():
            invoice.payment_reference = ref
            if proof_file:
                invoice.proof_of_payment = proof_file
            invoice.save()

            if invoice.application_id:
                from apps.accreditation.models import SecretariatHubState
                hub = SecretariatHubState.for_app(invoice.application)
                hub.finance_status = SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE
                hub.save(update_fields=['finance_status', 'updated_at'])

            record_audit_log(
                user=request.user,
                action='INVOICE_RECEIPT_UPLOADED',
                target_model='Invoice',
                target_id=invoice.pk,
                details=f"تسديد رسوم الاعتماد ورفع إشعار التوريد البنكي برقم ({invoice.payment_reference}) للمطالبة ({invoice.invoice_number}) بواسطة رئيس الجامعة",
                request=request
            )

            # Phase 2 Strict Notification: EXCLUSIVELY to DG Finance & Admin ONLY
            fin_users = User.objects.filter(
                role=User.Roles.DG_FINANCE_ADMIN,
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )
            for fin in fin_users:
                send_notification(
                    user=fin,
                    title=f"تأكيد تسديد رسوم الاعتماد من {invoice.application.institution.name}",
                    message=(
                        f"قام رئيس جامعة ({invoice.application.institution.name}) بتسديد رسوم طلب الاعتماد رقم "
                        f"({invoice.application.application_number}) للمطالبة المالية ({invoice.invoice_number}) "
                        f"بمبلغ ({invoice.total_amount:,.2f}) برقم إشعار/سند ({invoice.payment_reference}). "
                        f"يرجى التحقق وتأكيد استلام السداد وإصدار سند الإبراء المالي."
                    ),
                    url="/accreditation/dg-finance-hub/?section=2",
                )

        messages.success(request, "تم تسجيل تسديد الرسوم ورفع إشعار التوريد البنكي بنجاح وإرسال إشعار التأكيد إلى مدير عام الشؤون المالية والإدارية.")
        return redirect('operations:invoice_detail', pk=invoice.pk)

    if request.method == 'POST' and 'confirm_payment' in request.POST:
        # Phase 2 Strict Rule: ONLY DG_FINANCE_ADMIN confirms fee payment
        if not is_dg_finance:
            return HttpResponseForbidden(
                "غير مصرح لك: اعتماد وتأكيد تسديد الرسوم وإصدار سند الإبراء المالي مخصص حصراً لمدير عام الشؤون المالية والإدارية."
            )

        with transaction.atomic():
            invoice.status = Invoice.PaymentStatus.PAID
            invoice.verified_by = request.user
            invoice.paid_at = timezone.now()
            invoice.save()

            app = invoice.application
            if app:
                from apps.accreditation.models import ApplicationStatus, ApplicationStatusHistory, SecretariatHubState
                ApplicationStatusHistory.objects.create(
                    application=app,
                    from_stage=app.current_stage,
                    to_stage=app.current_stage,
                    from_status=app.status,
                    to_status=app.status,
                    changed_by=request.user,
                    reason=f"تأكيد استلام تسديد الرسوم وإصدار المخالصة المالية للمطالبة ({invoice.invoice_number}) بواسطة مدير عام الشؤون المالية"
                )
                hub = SecretariatHubState.for_app(app)
                hub.finance_status = SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED
                hub.clearance_confirmed_at = timezone.now()
                hub.clearance_confirmed_by = request.user
                hub.save(update_fields=['finance_status', 'clearance_confirmed_at', 'clearance_confirmed_by', 'updated_at'])
                for sec in User.objects.filter(role=User.Roles.COUNCIL_SECRETARY, is_active=True):
                    send_notification(
                        user=sec,
                        title=f"تم التسديد واعتماد الإخلاء المالي للطلب ({app.application_number})",
                        message=(
                            f"أكد مدير عام الشؤون المالية والإدارية استلام الرسوم واعتماد الإخلاء المالي "
                            f"لمؤسسة ({app.institution.name}) للطلب رقم ({app.application_number})."
                        ),
                        url="/accreditation/secretariat-hub/?section=8",
                    )

            try:
                from apps.decisions.models import SovereignTransaction
                SovereignTransaction.record_lifecycle_movement(
                    transaction_type=SovereignTransaction.TransactionType.FINANCIAL_CLAIM_CLEARANCE,
                    subject=f"تأكيد السداد وسند الإبراء المالي ({invoice.invoice_number})",
                    description=f"إبراء الذمة المالية للمطالبة ({invoice.invoice_number}) بمبلغ ({invoice.total_amount}) للطلب ({app.application_number if app else ''}).",
                    sender=request.user,
                    sending_authority="الإدارة العامة للشؤون المالية والإدارية",
                    receiving_authority="الإدارة العامة للاعتماد والتراخيص",
                    status=SovereignTransaction.TransactionStatus.APPROVED,
                    action_reason=f"مرجع التوريد: {invoice.payment_reference}",
                    from_status='UNPAID',
                    application=app,
                    prefix='FIN',
                )
            except Exception:
                pass

            record_audit_log(
                user=request.user,
                action='INVOICE_PAID_CONFIRMED',
                target_model='Invoice',
                target_id=invoice.pk,
                details=f"تأكيد استلام وتوريد الرسوم للمطالبة ({invoice.invoice_number})",
                request=request
            )

            # Notify University President & Quality Officer that payment is confirmed
            if app:
                from apps.accreditation.phase1_views import get_university_decision_trio
                for recip in get_university_decision_trio(app):
                    send_notification(
                        user=recip,
                        title=f"تم تأكيد تسديد الرسوم المالية للطلب ({app.application_number})",
                        message=(
                            f"أكد مدير عام الشؤون المالية والإدارية استلام تسديد رسوم الاعتماد للمطالبة ({invoice.invoice_number}) "
                            f"بمبلغ ({invoice.total_amount:,.2f}). يمكن لمسؤول الجودة الآن استكمال وإرسال التقييم الذاتي والأدلة والشواهد."
                        ),
                        url=f"/accreditation/{app.pk}/self-study/",
                    )

        messages.success(request, "تم تأكيد السداد وإصدار سند الإبراء المالي الرسمي.")
        if request.POST.get('from_hub'):
            return redirect('/accreditation/dg-finance-hub/?section=2')
        return redirect('operations:invoice_detail', pk=invoice.pk)

    if request.method == 'POST' and 'reject_payment' in request.POST:
        if not is_dg_finance:
            return HttpResponseForbidden(
                "غير مصرح لك: مراجعة ورفض سندات السداد مخصص حصراً لمدير عام الشؤون المالية والإدارية."
            )

        public_reason = request.POST.get('rejection_reason', '').strip()
        internal_notes = request.POST.get('internal_notes', '').strip()

        with transaction.atomic():
            invoice.status = Invoice.PaymentStatus.UNPAID
            invoice.verified_by = request.user
            invoice.save()

            audit_details = f"رفض إشعار التوريد للمطالبة ({invoice.invoice_number}). سبب معلن: {public_reason}"
            if internal_notes:
                audit_details += f" | ملاحظات مالية داخلية سرية: {internal_notes}"

            record_audit_log(
                user=request.user,
                action='INVOICE_PAYMENT_REJECTED',
                target_model='Invoice',
                target_id=invoice.pk,
                details=audit_details,
                request=request
            )

            # Notify University President ONLY to re-upload valid proof
            from apps.accreditation.phase1_views import get_university_presidents_for_app
            if invoice.application:
                for pres in get_university_presidents_for_app(invoice.application):
                    send_notification(
                        user=pres,
                        title=f"ملاحظة مالية على إشعار تسديد الرسوم ({invoice.invoice_number})",
                        message=f"يرجى مراجعة إشعار تسديد الرسوم للمطالبة ({invoice.invoice_number}). السبب: {public_reason or 'بيانات السند غير مكتملة'}",
                        url=f"/operations/invoices/{invoice.pk}/",
                    )

        messages.warning(request, "تم تسجيل رفض إشعار التوريد وإخطار رئيس الجامعة باستدراك السند المطلوب.")
        return redirect('operations:invoice_detail', pk=invoice.pk)

    return render(request, 'operations/invoice_detail.html', {
        'invoice': invoice,
        'can_pay_fee': is_owner_president,
        'can_confirm_payment': is_dg_finance,
    })
