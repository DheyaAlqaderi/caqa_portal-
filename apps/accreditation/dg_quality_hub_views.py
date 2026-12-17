"""
DG Quality & Qualification Hub Views (بوابة مدير عام ضمان الجودة والتأهيل — 5 أقسام)
======================================================================================
متناسقة بالكامل مع بوابة سكرتارية الأمانة العامة الموحدة (9 أقسام) وبوابة رئيس المجلس (القسم 5):
  1. القسم الأول: المراجعة الفنية لخطط التحسين المستمر وتقارير المتابعة السنوية والزيارات الاستطلاعية (إجازة ورفع لمجلس الإدارة القسم 5 أو إعادة للتعديل).
  2. القسم الثاني: إدارة برامج التدريب والتأهيل والورش واعتماد الحضور وإصدار شهادات المشاركة.
  3. القسم الثالث: المعايير الوطنية لضمان الجودة ورفع مسودات سياسات وأدلة الجودة (إلى السكرتارية القسم 7).
  4. القسم الرابع: معالجة استفسارات المعايير والدعم الفني وبلاغات الجودة (SupportTicket).
  5. القسم الخامس: أرشيف المراجعات الفنية وبرامج التأهيل ومؤشرات الأداء.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.phase1_views import _dedupe_users, get_university_decision_trio
from apps.accreditation.phase2_views import get_council_secretary_users
from apps.accreditation.secretariat_hub_views import _log_sec_action
from apps.standards.models import StandardVersion, StandardCategory, StandardIndicator, AccreditationTrackType
from apps.surveillance.models import (
    ContinuousImprovementPlan,
    AnnualMonitoringReport,
    SurveillanceVisit,
)
from apps.operations.models import TrainingProgram, TrainingParticipant, SupportTicket
from apps.decisions.models import CouncilPolicy


def _is_dg_quality_operator(user):
    """Strictly ONLY DG_QUALITY (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.DG_QUALITY or user.is_superuser
        )
    )


def _get_council_leadership_for_surveillance():
    return _dedupe_users(
        User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.COUNCIL_SECRETARY,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


@login_required
def dg_quality_hub_dashboard(request):
    """
    بوابة مدير عام ضمان الجودة والتأهيل (5 أقسام).
    محصورة حصراً بدور DG_QUALITY (أو مدير النظام).
    """
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير عام ضمان الجودة والتأهيل (5 أقسام) مخصصة حصراً لمدير عام ضمان الجودة والتأهيل."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 5:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # 1. القسم الأول: المراجعة الفنية لخطط التحسين وتقارير المتابعة السنوية
    cip_qs = ContinuousImprovementPlan.objects.select_related(
        'decision__application__institution',
        'decision__application__program',
        'reviewed_by',
        'decided_by',
    ).prefetch_related('action_items').order_by('-submission_date', '-id')

    sec1_pending_cips = list(cip_qs.filter(
        status__in=[
            ContinuousImprovementPlan.PlanStatus.SUBMITTED,
            ContinuousImprovementPlan.PlanStatus.UNDER_REVIEW,
            ContinuousImprovementPlan.PlanStatus.RESUBMITTED,
        ]
    ))

    amr_qs = AnnualMonitoringReport.objects.select_related(
        'decision__application__institution',
        'decision__application__program',
        'reviewed_by',
    ).order_by('-submission_date', '-id')

    sec1_pending_amrs = list(amr_qs.filter(
        review_status__in=[
            AnnualMonitoringReport.ReviewStatus.SUBMITTED,
            AnnualMonitoringReport.ReviewStatus.UNDER_REVIEW,
            AnnualMonitoringReport.ReviewStatus.RESUBMITTED,
        ]
    ))
    sec1_visits = SurveillanceVisit.objects.select_related(
        'decision__application__institution'
    ).order_by('-visit_date')[:15]

    # XC-2: Surface active Phase 10 6-Stage Improvement Cycles directly inside DG Quality Hub Section 1
    from apps.surveillance.models import ImprovementSurveillanceCycle
    sec1_cycles_6stage = list(
        ImprovementSurveillanceCycle.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
        ).order_by('-updated_at')[:30]
    )

    # 2. القسم الثاني: برامج التدريب والتأهيل والمشاركون
    sec2_programs = TrainingProgram.objects.annotate(
        participants_count=Count('participants')
    ).prefetch_related('participants__user').order_by('-start_date')[:25]
    sec2_pending_certs_count = TrainingParticipant.objects.filter(certificate_issued=False).count()

    # 3. القسم الثالث: المعايير الوطنية + معايير جاهزية الافتتاح (49 مؤشراً) ومسودات سياسات الجودة
    from apps.institutions.models import OpeningReadinessStandard, OpeningReadinessIndicator
    sec3_versions = list(
        StandardVersion.objects.annotate(
            categories_count=Count('categories', distinct=True),
        ).prefetch_related('categories').order_by('-id')
    )
    unbalanced_versions_count = sum(1 for v in sec3_versions if not v.is_weight_balanced)
    sec3_total_categories = StandardCategory.objects.count()
    sec3_total_indicators = StandardIndicator.objects.count()
    sec3_opening_standards = list(
        OpeningReadinessStandard.objects.annotate(
            indicators_count=Count('indicators', distinct=True)
        ).order_by('order', 'code')
    )
    sec3_opening_indicators_total = OpeningReadinessIndicator.objects.count()
    sec3_opening_general_count = OpeningReadinessIndicator.objects.filter(academic_sector='GENERAL').count()
    sec3_opening_sector_count = sec3_opening_indicators_total - sec3_opening_general_count

    sec3_quality_policies = CouncilPolicy.objects.filter(
        Q(proposed_by=request.user) | Q(policy_type__in=[
            CouncilPolicy.PolicyType.NATIONAL_QUALITY_POLICY,
            CouncilPolicy.PolicyType.ACCREDITATION_STANDARDS,
        ])
    ).order_by('-updated_at')[:20]

    # 4. القسم الرابع: استفسارات المعايير وبلاغات الجودة والدعم الفني
    tickets_qs = SupportTicket.objects.filter(
        category__in=[
            SupportTicket.TicketCategory.STANDARDS,
            SupportTicket.TicketCategory.PROCEDURAL,
            SupportTicket.TicketCategory.QUALITY_COMPLAINT,
        ]
    ).select_related('institution', 'user', 'responded_by').order_by('-created_at')
    sec4_open_tickets = list(tickets_qs.filter(
        status__in=[SupportTicket.TicketStatus.OPEN, SupportTicket.TicketStatus.IN_PROGRESS]
    )[:30])
    sec4_resolved_tickets = list(tickets_qs.filter(
        status__in=[SupportTicket.TicketStatus.RESOLVED, SupportTicket.TicketStatus.CLOSED]
    )[:15])

    # 5. القسم الخامس: الأرشيف ومؤشرات الأداء
    sec5_reviewed_cips = list(cip_qs.filter(
        status__in=[
            ContinuousImprovementPlan.PlanStatus.TECHNICALLY_REVIEWED,
            ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL,
            ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
            ContinuousImprovementPlan.PlanStatus.FOLLOWUP_REQUIRED,
            ContinuousImprovementPlan.PlanStatus.COMPLETED,
        ]
    )[:30])
    sec5_reviewed_amrs = list(amr_qs.filter(
        review_status__in=[
            AnnualMonitoringReport.ReviewStatus.TECHNICALLY_ACCEPTED,
            AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL,
            AnnualMonitoringReport.ReviewStatus.SATISFACTORY,
            AnnualMonitoringReport.ReviewStatus.TRIGGER_SITE_AUDIT,
            AnnualMonitoringReport.ReviewStatus.ACTION_REQUIRED,
        ]
    )[:30])

    sec1_badge = len(sec1_pending_cips) + len(sec1_pending_amrs)
    sec2_badge = sec2_pending_certs_count
    sec4_badge = len(sec4_open_tickets)

    sections_meta = [
        {'num': 1, 'title': '1. خطط التحسين وتقارير المتابعة السنوية', 'icon': 'fa-chart-line', 'badge': sec1_badge, 'total': cip_qs.count() + amr_qs.count()},
        {'num': 2, 'title': '2. برامج التدريب والتأهيل وشهادات المشاركة', 'icon': 'fa-chalkboard-user', 'badge': sec2_badge, 'total': TrainingProgram.objects.count()},
        {'num': 3, 'title': '3. المعايير الوطنية ومعايير الافتتاح والسياسات', 'icon': 'fa-book-bookmark', 'badge': unbalanced_versions_count, 'total': sec3_total_indicators + sec3_opening_indicators_total},
        {'num': 4, 'title': '4. استفسارات المعايير وبلاغات الجودة', 'icon': 'fa-headset', 'badge': sec4_badge, 'total': tickets_qs.count()},
        {'num': 5, 'title': '5. سجل المراجعات الفنية وأرشيف التأهيل', 'icon': 'fa-box-archive', 'badge': 0, 'total': len(sec5_reviewed_cips) + len(sec5_reviewed_amrs)},
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge + sec4_badge,
        'sec1_pending_cips': sec1_pending_cips,
        'sec1_pending_amrs': sec1_pending_amrs,
        'sec1_visits': sec1_visits,
        'sec1_cycles_6stage': sec1_cycles_6stage,
        'sec2_programs': sec2_programs,
        'track_choices': AccreditationTrackType.choices,
        'sec3_versions': sec3_versions,
        'unbalanced_versions_count': unbalanced_versions_count,
        'sec3_total_categories': sec3_total_categories,
        'sec3_total_indicators': sec3_total_indicators,
        'sec3_opening_standards': sec3_opening_standards,
        'sec3_opening_indicators_total': sec3_opening_indicators_total,
        'sec3_opening_general_count': sec3_opening_general_count,
        'sec3_opening_sector_count': sec3_opening_sector_count,
        'sec3_quality_policies': sec3_quality_policies,
        'audience_choices': CouncilPolicy.TargetAudience.choices,
        'sec4_open_tickets': sec4_open_tickets,
        'sec4_resolved_tickets': sec4_resolved_tickets,
        'sec5_reviewed_cips': sec5_reviewed_cips,
        'sec5_reviewed_amrs': sec5_reviewed_amrs,
        'total_certified_trainees': TrainingParticipant.objects.filter(certificate_issued=True).count(),
        'now_date': timezone.now().date(),
    }
    return render(request, 'dashboard/roles/dg_quality_hub.html', context)


@login_required
def dg_quality_review_cip(request, plan_pk):
    """
    القسم 1 (مدير عام ضمان الجودة والتأهيل فقط):
    المراجعة الفنية لخطة التحسين المستمر:
      - REFER_COUNCIL: إجازة فنية ورفعها إلى مجلس الإدارة (القسم 5 ببوابة رئيس المجلس) مع إشعار القيادة والسكرتارية.
      - NEEDS_REVISION: إعادة الخطة إلى الجامعة لاستكمال الشواهد أو التعديل.
    """
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: المراجعة الفنية لخطط التحسين المستمر مخصصة لمدير عام ضمان الجودة والتأهيل.")

    plan = get_object_or_404(
        ContinuousImprovementPlan.objects.select_related('decision__application__institution'),
        pk=plan_pk,
    )
    if plan.status in [
        ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
        ContinuousImprovementPlan.PlanStatus.COMPLETED,
    ]:
        return HttpResponseForbidden("خطة التحسين معتمدة من مجلس الإدارة أو مكتملة نهائياً ولا يمكن إعادة تعديلها.")
    app = plan.decision.application

    if request.method == 'POST':
        decision_code = request.POST.get('review_decision', 'REFER_COUNCIL').strip()
        notes = request.POST.get('review_notes', '').strip()

        with transaction.atomic():
            plan.reviewed_by = request.user
            plan.reviewed_at = timezone.now()
            plan.secretariat_review_notes = notes or plan.secretariat_review_notes

            if decision_code == 'NEEDS_REVISION':
                plan.status = ContinuousImprovementPlan.PlanStatus.NEEDS_REVISION
                plan.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'secretariat_review_notes'])
                action_label = "إعادة للتعديل واستكمال الشواهد"
                for u in _dedupe_users(get_university_decision_trio(app) + get_council_secretary_users()):
                    send_notification(
                        user=u,
                        title=f"ملاحظات فنية على خطة التحسين المستمر ({app.institution.name})",
                        message=f"أعاد مدير عام ضمان الجودة والتأهيل خطة التحسين ({plan.plan_title}) لاستكمال الملاحظات: {notes or 'استيفاء الإجراءات والشواهد'}.",
                        url=f"/surveillance/manage/{plan.decision.pk}/",
                    )
            else:
                plan.status = ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL
                plan.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'secretariat_review_notes'])
                action_label = "إجازة فنية ورفع لمجلس الإدارة (القسم 5)"
                for leader in _get_council_leadership_for_surveillance():
                    url = (
                        "/decisions/chairman-hub/?section=5" if leader.role == User.Roles.COUNCIL_CHAIRMAN
                        else "/accreditation/secgen-hub/?section=3" if leader.role == User.Roles.COUNCIL_SECRETARY_GENERAL
                        else "/accreditation/secretariat-hub/?section=2"
                    )
                    send_notification(
                        user=leader,
                        title=f"رفع خطة تحسين مستمر مجازة فنياً للقرار ({app.institution.name})",
                        message=f"أجاز مدير عام ضمان الجودة والتأهيل خطة التحسين ({plan.plan_title}) للطلب ({app.application_number}) ورفعها لإصدار قرار المجلس. {notes}",
                        url=url,
                    )

            _log_sec_action(
                section_number=2,
                action_code='DG_QUALITY_CIP_REVIEWED',
                title=f"مراجعة ضمان الجودة لخطة التحسين ({plan.plan_title}): {action_label}",
                actor=request.user,
                application=app,
                target_role=User.Roles.COUNCIL_CHAIRMAN if decision_code != 'NEEDS_REVISION' else 'UNIVERSITY',
                notes=notes,
            )
            record_audit_log(
                user=request.user,
                action='DG_QUALITY_CIP_REVIEW',
                target_model='ContinuousImprovementPlan',
                target_id=plan.pk,
                details=f"مراجعة خطة التحسين ({plan.plan_title}) لـ ({app.institution.name}): {action_label}. {notes}",
                request=request,
            )

        messages.success(request, f"تم توثيق نتيجة المراجعة الفنية لخطة التحسين ({plan.plan_title}): {action_label}.")

    return redirect('/accreditation/dg-quality-hub/?section=1')


@login_required
def dg_quality_review_amr(request, report_pk):
    """
    القسم 1 (مدير عام ضمان الجودة والتأهيل فقط):
    المراجعة الفنية لتقرير المتابعة السنوي (قبول فني ورفع لمجلس الإدارة أو إعادة للتصحيح).
    """
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: المراجعة الفنية لتقارير المتابعة السنوية مخصصة لمدير عام ضمان الجودة والتأهيل.")

    report = get_object_or_404(
        AnnualMonitoringReport.objects.select_related('decision__application__institution'),
        pk=report_pk,
    )
    if report.status in [
        AnnualMonitoringReport.ReportStatus.SATISFACTORY,
        AnnualMonitoringReport.ReportStatus.NON_COMPLIANT,
    ]:
        return HttpResponseForbidden("تقرير المتابعة السنوي تم البت فيه نهائياً ولا يمكن إعادة تعديله.")
    app = report.decision.application

    if request.method == 'POST':
        decision_code = request.POST.get('review_decision', 'REFER_COUNCIL').strip()
        notes = request.POST.get('review_notes', '').strip()

        with transaction.atomic():
            report.reviewed_by = request.user
            report.reviewed_at = timezone.now()
            report.secretariat_review_comments = notes or report.secretariat_review_comments

            if decision_code == 'NEEDS_CORRECTION':
                report.review_status = AnnualMonitoringReport.ReviewStatus.NEEDS_CORRECTION
                report.save(update_fields=['review_status', 'reviewed_by', 'reviewed_at', 'secretariat_review_comments'])
                action_label = "إعادة للتعديل والتوضيح"
                for u in _dedupe_users(get_university_decision_trio(app) + get_council_secretary_users()):
                    send_notification(
                        user=u,
                        title=f"ملاحظات فنية على تقرير المتابعة السنوي ({report.reporting_period})",
                        message=f"أعاد مدير عام ضمان الجودة والتأهيل تقرير المتابعة السنوي (السنة {report.year_number}) للتوضيح: {notes or 'استكمال الشواهد'}.",
                        url=f"/surveillance/manage/{report.decision.pk}/",
                    )
            else:
                report.review_status = AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL
                report.save(update_fields=['review_status', 'reviewed_by', 'reviewed_at', 'secretariat_review_comments'])
                action_label = "قبول فني ورفع لمجلس الإدارة (القسم 5)"
                for leader in _get_council_leadership_for_surveillance():
                    url = (
                        "/decisions/chairman-hub/?section=5" if leader.role == User.Roles.COUNCIL_CHAIRMAN
                        else "/accreditation/secgen-hub/?section=3" if leader.role == User.Roles.COUNCIL_SECRETARY_GENERAL
                        else "/accreditation/secretariat-hub/?section=2"
                    )
                    send_notification(
                        user=leader,
                        title=f"رفع تقرير متابعة سنوي مجاز فنياً للقرار ({app.institution.name})",
                        message=f"أجاز مدير عام ضمان الجودة والتأهيل تقرير المتابعة السنوي ({report.reporting_period}) لـ ({app.institution.name}) ورفعه لإصدار قرار المجلس. {notes}",
                        url=url,
                    )

            record_audit_log(
                user=request.user,
                action='DG_QUALITY_AMR_REVIEW',
                target_model='AnnualMonitoringReport',
                target_id=report.pk,
                details=f"مراجعة تقرير المتابعة السنوي ({report.reporting_period}) لـ ({app.institution.name}): {action_label}. {notes}",
                request=request,
            )

        messages.success(request, f"تم توثيق المراجعة الفنية لتقرير المتابعة السنوي ({report.reporting_period}): {action_label}.")

    return redirect('/accreditation/dg-quality-hub/?section=1')


@login_required
def dg_quality_create_training(request):
    """القسم 2: إنشاء برنامج تدريبي أو ورشة تأهيل جديدة مباشرة من بوابة ضمان الجودة والتأهيل."""
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إنشاء برامج التدريب والتأهيل مخصص لمدير عام ضمان الجودة والتأهيل.")

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        trainer_name = request.POST.get('trainer_name', '').strip()
        start_date = request.POST.get('start_date', '').strip() or str(timezone.now().date())
        end_date = request.POST.get('end_date', '').strip() or start_date
        location_or_online = request.POST.get('location_or_online', '').strip() or 'مقر المجلس - قاعة التدريب'
        target_audience = request.POST.get('target_audience', '').strip() or 'عمداء ومسؤولو ضمان الجودة والمقيمون'
        track = request.POST.get('track', '').strip() or None
        materials_url = request.POST.get('materials_url', '').strip()

        if not title or not trainer_name:
            messages.error(request, "يرجى إدخال عنوان البرنامج التدريبي واسم المدرب.")
            return redirect('/accreditation/dg-quality-hub/?section=2')

        prog = TrainingProgram.objects.create(
            title=title,
            trainer_name=trainer_name,
            start_date=start_date,
            end_date=end_date,
            location_or_online=location_or_online,
            target_audience=target_audience,
            track=track,
            materials_url=materials_url,
            is_active=True,
        )
        record_audit_log(
            user=request.user,
            action='TRAINING_PROGRAM_CREATED',
            target_model='TrainingProgram',
            target_id=prog.pk,
            details=f"إنشاء برنامج تدريبي/تأهيلي جديد: ({prog.title}) للمدرب ({prog.trainer_name}).",
            request=request,
        )
        messages.success(request, f"تم إنشاء ونشر البرنامج التدريبي ({prog.title}) بنجاح.")

    return redirect('/accreditation/dg-quality-hub/?section=2')


@login_required
def dg_quality_issue_training_cert(request, participant_pk):
    """القسم 2: اعتماد حضور متدرب وإصدار شهادة مشاركة رسمية مع إشعاره."""
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: إصدار شهادات المشاركة التدريبية مخصص لمدير عام ضمان الجودة والتأهيل.")

    participant = get_object_or_404(
        TrainingParticipant.objects.select_related('program', 'user'),
        pk=participant_pk,
    )
    if request.method == 'POST':
        rate_str = request.POST.get('attendance_rate', '100').strip()
        try:
            rate = max(0, min(100, int(rate_str)))
        except ValueError:
            rate = 100

        participant.attendance_rate = rate
        participant.certificate_issued = True
        participant.save(update_fields=['attendance_rate', 'certificate_issued'])

        send_notification(
            user=participant.user,
            title=f"صدور شهادة المشاركة التدريبية: {participant.program.title}",
            message=f"اعتمد مدير عام ضمان الجودة والتأهيل حضورك بنسبة ({rate}%) وأصدر شهادة مشاركتك الرسمية في البرنامج التدريبي ({participant.program.title}).",
            url="/operations/training/",
        )
        record_audit_log(
            user=request.user,
            action='TRAINING_CERTIFICATE_ISSUED',
            target_model='TrainingParticipant',
            target_id=participant.pk,
            details=f"إصدار شهادة مشاركة للمتدرب ({participant.user.username}) في ({participant.program.title}) بنسبة حضور {rate}%.",
            request=request,
        )
        messages.success(request, f"تم اعتماد الحضور وإصدار شهادة المشاركة لـ ({participant.user.get_full_name() or participant.user.username}).")

    return redirect('/accreditation/dg-quality-hub/?section=2')


@login_required
def dg_quality_reply_ticket(request, ticket_pk):
    """القسم 4: الرد على استفسارات المعايير وبلاغات الجودة وإغلاقها مع إشعار المقدم."""
    if not _is_dg_quality_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: الرد على استفسارات المعايير وبلاغات الجودة مخصص لمدير عام ضمان الجودة والتأهيل.")

    ticket = get_object_or_404(SupportTicket.objects.select_related('user', 'institution'), pk=ticket_pk)
    allowed_quality_categories = {
        SupportTicket.TicketCategory.STANDARDS,
        SupportTicket.TicketCategory.PROCEDURAL,
        SupportTicket.TicketCategory.QUALITY_COMPLAINT,
    }
    if ticket.category not in allowed_quality_categories and not request.user.is_superuser:
        return HttpResponseForbidden("هذه التذكرة خارج نطاق إدارة ضمان الجودة والتأهيل (تتبع الدعم التقني أو المالي).")

    if request.method == 'POST':
        reply_text = request.POST.get('response_notes', '').strip()
        new_status = request.POST.get('status', SupportTicket.TicketStatus.RESOLVED).strip()
        if new_status not in dict(SupportTicket.TicketStatus.choices):
            new_status = SupportTicket.TicketStatus.RESOLVED

        if not reply_text:
            messages.error(request, "يرجى كتابة الرد الفني على الاستفسار أو البلاغ.")
            return redirect('/accreditation/dg-quality-hub/?section=4')

        ticket.response_notes = reply_text
        ticket.status = new_status
        ticket.responded_by = request.user
        if new_status in [SupportTicket.TicketStatus.RESOLVED, SupportTicket.TicketStatus.CLOSED]:
            ticket.resolved_at = timezone.now()
        ticket.save()

        send_notification(
            user=ticket.user,
            title=f"رد إدارة ضمان الجودة والتأهيل على التذكرة ({ticket.ticket_number})",
            message=f"تمت الإجابة على استفسارك ({ticket.subject}): {reply_text[:200]}",
            url="/operations/support/",
        )
        record_audit_log(
            user=request.user,
            action='QUALITY_TICKET_RESOLVED',
            target_model='SupportTicket',
            target_id=ticket.pk,
            details=f"الرد على تذكرة الجودة ({ticket.ticket_number}) وتحديث حالتها إلى ({ticket.get_status_display()}).",
            request=request,
        )
        messages.success(request, f"تم تسجيل الرد الفني وتحديث حالة التذكرة ({ticket.ticket_number}) بنجاح.")

    return redirect('/accreditation/dg-quality-hub/?section=4')
