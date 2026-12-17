"""
IT Director Hub Views (بوابة مدير نظم المعلومات والتقنية — 5 أقسام)
====================================================================
غرفة العمليات التقنية المخصصة لمدير إدارة نظم المعلومات بالأمانة العامة (IT_DIRECTOR):
  1. القسم الأول: صحة البنية التقنية والتخزين وإعدادات النظام والهوية الرقمية (شعار المجلس)
  2. القسم الثاني: الحسابات والمستخدمين والأمن السيبراني (الطلبات المعلقة، الحسابات المقفلة، التوزيع)
  3. القسم الثالث: بوابة الرسائل النصية (SMS Gateway) ومراقبة الإشعارات والتذكيرات المجدولة
  4. القسم الرابع: تذاكر الدعم الفني للجامعات والمستخدمين (المعالجة والرد والإغلاق المباشر)
  5. القسم الخامس: سجلات التدقيق الأمني وسجل تدقيق الصلاحيات ومراقبة مسارات العمل
"""
import os
import platform
import sys

import django
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import (
    AuditLog,
    Notification,
    PermissionAuditRecord,
    ScheduledReminderLog,
    SMSLog,
    SystemBackupRecord,
    SystemConfiguration,
    User,
    record_audit_log,
    send_notification,
)
from apps.operations.models import SupportTicket


def _is_it_director_operator(user):
    """Strictly ONLY IT_DIRECTOR (or system superuser)."""
    return bool(
        user
        and user.is_authenticated
        and (user.role == User.Roles.IT_DIRECTOR or user.is_superuser)
    )


def _format_bytes(num_bytes):
    num_bytes = num_bytes or 0
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    if num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"


def _get_storage_snapshot():
    db_path = settings.DATABASES.get('default', {}).get('NAME', '')
    db_size_bytes = 0
    try:
        if db_path and os.path.isfile(str(db_path)):
            db_size_bytes = os.path.getsize(str(db_path))
    except OSError:
        db_size_bytes = 0

    media_root = getattr(settings, 'MEDIA_ROOT', '')
    media_size_bytes = 0
    media_files_count = 0
    try:
        if media_root and os.path.isdir(str(media_root)):
            for root, _dirs, files in os.walk(str(media_root)):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    try:
                        media_size_bytes += os.path.getsize(fpath)
                        media_files_count += 1
                    except OSError:
                        pass
    except OSError:
        pass

    return {
        'db_engine': settings.DATABASES.get('default', {}).get('ENGINE', '').split('.')[-1],
        'db_size_display': _format_bytes(db_size_bytes),
        'media_size_display': _format_bytes(media_size_bytes),
        'media_files_count': media_files_count,
    }


@login_required
def it_director_hub_dashboard(request):
    """
    بوابة مدير نظم المعلومات والتقنية (5 أقسام).
    محصورة حصراً بدور IT_DIRECTOR (أو مدير النظام).
    """
    if not _is_it_director_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير نظم المعلومات والتقنية (5 أقسام) مخصصة حصراً لمدير نظم المعلومات."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 5:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    sys_config = SystemConfiguration.get_solo()

    # Section 1: Infrastructure, DB Health, Storage & Official Branding
    db_healthy = True
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        db_healthy = False

    storage_stats = _get_storage_snapshot()
    recent_backups = list(SystemBackupRecord.objects.select_related('created_by').order_by('-created_at')[:6])
    latest_backup = recent_backups[0] if recent_backups else None

    # Section 2: Users, Pending Approvals, Lockouts & Role Distribution
    total_users = User.objects.count()
    active_users_count = User.objects.filter(is_active=True).count()
    pending_users = list(
        User.objects.filter(approval_status=User.ApprovalStatus.PENDING_APPROVAL)
        .select_related('institution')
        .order_by('-date_joined')[:25]
    )
    pending_users_count = User.objects.filter(approval_status=User.ApprovalStatus.PENDING_APPROVAL).count()
    locked_users = list(
        User.objects.filter(Q(is_locked=True) | Q(failed_login_attempts__gte=3))
        .select_related('institution')
        .order_by('-failed_login_attempts', '-date_joined')[:25]
    )
    locked_users_count = User.objects.filter(is_locked=True).count()
    unassigned_users_count = User.objects.filter(role=User.Roles.UNASSIGNED).count()

    role_labels = dict(User.Roles.choices)
    role_distribution = [
        {
            'role_code': row['role'],
            'role_label': role_labels.get(row['role'], row['role']),
            'total': row['total'],
        }
        for row in User.objects.values('role').annotate(total=Count('id')).order_by('-total')
    ]

    # Section 3: SMS Gateway, Notifications & Scheduled Reminders
    sms_total = SMSLog.objects.count()
    sms_failed_count = SMSLog.objects.filter(status=SMSLog.Status.FAILED).count()
    sms_sent_count = SMSLog.objects.filter(status__in=[SMSLog.Status.SENT, SMSLog.Status.DELIVERED]).count()
    recent_sms = list(SMSLog.objects.select_related('recipient').order_by('-created_at')[:25])

    total_notifications = Notification.objects.count()
    unread_notifications = Notification.objects.filter(is_read=False).count()
    recent_reminders = list(ScheduledReminderLog.objects.select_related('recipient').order_by('-sent_at')[:15])

    # Section 4: Technical Support Tickets
    open_tech_tickets_qs = SupportTicket.objects.filter(
        status__in=[SupportTicket.TicketStatus.OPEN, SupportTicket.TicketStatus.IN_PROGRESS]
    ).select_related('user', 'institution', 'responded_by')

    # Prioritize TECHNICAL category first, then most recent
    sec4_open_technical = list(
        open_tech_tickets_qs.filter(category=SupportTicket.TicketCategory.TECHNICAL).order_by('-created_at')
    )
    sec4_open_other = list(
        open_tech_tickets_qs.exclude(category=SupportTicket.TicketCategory.TECHNICAL).order_by('-created_at')[:15]
    )
    sec4_resolved_tickets = list(
        SupportTicket.objects.filter(
            status__in=[SupportTicket.TicketStatus.RESOLVED, SupportTicket.TicketStatus.CLOSED]
        )
        .select_related('user', 'institution', 'responded_by')
        .order_by('-resolved_at', '-created_at')[:20]
    )
    open_tech_count = len(sec4_open_technical)
    open_all_tickets_count = open_tech_tickets_qs.count()

    # Section 5: Security Audit Logs & Permission Audit Records
    audit_q = request.GET.get('audit_q', '').strip()
    audit_qs = AuditLog.objects.select_related('user').order_by('-created_at')
    if audit_q:
        audit_qs = audit_qs.filter(
            Q(action__icontains=audit_q)
            | Q(target_model__icontains=audit_q)
            | Q(details__icontains=audit_q)
            | Q(user__username__icontains=audit_q)
        )
    recent_audit_logs = list(audit_qs[:35])
    total_audit_logs = AuditLog.objects.count()
    recent_perm_audits = list(
        PermissionAuditRecord.objects.select_related('actor', 'target_user').order_by('-timestamp')[:20]
    )

    sections_meta = [
        {
            'num': 1,
            'title': '1. صحة النظام والتخزين والشعارات',
            'icon': 'fa-server',
            'badge': 0 if db_healthy else 1,
            'total': len(recent_backups),
        },
        {
            'num': 2,
            'title': '2. الحسابات والأمن السيبراني',
            'icon': 'fa-users-gear',
            'badge': pending_users_count + locked_users_count,
            'total': total_users,
        },
        {
            'num': 3,
            'title': '3. بوابة SMS والإشعارات والتذكيرات',
            'icon': 'fa-comment-sms',
            'badge': sms_failed_count,
            'total': sms_total,
        },
        {
            'num': 4,
            'title': '4. تذاكر الدعم الفني للنظام',
            'icon': 'fa-headset',
            'badge': open_tech_count,
            'total': open_all_tickets_count,
        },
        {
            'num': 5,
            'title': '5. سجلات التدقيق ومراقبة المسارات',
            'icon': 'fa-shield-halved',
            'badge': 0,
            'total': total_audit_logs,
        },
    ]

    total_attention = (
        pending_users_count
        + locked_users_count
        + sms_failed_count
        + open_tech_count
        + (0 if db_healthy else 1)
    )

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_attention': total_attention,
        # Section 1
        'sys_config': sys_config,
        'db_healthy': db_healthy,
        'storage_stats': storage_stats,
        'python_version': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        'django_version': django.get_version(),
        'os_platform': f"{platform.system()} {platform.release()}",
        'debug_mode': settings.DEBUG,
        'recent_backups': recent_backups,
        'latest_backup': latest_backup,
        # Section 2
        'total_users': total_users,
        'active_users_count': active_users_count,
        'pending_users': pending_users,
        'pending_users_count': pending_users_count,
        'locked_users': locked_users,
        'locked_users_count': locked_users_count,
        'unassigned_users_count': unassigned_users_count,
        'role_distribution': role_distribution,
        # Section 3
        'sms_total': sms_total,
        'sms_failed_count': sms_failed_count,
        'sms_sent_count': sms_sent_count,
        'recent_sms': recent_sms,
        'total_notifications': total_notifications,
        'unread_notifications': unread_notifications,
        'recent_reminders': recent_reminders,
        # Section 4
        'sec4_open_technical': sec4_open_technical,
        'sec4_open_other': sec4_open_other,
        'sec4_resolved_tickets': sec4_resolved_tickets,
        'open_tech_count': open_tech_count,
        'open_all_tickets_count': open_all_tickets_count,
        # Section 5
        'audit_q': audit_q,
        'recent_audit_logs': recent_audit_logs,
        'total_audit_logs': total_audit_logs,
        'recent_perm_audits': recent_perm_audits,
    }
    return render(request, 'dashboard/roles/it_director_hub.html', context)


@login_required
@require_POST
def it_director_respond_ticket(request, pk):
    """
    معالجة والرد على تذكرة دعم فني مباشرة من القسم الرابع في بوابة مدير نظم المعلومات.
    """
    if not _is_it_director_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك بمعالجة تذاكر الدعم الفني من بوابة مدير نظم المعلومات."
        )

    ticket = get_object_or_404(SupportTicket, pk=pk)
    response_notes = request.POST.get('response_notes', '').strip()
    new_status = request.POST.get('new_status', SupportTicket.TicketStatus.RESOLVED).strip()

    allowed_statuses = {
        SupportTicket.TicketStatus.IN_PROGRESS,
        SupportTicket.TicketStatus.RESOLVED,
        SupportTicket.TicketStatus.CLOSED,
    }
    if new_status not in allowed_statuses:
        new_status = SupportTicket.TicketStatus.RESOLVED

    if not response_notes:
        messages.error(request, "يرجى كتابة نص الرد الفني أو الإجراء المتخذ قبل الحفظ.")
        return redirect('/accounts/it-director-hub/?section=4')

    ticket.response_notes = response_notes
    ticket.status = new_status
    ticket.responded_by = request.user
    if new_status in (SupportTicket.TicketStatus.RESOLVED, SupportTicket.TicketStatus.CLOSED):
        ticket.resolved_at = timezone.now()
    ticket.save(update_fields=['response_notes', 'status', 'responded_by', 'resolved_at'])

    send_notification(
        user=ticket.user,
        title=f"رد الدعم الفني على التذكرة رقم {ticket.ticket_number}",
        message=(
            f"تم تحديث حالة تذكرتكم ({ticket.subject}) إلى «{ticket.get_status_display()}» "
            f"من قِبل إدارة نظم المعلومات: {response_notes[:220]}"
        ),
        url='/operations/support/',
    )
    record_audit_log(
        user=request.user,
        action='IT_SUPPORT_TICKET_RESPONDED',
        target_model='SupportTicket',
        target_id=ticket.pk,
        details=f"تمت معالجة التذكرة {ticket.ticket_number} -> {new_status}",
        request=request,
    )

    messages.success(
        request,
        f"تم حفظ الرد الفني وتحديث التذكرة ({ticket.ticket_number}) إلى «{ticket.get_status_display()}» وإشعار مقدم الطلب.",
    )
    return redirect('/accounts/it-director-hub/?section=4')
