"""
DG Finance & Administration Hub Views (بوابة مدير عام الشؤون المالية والإدارية — 4 أقسام)
=========================================================================================
متناسقة بالكامل مع القسم الثامن (إدارة التكليفات المالية والإخلاءات) بسكرتارية الأمانة العامة:
  1. القسم الأول: طلبات تحديد التكلفة المالية (واردة من القسم 8 بالسكرتارية -> تعود بالتكلفة والفاتورة للقسم 8).
  2. القسم الثاني: مراجعة السداد البنكي واعتماد الإخلاءات المالية (اعتماد «تم التسديد واعتماده» -> يظهر فوراً بالقسم 8 بالسكرتارية).
  3. القسم الثالث: لوائح الرسوم والمطالبات المالية وإحصائيات التحصيل.
  4. القسم الرابع: سجل الإخلاءات المالية المعتمدة والأرشيف الرقابي.
"""
from decimal import Decimal, InvalidOperation
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Sum, Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log
from apps.operations.models import Invoice, FeeSchedule
from apps.standards.models import AccreditationTrackType
from .models import (
    ApplicationStatus,
    SecretariatHubState,
    SecretariatActionLog,
)
from .secretariat_hub_views import _sync_legacy_applications_into_hub


def _is_dg_finance_operator(user):
    """Strictly ONLY DG_FINANCE_ADMIN (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.DG_FINANCE_ADMIN or user.is_superuser
        )
    )


@login_required
def dg_finance_hub_dashboard(request):
    """
    غرفة عمليات وبوابة مدير عام الشؤون المالية والإدارية (4 أقسام).
    محصورة حصراً بدور DG_FINANCE_ADMIN (أو مدير النظام).
    """
    if not _is_dg_finance_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير عام الشؤون المالية والإدارية (4 أقسام) مخصصة حصراً لمدير عام الشؤون المالية والإدارية."
        )

    _sync_legacy_applications_into_hub()

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    base_hub_qs = SecretariatHubState.objects.select_related(
        'application__institution',
        'application__college',
        'application__program__college',
        'application__finance_estimated_by',
        'clearance_confirmed_by',
    ).prefetch_related('application__invoices')

    # 1. القسم الأول: طلبات تحديد التكلفة المالية (وارد من القسم 8 بالسكرتارية)
    sec1_pending_cost = base_hub_qs.filter(
        Q(finance_status=SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE) |
        Q(application__status=ApplicationStatus.PENDING_FINANCE_ESTIMATION)
    ).order_by('-sent_to_finance_at', '-updated_at')

    sec1_recent_costed = base_hub_qs.filter(
        finance_status__in=[
            SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE,
            SecretariatHubState.FinanceStatus.SENT_COST_TO_UNI,
            SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE,
            SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED,
        ]
    ).order_by('-cost_received_at', '-updated_at')[:25]

    # 2. القسم الثاني: مراجعة السداد البنكي واعتماد الإخلاءات المالية
    sec2_pending_verification = Invoice.objects.filter(
        status=Invoice.PaymentStatus.UNPAID
    ).filter(
        Q(application__secretariat_hub__finance_status=SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE) |
        ~Q(payment_reference='')
    ).select_related('application__institution', 'application__program', 'fee_schedule').order_by('-issued_at')

    sec2_awaiting_uni_payment = Invoice.objects.filter(
        status=Invoice.PaymentStatus.UNPAID,
        payment_reference='',
    ).select_related('application__institution', 'fee_schedule').order_by('-issued_at')[:25]

    # 3. القسم الثالث: لوائح الرسوم والمطالبات المالية
    fee_schedules = FeeSchedule.objects.all().order_by('-is_active', 'track', 'service_name')
    status_filter = request.GET.get('status', '').strip()
    all_invoices = Invoice.objects.select_related('application__institution', 'fee_schedule', 'verified_by').order_by('-issued_at')
    if status_filter:
        all_invoices = all_invoices.filter(status=status_filter)

    total_collected = Invoice.objects.filter(status=Invoice.PaymentStatus.PAID).aggregate(s=Sum('total_amount'))['s'] or Decimal('0.00')
    total_unpaid = Invoice.objects.filter(status=Invoice.PaymentStatus.UNPAID).aggregate(s=Sum('total_amount'))['s'] or Decimal('0.00')

    # 4. القسم الرابع: سجل الإخلاءات المالية المعتمدة والأرشيف
    sec4_cleared_hubs = base_hub_qs.filter(
        finance_status=SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED
    ).order_by('-clearance_confirmed_at', '-updated_at')[:50]

    sec4_paid_invoices = Invoice.objects.filter(
        status=Invoice.PaymentStatus.PAID
    ).select_related('application__institution', 'verified_by').order_by('-paid_at', '-issued_at')[:40]

    finance_logs = SecretariatActionLog.objects.filter(
        Q(section_number=8) |
        Q(target_role=User.Roles.DG_FINANCE_ADMIN) |
        Q(actor__role=User.Roles.DG_FINANCE_ADMIN)
    ).select_related('actor', 'application__institution').order_by('-created_at')[:35]

    # رسوم طلبات الافتتاح وسندات رسوم التظلمات والطعون
    from apps.institutions.models import OpeningRequest
    from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal

    sec1_opening_fees_pending = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_3_FEES_PENDING
    ).select_related('institution', 'target_college').order_by('-updated_at')

    sec2_opening_fee_verify = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_3_FEE_VERIFICATION,
        fee_verified=False,
    ).select_related('institution', 'target_college').order_by('-fee_paid_at', '-updated_at')

    sec2_grievance_fees = RegistryGrievanceAppeal.objects.exclude(
        status=RegistryGrievanceAppeal.AppealStatus.DRAFT
    ).filter(
        finance_clearance_status=RegistryGrievanceAppeal.FinanceClearanceStatus.PENDING
    ).select_related('institution', 'decision__application', 'fee_schedule').order_by('-submission_date')[:25]

    sec2_grievance_cleared = RegistryGrievanceAppeal.objects.filter(
        finance_clearance_status=RegistryGrievanceAppeal.FinanceClearanceStatus.CLEARED
    ).select_related('institution', 'finance_cleared_by').order_by('-finance_cleared_at')[:20]

    # توجيهات إرجاع رسوم التظلم لرؤساء الجامعات (عند صحة التظلم)
    sec2_grievance_refunds_pending = RegistryGrievanceAppeal.objects.filter(
        refund_status=RegistryGrievanceAppeal.RefundStatus.PENDING_REFUND
    ).select_related('institution', 'submitted_by', 'decision__application').order_by('-refund_ordered_at', '-updated_at')

    sec2_grievance_refunds_done = RegistryGrievanceAppeal.objects.filter(
        refund_status=RegistryGrievanceAppeal.RefundStatus.REFUNDED
    ).select_related('institution', 'refund_processed_by').order_by('-refund_processed_at')[:20]

    sec1_badge = sec1_pending_cost.count() + sec1_opening_fees_pending.count()
    sec2_badge = (
        sec2_pending_verification.count()
        + sec2_opening_fee_verify.count()
        + sec2_grievance_fees.count()
        + sec2_grievance_refunds_pending.count()
    )

    sections_meta = [
        {
            'num': 1,
            'title': '1. تحديد التكلفة المالية ورسوم الافتتاح',
            'icon': 'fa-calculator',
            'badge': sec1_badge,
            'total': sec1_badge + sec1_recent_costed.count(),
        },
        {
            'num': 2,
            'title': '2. مراجعة السداد والإخلاءات ورسوم التظلمات',
            'icon': 'fa-money-check-dollar',
            'badge': sec2_badge,
            'total': sec2_badge + sec2_awaiting_uni_payment.count() + sec2_grievance_fees.count(),
        },
        {
            'num': 3,
            'title': '3. لوائح الرسوم والمطالبات المالية',
            'icon': 'fa-file-invoice-dollar',
            'badge': 0,
            'total': all_invoices.count(),
        },
        {
            'num': 4,
            'title': '4. سجل الإخلاءات المالية المعتمدة',
            'icon': 'fa-shield-check',
            'badge': 0,
            'total': sec4_cleared_hubs.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge,
        'sec1_pending_cost': sec1_pending_cost,
        'sec1_recent_costed': sec1_recent_costed,
        'sec1_opening_fees_pending': sec1_opening_fees_pending,
        'sec2_pending_verification': sec2_pending_verification,
        'sec2_opening_fee_verify': sec2_opening_fee_verify,
        'sec2_grievance_fees': sec2_grievance_fees,
        'sec2_grievance_cleared': sec2_grievance_cleared,
        'sec2_grievance_refunds_pending': sec2_grievance_refunds_pending,
        'sec2_grievance_refunds_done': sec2_grievance_refunds_done,
        'sec2_awaiting_uni_payment': sec2_awaiting_uni_payment,
        'fee_schedules': fee_schedules,
        'all_invoices': all_invoices[:60],
        'status_filter': status_filter,
        'invoice_statuses': Invoice.PaymentStatus.choices,
        'track_choices': AccreditationTrackType.choices,
        'total_collected': total_collected,
        'total_unpaid': total_unpaid,
        'sec4_cleared_hubs': sec4_cleared_hubs,
        'sec4_paid_invoices': sec4_paid_invoices,
        'finance_logs': finance_logs,
    }
    return render(request, 'dashboard/roles/dg_finance_hub.html', context)


@login_required
def dg_finance_create_fee_schedule(request):
    """القسم 3: إضافة بند/لائحة رسوم معتمدة جديدة (حصراً لمدير عام الشؤون المالية والإدارية)."""
    if not _is_dg_finance_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إدارة لوائح الرسوم مخصصة حصراً لمدير عام الشؤون المالية والإدارية.")

    if request.method == 'POST':
        service_name = request.POST.get('service_name', '').strip()
        track = request.POST.get('track', AccreditationTrackType.PROGRAMMATIC).strip()
        regulatory_reference = request.POST.get('regulatory_reference', '').strip() or 'لائحة الرسوم الوزارية المعتمدة'
        amount_str = request.POST.get('amount_yer', '').strip()
        notes = request.POST.get('notes', '').strip()

        if not service_name or not amount_str:
            messages.error(request, "يرجى إدخال اسم الخدمة ومبلغ الرسم القانوني.")
            return redirect('/accreditation/dg-finance-hub/?section=3')

        try:
            amount_val = Decimal(amount_str)
            if amount_val <= 0:
                raise InvalidOperation()
        except (InvalidOperation, ValueError):
            messages.error(request, "يرجى إدخال مبلغ رسم مالي صحيح أكبر من الصفر.")
            return redirect('/accreditation/dg-finance-hub/?section=3')

        fee = FeeSchedule.objects.create(
            service_name=service_name,
            track=track,
            regulatory_reference=regulatory_reference,
            amount_yer=amount_val,
            notes=notes,
            is_active=True,
        )
        record_audit_log(
            user=request.user,
            action='FEE_SCHEDULE_CREATED',
            target_model='FeeSchedule',
            target_id=fee.pk,
            details=f"إضافة لائحة رسوم جديدة ({fee.service_name}) بمبلغ ({fee.amount_yer:,.2f} YER).",
            request=request,
        )
        messages.success(request, f"تمت إضافة لائحة الرسوم ({fee.service_name}) بمبلغ ({fee.amount_yer:,.2f} ريال) بنجاح.")

    return redirect('/accreditation/dg-finance-hub/?section=3')


@login_required
def dg_finance_clear_grievance_fee(request, grievance_pk):
    """القسم 2: فحص سند رسوم التظلم وإصدار سند الإخلاء المالي للتظلم (حصراً لمدير عام الشؤون المالية)."""
    if not _is_dg_finance_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار سند الإخلاء المالي للتظلمات مخصص حصراً لمدير عام الشؤون المالية.")

    if request.method == 'POST':
        from django.shortcuts import get_object_or_404
        from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal
        from apps.grievances.services import issue_grievance_financial_clearance

        grievance = get_object_or_404(
            RegistryGrievanceAppeal.objects.select_related('institution'),
            pk=grievance_pk,
        )
        action = request.POST.get('clearance_action', 'APPROVE').strip()
        clearance_number = request.POST.get('finance_clearance_number', '').strip()
        notes = request.POST.get('finance_clearance_notes', '').strip()
        approved = (action != 'REJECT')

        try:
            issue_grievance_financial_clearance(
                grievance=grievance,
                finance_user=request.user,
                clearance_number=clearance_number,
                notes=notes,
                approved=approved,
            )
            if approved:
                messages.success(
                    request,
                    f"تم اعتماد وإصدار سند الإخلاء المالي للتظلم ({grievance.grievance_number}) برقم ({grievance.finance_clearance_number}).",
                )
            else:
                messages.warning(
                    request,
                    f"تم تسجيل ملاحظات مالية على سند رسوم التظلم ({grievance.grievance_number}) وإشعار الجامعة.",
                )
        except (PermissionError, ValueError) as exc:
            messages.error(request, str(exc))

    return redirect('/accreditation/dg-finance-hub/?section=2')
