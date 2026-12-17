"""
Phase 3: Executive Action Views for MoHESR <-> CAQA Interoperability
====================================================================
Strict RBAC POST endpoints powering Minister Hub & MOHE Stakeholders Hub:
  1. minister_act_joint_order       — MINISTER / ADMIN approves & refers to Admissions, executes directly, or rejects a JointEnforcementOrder.
  2. admissions_execute_joint_order — MOHE_ADMISSIONS_DIRECTOR / MINISTER / ADMIN executes an enforcement/sync order on AcademicProgram(s).
  3. admissions_update_program_capacity — MOHE_ADMISSIONS_DIRECTOR / MINISTER / ADMIN updates approved_seat_capacity,
                                          admissions_status, & admissions_portal_code on existing AcademicProgram(s),
                                          automatically alerting CAQA via reverse MINISTRY_TO_CAQA JointEnforcementOrder on freeze/revocation.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    JointEnforcementOrder,
    NationalQualityStatusReport,
    SovereignTransaction,
)
from apps.decisions.mohe_caqa_sync import (
    compute_national_quality_snapshot,
    execute_enforcement_order_admissions,
    get_active_users_by_roles,
    get_institution_leadership_users,
)
from apps.institutions.models import AcademicProgram, HigherEducationLicense, Institution


def _is_minister_or_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in (User.Roles.MINISTER, User.Roles.ADMIN)))


def _is_admissions_or_minister(user):
    return bool(
        user
        and user.is_authenticated
        and (
            user.is_superuser
            or user.role in (User.Roles.MOHE_ADMISSIONS_DIRECTOR, User.Roles.MINISTER, User.Roles.ADMIN)
        )
    )


def _safe_next(request, fallback):
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(fallback)


@login_required
def minister_act_joint_order(request, order_pk):
    """
    Strictly MINISTER / ADMIN:
      - action='approve_refer': Approves CAQA sanction/recommendation and refers to MOHE_ADMISSIONS_DIRECTOR.
      - action='execute_direct': Approves and executes immediately on AcademicProgram(s).
      - action='reject': Declines the enforcement order with ministerial justification.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not _is_minister_or_admin(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: اعتماد أو توجيه أوامر التنفيذ المشترك بين الوزارة والمجلس مخصص حصراً لمعالي وزير التعليم العالي."
        )

    order = get_object_or_404(
        JointEnforcementOrder.objects.select_related('institution', 'college', 'program', 'opening_request'),
        pk=order_pk,
    )
    action = request.POST.get('order_action', 'approve_refer').strip()
    directive = request.POST.get('minister_directive', '').strip()
    cap_str = request.POST.get('recommended_seat_capacity', '').strip()
    new_cap = int(cap_str) if cap_str.isdigit() else None
    now_ts = timezone.now()

    if action == 'approve_refer':
        with transaction.atomic():
            order.status = JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS
            order.minister_directive = directive or "معتمد من معالي الوزير؛ يُحال فوراً للإدارة العامة للقبول والتنسيق للتنفيذ."
            order.minister_approved_by = request.user
            order.minister_approved_at = now_ts
            if new_cap is not None:
                order.recommended_seat_capacity = new_cap
            order.save()

            record_audit_log(
                user=request.user,
                action='MINISTER_APPROVED_JOINT_ENFORCEMENT_ORDER',
                target_model='JointEnforcementOrder',
                target_id=order.pk,
                details=f"اعتماد معالي الوزير لأمر التنفيذ المشترك ({order.order_number}) وإحالته للقبول والتنسيق.",
                request=request,
            )
            for adm in get_active_users_by_roles([User.Roles.MOHE_ADMISSIONS_DIRECTOR]):
                send_notification(
                    user=adm,
                    title=f"توجيه وزاري عاجل للتنفيذ ({order.order_number}): {order.get_action_type_display()}",
                    message=(
                        f"اعتمد معالي وزير التعليم العالي الأمر المشترك ({order.order_number}) لـ ({order.institution.name}) "
                        f"وأحاله إليكم للتنفيذ الفوري في بوابة التنسيق والقبول الموحد. التوجيه: {order.minister_directive}"
                    ),
                    url="/decisions/mohe-hub/",
                )
        messages.success(request, f"تم اعتماد الأمر المشترك ({order.order_number}) وإحالته للإدارة العامة للقبول والتنسيق بنجاح.")

    elif action == 'execute_direct':
        order.minister_directive = directive or "اعتماد وتنفيذ مباشر بقرار معالي وزير التعليم العالي."
        order.minister_approved_by = request.user
        order.minister_approved_at = now_ts
        order.save(update_fields=['minister_directive', 'minister_approved_by', 'minister_approved_at', 'updated_at'])
        execute_enforcement_order_admissions(
            order=order,
            actor=request.user,
            new_seat_capacity=new_cap,
            execution_notes=order.minister_directive,
            request=request,
        )
        messages.success(request, f"تم اعتماد وتنفيذ الأمر المشترك ({order.order_number}) وتحديث حالة القبول مباشرة.")

    elif action == 'reject':
        with transaction.atomic():
            order.status = JointEnforcementOrder.OrderStatus.REJECTED
            order.minister_directive = directive or "لم يُعتمد الإجراء بقرار معالي الوزير."
            order.minister_approved_by = request.user
            order.minister_approved_at = now_ts
            order.save()
            record_audit_log(
                user=request.user,
                action='MINISTER_REJECTED_JOINT_ENFORCEMENT_ORDER',
                target_model='JointEnforcementOrder',
                target_id=order.pk,
                details=f"عدم اعتماد أمر التنفيذ المشترك ({order.order_number}): {order.minister_directive}",
                request=request,
            )
            for chair in get_active_users_by_roles([User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_SECRETARY_GENERAL]):
                send_notification(
                    user=chair,
                    title=f"رد معالي الوزير على الأمر المشترك ({order.order_number})",
                    message=f"أفاد معالي الوزير بعدم اعتماد الأمر ({order.order_number}) لـ ({order.institution.name}). التوجيه: {order.minister_directive}",
                    url="/decisions/chairman-hub/?section=4",
                )
        messages.warning(request, f"تم توثيق عدم اعتماد الأمر المشترك ({order.order_number}) وإخطار قيادة المجلس.")
    else:
        messages.error(request, "إجراء غير صالح.")

    return _safe_next(request, "/decisions/minister-hub/?section=4")


@login_required
def admissions_execute_joint_order(request, order_pk):
    """
    Strictly MOHE_ADMISSIONS_DIRECTOR (or MINISTER / ADMIN):
    Executes a JointEnforcementOrder on target AcademicProgram(s), updating admissions_status,
    approved_seat_capacity, and admissions_portal_code in the Unified Admissions Portal.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not _is_admissions_or_minister(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تنفيذ أوامر تجميد أو تحديث القبول والطاقة الاستيعابية مخصص لمدير عام القبول والتنسيق الموحد ومعالي الوزير."
        )

    order = get_object_or_404(
        JointEnforcementOrder.objects.select_related('institution', 'college', 'program', 'opening_request'),
        pk=order_pk,
    )
    if order.status in (JointEnforcementOrder.OrderStatus.EXECUTED, JointEnforcementOrder.OrderStatus.LIFTED):
        messages.info(request, f"تم تنفيذ الأمر ({order.order_number}) مسبقاً.")
        return _safe_next(request, "/decisions/mohe-hub/")

    status_choice = request.POST.get('admissions_status', '').strip()
    if status_choice and status_choice not in dict(AcademicProgram.AdmissionsStatus.choices):
        status_choice = ''
    cap_str = request.POST.get('approved_seat_capacity', '').strip()
    new_cap = int(cap_str) if cap_str.isdigit() else None
    portal_code = request.POST.get('admissions_portal_code', '').strip()
    notes = request.POST.get('execution_notes', '').strip()

    order, updated_progs = execute_enforcement_order_admissions(
        order=order,
        actor=request.user,
        new_admissions_status=status_choice or None,
        new_seat_capacity=new_cap,
        portal_code=portal_code,
        execution_notes=notes,
        request=request,
    )
    messages.success(
        request,
        f"تم تنفيذ الأمر المشترك ({order.order_number}) وتحديث ({len(updated_progs)}) برنامج في بوابة القبول والتنسيق وإخطار الوزارة والمجلس والجامعة."
    )
    return _safe_next(request, "/decisions/mohe-hub/")


@login_required
def admissions_update_program_capacity(request, program_pk):
    """
    Strictly MOHE_ADMISSIONS_DIRECTOR (or MINISTER / ADMIN):
    Directly manages approved_seat_capacity, admissions_status, and admissions_portal_code
    for any existing AcademicProgram.
    If status is set to SUSPENDED or REVOKED, automatically creates a reverse MINISTRY_TO_CAQA
    JointEnforcementOrder (`SUSPEND_ACCREDITATION_REVIEW`) alerting CAQA leadership!
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not _is_admissions_or_minister(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تعديل الطاقة الاستيعابية أو حالة القبول الموحد للبرامج الأكاديمية مخصص للإدارة العامة للقبول والتنسيق ومعالي الوزير."
        )

    program = get_object_or_404(
        AcademicProgram.objects.select_related('college__institution'),
        pk=program_pk,
    )
    new_status = request.POST.get('admissions_status', program.admissions_status).strip()
    if new_status not in dict(AcademicProgram.AdmissionsStatus.choices):
        messages.error(request, "حالة القبول المختارة غير صالحة.")
        return _safe_next(request, "/decisions/mohe-hub/")

    cap_str = request.POST.get('approved_seat_capacity', '').strip()
    portal_code = request.POST.get('admissions_portal_code', '').strip()
    reason = request.POST.get('admissions_status_reason', '').strip()
    old_cap = program.approved_seat_capacity
    now_ts = timezone.now()

    with transaction.atomic():
        program.admissions_status = new_status
        if cap_str.isdigit():
            program.approved_seat_capacity = int(cap_str)
        if portal_code:
            program.admissions_portal_code = portal_code
        if reason:
            program.admissions_status_reason = reason
        program.admissions_updated_by = request.user
        program.admissions_updated_at = now_ts
        program.save(
            update_fields=[
                'admissions_status',
                'approved_seat_capacity',
                'admissions_portal_code',
                'admissions_status_reason',
                'admissions_updated_by',
                'admissions_updated_at',
            ]
        )

        record_audit_log(
            user=request.user,
            action='PROGRAM_ADMISSIONS_CAPACITY_UPDATED',
            target_model='AcademicProgram',
            target_id=program.pk,
            details=(
                f"تحديث حالة القبول والسعة للبرنامج ({program.name} — {program.college.institution.name}): "
                f"الحالة={new_status} | السعة={program.approved_seat_capacity} | الرمز={program.admissions_portal_code}"
            ),
            request=request,
        )

        # Notify university leadership
        for u in get_institution_leadership_users(program.college.institution):
            send_notification(
                user=u,
                title=f"تحديث حالة القبول والطاقة الاستيعابية لبرنامج «{program.name}»",
                message=(
                    f"حدّثت وزارة التعليم العالي (القبول والتنسيق) حالة برنامج ({program.name}) إلى "
                    f"[{program.get_admissions_status_display()}] بسعة ({program.approved_seat_capacity or 0} مقعداً). "
                    f"{reason}"
                ),
                url=f"/institutions/{program.college.institution_id}/",
            )

        # Reverse Interoperability: If Admissions Director/Minister suspends or revokes a program,
        # auto-generate MINISTRY_TO_CAQA JointEnforcementOrder alerting CAQA leadership!
        if new_status in (AcademicProgram.AdmissionsStatus.SUSPENDED, AcademicProgram.AdmissionsStatus.REVOKED):
            order = JointEnforcementOrder.objects.create(
                order_number=JointEnforcementOrder.generate_order_number(prefix='JEO-PRG'),
                direction=JointEnforcementOrder.OrderDirection.MINISTRY_TO_CAQA,
                action_type=JointEnforcementOrder.ActionType.SUSPEND_ACCREDITATION_REVIEW,
                status=JointEnforcementOrder.OrderStatus.PENDING_CAQA_REVIEW,
                institution=program.college.institution,
                college=program.college,
                program=program,
                source_decree_ref=program.admissions_portal_code or f"PRG-{program.pk}",
                previous_seat_capacity=old_cap,
                recommended_seat_capacity=program.approved_seat_capacity,
                justification=(
                    f"تحديث حالة القبول للبرنامج ({program.name}) إلى [{program.get_admissions_status_display()}] "
                    f"من بوابة القبول والتنسيق. السبب: {reason or 'إجراء تنظيمي وزاري.'}"
                ),
                minister_directive=reason,
                issued_by=request.user,
                minister_approved_by=request.user,
                minister_approved_at=now_ts,
            )
            for caqa_u in get_active_users_by_roles([
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.DG_ACCREDITATION,
                User.Roles.DG_QUALITY,
            ]):
                send_notification(
                    user=caqa_u,
                    title=f"تنبيه عاجل من بوابة القبول الموحد ({order.order_number}): {program.get_admissions_status_display()}",
                    message=(
                        f"تم تحديث حالة القبول لبرنامج ({program.name} — {program.college.institution.name}) "
                        f"إلى [{program.get_admissions_status_display()}]. يرجى مراجعة أي ملفات أو شهادات اعتماد مرتبطة."
                    ),
                    url="/decisions/chairman-hub/?section=4",
                )

    messages.success(
        request,
        f"تم تحديث حالة القبول والطاقة الاستيعابية لبرنامج «{program.name}» ({program.get_admissions_status_display()} — {program.approved_seat_capacity or 0} مقعداً)."
    )
    return _safe_next(request, "/decisions/mohe-hub/")


# ==============================================================================
# PHASE 4A: ARTICLE (41) NATIONAL QUALITY STATUS REPORTS (CAQA -> MINISTER -> SUPREME COUNCIL)
# ==============================================================================

NATIONAL_REPORT_VIEW_ROLES = {
    User.Roles.ADMIN,
    User.Roles.PRIME_MINISTER,
    User.Roles.MINISTER,
    User.Roles.SUPREME_COUNCIL_HE,
    User.Roles.MOHE_EDUCATIONAL_SECTOR,
    User.Roles.MOHE_ADMISSIONS_DIRECTOR,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_QUALITY,
}

NATIONAL_REPORT_AUTHOR_ROLES = {
    User.Roles.ADMIN,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
}


def _can_view_national_reports(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in NATIONAL_REPORT_VIEW_ROLES))


def _can_author_national_reports(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in NATIONAL_REPORT_AUTHOR_ROLES))


@login_required
def national_quality_reports_list(request):
    """
    Lists & creates Article (41) Periodic/Annual National Quality Status Reports.
    On POST (CAQA Chairman / SecGen / Admin): snapshots live national KPIs automatically.
    """
    if not _can_view_national_reports(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: التقارير الوطنية لحالة جودة التعليم العالي (المادة 41) مخصصة لقيادة المجلس والوزارة والمجلس الأعلى."
        )

    if request.method == 'POST':
        if not _can_author_national_reports(request.user):
            return HttpResponseForbidden(
                "غير مصرح لك: إعداد وتوليد التقرير الوطني لحالة الجودة مخصص لرئيس المجلس أو الأمين العام."
            )
        title = request.POST.get('title', '').strip()
        academic_year = request.POST.get('academic_year', '2025/2026').strip() or '2025/2026'
        period_type = request.POST.get('period_type', NationalQualityStatusReport.PeriodType.ANNUAL).strip()
        if period_type not in dict(NationalQualityStatusReport.PeriodType.choices):
            period_type = NationalQualityStatusReport.PeriodType.ANNUAL
        summary = request.POST.get('executive_summary', '').strip()
        challenges = request.POST.get('key_challenges', '').strip()
        recommendations = request.POST.get('strategic_recommendations', '').strip()

        if not title or not summary:
            messages.error(request, "يرجى إدخال عنوان التقرير والملخص التنفيذي.")
            return redirect('decisions:national_quality_reports_list')

        snap = compute_national_quality_snapshot()
        report = NationalQualityStatusReport.objects.create(
            report_number=NationalQualityStatusReport.generate_report_number(),
            title=title,
            academic_year=academic_year,
            period_type=period_type,
            status=NationalQualityStatusReport.ReportStatus.DRAFT,
            executive_summary=summary,
            key_challenges=challenges,
            strategic_recommendations=recommendations,
            metrics_snapshot=snap,
            prepared_by=request.user,
        )
        record_audit_log(
            user=request.user,
            action='NATIONAL_QUALITY_REPORT_CREATED',
            target_model='NationalQualityStatusReport',
            target_id=report.pk,
            details=f"إنشاء التقرير الوطني لحالة جودة التعليم العالي ({report.report_number}) للعام ({academic_year}).",
            request=request,
        )
        messages.success(request, f"تم توليد التقرير الوطني ({report.report_number}) مع لقطة المؤشرات الحية بنجاح.")
        return redirect('decisions:national_quality_report_detail', report_pk=report.pk)

    reports = NationalQualityStatusReport.objects.select_related(
        'prepared_by', 'submitted_by', 'minister_reviewed_by', 'supreme_council_reviewed_by'
    ).order_by('-created_at')
    if not _can_author_national_reports(request.user):
        reports = reports.exclude(status=NationalQualityStatusReport.ReportStatus.DRAFT)

    live_snapshot = compute_national_quality_snapshot()
    return render(request, 'decisions/national_quality_reports.html', {
        'reports': reports,
        'live_snapshot': live_snapshot,
        'can_author': _can_author_national_reports(request.user),
        'period_choices': NationalQualityStatusReport.PeriodType.choices,
    })


@login_required
def national_quality_report_detail(request, report_pk):
    """Official printable view of an Article (41) National Quality Status Report with dual CAQA + MOHE header."""
    if not _can_view_national_reports(request.user):
        return HttpResponseForbidden("غير مصرح لك باستعراض التقرير الوطني لحالة الجودة.")

    report = get_object_or_404(
        NationalQualityStatusReport.objects.select_related(
            'prepared_by', 'submitted_by', 'minister_reviewed_by', 'supreme_council_reviewed_by'
        ),
        pk=report_pk,
    )
    snap = report.metrics_snapshot or compute_national_quality_snapshot()
    can_submit = bool(
        (request.user.is_superuser or request.user.role in (User.Roles.COUNCIL_CHAIRMAN, User.Roles.ADMIN))
        and report.status == NationalQualityStatusReport.ReportStatus.DRAFT
    )
    can_minister_endorse = bool(
        _is_minister_or_admin(request.user)
        and report.status == NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_MINISTER
    )
    can_supreme_adopt = bool(
        (request.user.is_superuser or request.user.role in (User.Roles.SUPREME_COUNCIL_HE, User.Roles.PRIME_MINISTER, User.Roles.ADMIN))
        and report.status in (
            NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_SUPREME_COUNCIL,
            NationalQualityStatusReport.ReportStatus.MINISTER_ENDORSED,
        )
    )
    return render(request, 'decisions/national_quality_report_detail.html', {
        'report': report,
        'snap': snap,
        'tier_counts': snap.get('tier_counts', {}),
        'can_submit': can_submit,
        'can_minister_endorse': can_minister_endorse,
        'can_supreme_adopt': can_supreme_adopt,
    })


@login_required
def national_quality_report_action(request, report_pk):
    """
    Sovereign Lifecycle Transitions for Article (41) National Quality Status Reports:
      1) submit_to_minister     (COUNCIL_CHAIRMAN / ADMIN): DRAFT -> SUBMITTED_TO_MINISTER
      2) minister_endorse       (MINISTER / ADMIN):         SUBMITTED_TO_MINISTER -> SUBMITTED_TO_SUPREME_COUNCIL
      3) supreme_council_adopt  (SUPREME_COUNCIL_HE / PM / ADMIN): -> ADOPTED_PUBLISHED
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    report = get_object_or_404(NationalQualityStatusReport, pk=report_pk)
    action = request.POST.get('report_action', '').strip()
    now_ts = timezone.now()

    if action == 'submit_to_minister':
        if not (request.user.is_superuser or request.user.role in (User.Roles.COUNCIL_CHAIRMAN, User.Roles.ADMIN)):
            return HttpResponseForbidden("غير مصرح لك: رفع التقرير الوطني لمعالي الوزير مخصص لرئيس مجلس الاعتماد.")
        if report.status != NationalQualityStatusReport.ReportStatus.DRAFT:
            messages.warning(request, "تم رفع هذا التقرير مسبقاً.")
            return redirect('decisions:national_quality_report_detail', report_pk=report.pk)

        with transaction.atomic():
            report.metrics_snapshot = compute_national_quality_snapshot()
            report.status = NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_MINISTER
            report.submitted_by = request.user
            report.submitted_at = now_ts
            report.save()

            minister_user = User.objects.filter(role=User.Roles.MINISTER, is_active=True).first()
            SovereignTransaction.objects.get_or_create(
                reference_number=f"SOV-NQR-{report.report_number}",
                defaults={
                    'transaction_type': SovereignTransaction.TransactionType.SURVEILLANCE_REPORT,
                    'sender': request.user,
                    'recipient': minister_user,
                    'sending_authority': 'رئيس مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
                    'receiving_authority': 'معالي وزير التعليم العالي والبحث العلمي والمجلس الأعلى للتعليم العالي',
                    'subject': f"التقرير الوطني لحالة جودة التعليم العالي ({report.report_number}) — {report.academic_year}",
                    'description': report.executive_summary,
                    'status': SovereignTransaction.TransactionStatus.SUBMITTED,
                },
            )
            record_audit_log(
                user=request.user,
                action='NATIONAL_QUALITY_REPORT_SUBMITTED_TO_MINISTER',
                target_model='NationalQualityStatusReport',
                target_id=report.pk,
                details=f"رفع التقرير الوطني ({report.report_number}) من رئيس المجلس إلى معالي الوزير.",
                request=request,
            )
            for u in get_active_users_by_roles([User.Roles.MINISTER, User.Roles.SUPREME_COUNCIL_HE]):
                send_notification(
                    user=u,
                    title=f"تقرير وطني دوري لحالة جودة التعليم العالي (المادة 41): {report.report_number}",
                    message=f"رفع رئيس مجلس الاعتماد الأكاديمي التقرير الوطني «{report.title}» للعام ({report.academic_year}) للنظر والتوجيه السيادي.",
                    url=f"/decisions/national-quality-reports/{report.pk}/",
                )
        messages.success(request, f"تم اعتماد ورفع التقرير الوطني ({report.report_number}) إلى معالي وزير التعليم العالي بنجاح.")

    elif action == 'minister_endorse':
        if not _is_minister_or_admin(request.user):
            return HttpResponseForbidden("غير مصرح لك: توثيق التوجيه الوزاري على التقرير الوطني مخصص لمعالي الوزير.")
        directives = request.POST.get('minister_directives', '').strip() or "اطلعنا على التقرير الوطني ونوجّه برفعه للمجلس الأعلى للتعليم العالي والعمل بمقتضى توصياته."
        with transaction.atomic():
            report.minister_directives = directives
            report.minister_reviewed_by = request.user
            report.minister_reviewed_at = now_ts
            report.status = NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_SUPREME_COUNCIL
            report.save()

            record_audit_log(
                user=request.user,
                action='NATIONAL_QUALITY_REPORT_MINISTER_ENDORSED',
                target_model='NationalQualityStatusReport',
                target_id=report.pk,
                details=f"توجيه واعتماد معالي الوزير للتقرير الوطني ({report.report_number}) وإحالته للمجلس الأعلى.",
                request=request,
            )
            for u in get_active_users_by_roles([
                User.Roles.SUPREME_COUNCIL_HE,
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
            ]):
                send_notification(
                    user=u,
                    title=f"توجيه معالي الوزير وإحالة التقرير الوطني ({report.report_number}) للمجلس الأعلى",
                    message=f"وجّه معالي وزير التعليم العالي على التقرير الوطني ({report.report_number}): {directives}",
                    url=f"/decisions/national-quality-reports/{report.pk}/",
                )
        messages.success(request, f"تم توثيق توجيه معالي الوزير وإحالة التقرير ({report.report_number}) للمجلس الأعلى للتعليم العالي.")

    elif action == 'supreme_council_adopt':
        if not (request.user.is_superuser or request.user.role in (User.Roles.SUPREME_COUNCIL_HE, User.Roles.PRIME_MINISTER, User.Roles.ADMIN)):
            return HttpResponseForbidden("غير مصرح لك: إقرار التقرير الوطني سيادياً مخصص للمجلس الأعلى للتعليم العالي.")
        res_ref = request.POST.get('supreme_council_resolution_ref', '').strip() or f"SC-HE-{now_ts.year}-{report.pk:03d}"
        sc_notes = request.POST.get('supreme_council_directives', '').strip() or "أقرّ المجلس الأعلى للتعليم العالي التقرير الوطني ووجّه بربط سياسات القبول والطاقة الاستيعابية بمخرجاته."
        with transaction.atomic():
            report.supreme_council_resolution_ref = res_ref
            report.supreme_council_directives = sc_notes
            report.supreme_council_reviewed_by = request.user
            report.supreme_council_reviewed_at = now_ts
            report.status = NationalQualityStatusReport.ReportStatus.ADOPTED_PUBLISHED
            report.save()

            record_audit_log(
                user=request.user,
                action='NATIONAL_QUALITY_REPORT_SUPREME_ADOPTED',
                target_model='NationalQualityStatusReport',
                target_id=report.pk,
                details=f"إقرار المجلس الأعلى للتعليم العالي للتقرير الوطني ({report.report_number}) بالقرار ({res_ref}).",
                request=request,
            )
            for u in get_active_users_by_roles([
                User.Roles.MINISTER,
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.MOHE_EDUCATIONAL_SECTOR,
                User.Roles.MOHE_ADMISSIONS_DIRECTOR,
            ]):
                send_notification(
                    user=u,
                    title=f"إقرار المجلس الأعلى للتقرير الوطني لحالة الجودة ({report.report_number})",
                    message=f"أقرّ المجلس الأعلى للتعليم العالي التقرير الوطني ({report.report_number}) بالقرار ({res_ref}). التوجيهات: {sc_notes}",
                    url=f"/decisions/national-quality-reports/{report.pk}/",
                )
        messages.success(request, f"تم إقرار واعتماد التقرير الوطني ({report.report_number}) سيادياً بقرار المجلس الأعلى ({res_ref}).")
    else:
        messages.error(request, "إجراء غير معروف.")

    return redirect('decisions:national_quality_report_detail', report_pk=report.pk)


# ==============================================================================
# PHASE 4B: HISTORICAL EQUIVALENCY & ATTESTATION VERIFIER (لجان المعادلة والمصادقة)
# ==============================================================================

def historical_equivalency_verifier(request):
    """
    Public & Ministry Equivalency Committee Historical Verification Tool:
    Given (Institution + optional AcademicProgram + Graduation Year), determines chronologically:
      - Whether the program/institution held a valid Final Ministerial License in that year.
      - Whether it held an active CAQA Accreditation Certificate in that year (with Tier & Registry Code).
      - Whether the certificate or admissions were SUSPENDED or REVOKED during that year.
    Returns an official printable Historical Verification Statement for equivalency & attestation!
    """
    institutions = Institution.objects.all().order_by('name')
    selected_inst_id = request.GET.get('institution_id', '').strip()
    selected_prog_id = request.GET.get('program_id', '').strip()
    grad_year_str = request.GET.get('graduation_year', '').strip()

    selected_inst = None
    programs = AcademicProgram.objects.none()
    selected_prog = None
    grad_year = None
    result = None

    if selected_inst_id.isdigit():
        selected_inst = Institution.objects.filter(pk=int(selected_inst_id)).first()
        if selected_inst:
            programs = AcademicProgram.objects.filter(
                college__institution=selected_inst
            ).select_related('college', 'linked_license').order_by('college__name', 'name')

    if selected_prog_id.isdigit() and selected_inst:
        selected_prog = programs.filter(pk=int(selected_prog_id)).first()

    if grad_year_str.isdigit():
        yr = int(grad_year_str)
        if 1970 <= yr <= timezone.now().year + 5:
            grad_year = yr

    if selected_inst and grad_year:
        # 1) Check Certificates covering graduation_year (Programmatic first if program chosen, plus Institutional!)
        certs_qs = AccreditationCertificate.objects.select_related(
            'decision__application__institution',
            'decision__application__program',
        ).filter(decision__application__institution=selected_inst)
        if selected_prog:
            prog_certs = list(certs_qs.filter(decision__application__program=selected_prog))
            inst_certs = list(certs_qs.filter(decision__application__program__isnull=True))
            candidate_certs = prog_certs + inst_certs
        else:
            candidate_certs = list(certs_qs.filter(decision__application__program__isnull=True))

        matched_valid_certs = []
        matched_sanctioned_certs = []
        for c in candidate_certs:
            dec = c.decision
            start_yr = (dec.start_date or dec.decision_date or c.issue_date).year
            end_yr = dec.expiry_date.year if dec.expiry_date else (start_yr + (dec.validity_years or 5))
            if start_yr <= grad_year <= end_yr:
                rev_yr = c.revocation_date.year if c.revocation_date else None
                if (
                    c.status in (AccreditationCertificate.CertificateStatus.SUSPENDED, AccreditationCertificate.CertificateStatus.REVOKED)
                    or c.is_revoked
                ) and (rev_yr is None or rev_yr <= grad_year):
                    matched_sanctioned_certs.append(c)
                else:
                    matched_valid_certs.append(c)

        # 2) Check Ministerial Final License covering graduation_year
        lic_qs = HigherEducationLicense.objects.filter(
            institution=selected_inst,
            license_type=HigherEducationLicense.LicenseType.FINAL,
        )
        if selected_prog:
            lic_qs = lic_qs.filter(program=selected_prog)

        valid_licenses = []
        sanctioned_licenses = []
        for lic in lic_qs:
            lic_yr = lic.issue_date.year if lic.issue_date else None
            if lic_yr is None or lic_yr <= grad_year:
                if lic.status in (
                    HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
                    HigherEducationLicense.LicenseStatus.REVOKED,
                ):
                    sanctioned_licenses.append(lic)
                elif lic.status == HigherEducationLicense.LicenseStatus.ACTIVE:
                    valid_licenses.append(lic)

        # Also check legacy program license date or public university statutory establishment
        has_legacy_or_public_license = False
        if selected_prog and selected_prog.ministry_approval_decree:
            if not selected_prog.ministry_license_date or selected_prog.ministry_license_date.year <= grad_year:
                has_legacy_or_public_license = not selected_prog.is_admissions_blocked
        elif selected_inst.institution_type == Institution.InstitutionType.PUBLIC_UNIVERSITY:
            has_legacy_or_public_license = not (selected_prog and selected_prog.is_admissions_blocked)

        program_blocked_now = bool(selected_prog and selected_prog.is_admissions_blocked)

        # Determine clear verdict
        if matched_sanctioned_certs or sanctioned_licenses or (program_blocked_now and not matched_valid_certs):
            verdict_code = 'SUSPENDED_OR_REVOKED_WARNING'
            verdict_title = 'تنبيه رقابي حرج: وجود إيقاف/سحب اعتماد أو ترخيص يمس سنة التخرج'
            verdict_badge = 'danger'
        elif matched_valid_certs:
            verdict_code = 'ACCREDITED_AND_LICENSED'
            verdict_title = 'مُعتمد أكاديمياً ومرخّص خلال سنة التخرج — مؤهل للمصادقة والمعادلة'
            verdict_badge = 'success'
        elif valid_licenses or has_legacy_or_public_license:
            verdict_code = 'LICENSED_NOT_ACCREDITED'
            verdict_title = 'مرخّص وزارياً نهائياً خلال سنة التخرج (دون شهادة اعتماد أكاديمي سارية لتلك السنة)'
            verdict_badge = 'warning'
        else:
            verdict_code = 'UNVERIFIED_OR_NOT_FOUND'
            verdict_title = 'لم يثبت في السجل الوطني وجود ترخيص نهائي أو اعتماد أكاديمي ساري لسنة التخرج المحددة'
            verdict_badge = 'secondary'

        result = {
            'institution': selected_inst,
            'program': selected_prog,
            'graduation_year': grad_year,
            'verdict_code': verdict_code,
            'verdict_title': verdict_title,
            'verdict_badge': verdict_badge,
            'matched_valid_certs': matched_valid_certs,
            'matched_sanctioned_certs': matched_sanctioned_certs,
            'valid_licenses': valid_licenses,
            'sanctioned_licenses': sanctioned_licenses,
            'has_legacy_or_public_license': has_legacy_or_public_license,
            'verified_at': timezone.now(),
        }

    return render(request, 'decisions/equivalency_verify.html', {
        'institutions': institutions,
        'programs': programs,
        'selected_inst': selected_inst,
        'selected_prog': selected_prog,
        'grad_year': grad_year,
        'current_year': timezone.now().year,
        'result': result,
    })

