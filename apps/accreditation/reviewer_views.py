import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q

from apps.accounts.models import User, record_audit_log
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ExternalReviewReport,
    IndicatorEvaluationScore,
    ConflictOfInterestDeclaration,
    ReviewerDeskReport,
    ReviewerClarificationRequest,
    ReviewerVisitMinutes,
    EvidenceDocument,
    SelfStudyReport,
)
from apps.site_visits.models import (
    SiteVisitSchedule,
    FacilityInspection,
    StakeholderInterview,
    AcademicAuditRecord,
)

logger = logging.getLogger(__name__)


def _verify_reviewer_access_strict(request, application):
    """
    التحقق الصارم من صلاحية المحكّم للوصول للملف ولجنة التقييم.
    يشترط أن يكون المستخدم مديراً للنظام أو رئيساً للفريق أو عضواً مقيّماً في اللجنة،
    مع توقيع إقرار النزاهة وخلو المصلحة (COI) مسبقاً.
    """
    user = request.user
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True, True

    review_team = getattr(application, 'review_team', None)
    if not review_team:
        return False, False

    is_chair = (review_team.chairperson_id == user.id)
    is_member = review_team.members.filter(user=user).exists()

    if not (is_chair or is_member):
        return False, False

    # فحص إقرار النزاهة
    coi = application.coi_declarations.filter(reviewer=user).first()
    if not coi or not coi.signed_at or coi.is_conflict_acknowledged:
        return True, False  # مصرح به كعضو لكن الإقرار غير مستوفٍ

    return True, is_chair


# ==============================================================================
# المخرج 2: تقرير المراجعة المكتبية الأولي (Preliminary Desk Review Report)
# ==============================================================================

@login_required
def reviewer_desk_report_manage(request, pk):
    """
    إعداد واعتماد تقرير المراجعة المكتبية الأولي لفريق التقييم الخارجي
    قبل تنفيذ الزيارة الميدانية.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    if not has_access:
        messages.error(request, "غير مصرح لك بالوصول لملف هذا الطلب.")
        return redirect('portal:reviewer_dashboard')
    if not is_chair_or_clean and not request.user.is_superuser:
        messages.warning(request, "يجب توقيع إقرار النزاهة وخلو المصلحة (COI) أولاً قبل فحص وإعداد التقرير المكتبي.")
        return redirect('accreditation:coi_declare', pk=application.pk)

    desk_report, created = ReviewerDeskReport.objects.get_or_create(
        application=application,
        defaults={
            'author': request.user,
            'scope_and_basic_data': f"طلب الاعتماد رقم: {application.application_number} - المؤسسة: {application.institution.name} - المسار: {application.get_track_display()}",
            'received_documents_analysis': "تم استلام تقرير دراسة التقييم الذاتي (SSR) وقائمة الشواهد والأدلة المرفوعة.",
            'desk_findings': "جاري فحص وتدقيق المؤشرات والمعايير مكتبياً...",
        }
    )

    is_chair = (application.review_team and application.review_team.chairperson_id == request.user.id) or request.user.is_superuser

    if request.method == 'POST':
        action = request.POST.get('action', 'save_draft')

        desk_report.scope_and_basic_data = request.POST.get('scope_and_basic_data', desk_report.scope_and_basic_data)
        desk_report.received_documents_analysis = request.POST.get('received_documents_analysis', desk_report.received_documents_analysis)
        desk_report.desk_findings = request.POST.get('desk_findings', desk_report.desk_findings)
        desk_report.identified_deficiencies = request.POST.get('identified_deficiencies', desk_report.identified_deficiencies)
        desk_report.clarification_inquiries = request.POST.get('clarification_inquiries', desk_report.clarification_inquiries)
        desk_report.critical_issues_for_visit = request.POST.get('critical_issues_for_visit', desk_report.critical_issues_for_visit)
        desk_report.visit_recommendations = request.POST.get('visit_recommendations', desk_report.visit_recommendations)

        if 'report_file' in request.FILES:
            desk_report.report_file = request.FILES['report_file']

        if action == 'submit_to_secretariat':
            if not is_chair:
                messages.error(request, "صلاحية الرفع الرسمي لتقرير المراجعة المكتبية الأولي محصورة برئيس فريق التحكيم.")
                return redirect('accreditation:reviewer_desk_report_manage', pk=application.pk)

            desk_report.status = ReviewerDeskReport.ReportStatus.SUBMITTED
            desk_report.submitted_at = timezone.now()
            desk_report.save()

            record_audit_log(
                user=request.user,
                action='DESK_REPORT_SUBMITTED',
                target_model='ReviewerDeskReport',
                target_id=desk_report.pk,
                details=f"رفع تقرير المراجعة المكتبية الأولي للطلب ({application.application_number}) للأمانة العامة",
                request=request
            )
            messages.success(request, "تم رفع تقرير المراجعة المكتبية الأولي بنجاح للأمانة العامة والإدارة الفنية بالمجلس.")
        else:
            desk_report.save()
            messages.success(request, "تم حفظ مسودة تقرير المراجعة المكتبية الأولي بنجاح.")

        return redirect('accreditation:reviewer_desk_report_manage', pk=application.pk)

    context = {
        'application': application,
        'desk_report': desk_report,
        'is_chair': is_chair,
        'review_team': getattr(application, 'review_team', None),
    }
    return render(request, 'accreditation/reviewer_desk_report.html', context)


# ==============================================================================
# المخرج 3: تقرير طلب الأدلة والاستفسارات الإضافية (Clarification Requests)
# ==============================================================================

@login_required
def reviewer_clarifications_manage(request, pk):
    """
    إدارة ومتابعة طلبات الأدلة والاستفسارات الإضافية بين فريق التحكيم والمؤسسة.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    # السماح لممثلي المؤسسة بالاطلاع والرد
    is_inst_rep = (request.user.institution == application.institution and (request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT] or request.user.is_institution_rep))

    if not has_access and not is_inst_rep and not request.user.is_superuser:
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('portal:reviewer_dashboard')

    is_chair = bool(application.review_team and application.review_team.chairperson_id == request.user.id) or request.user.is_superuser

    clarifications = ReviewerClarificationRequest.objects.filter(
        application=application
    ).select_related('indicator', 'requested_by').order_by('-created_at')

    context = {
        'application': application,
        'clarifications': clarifications,
        'is_chair': is_chair,
        'is_inst_rep': is_inst_rep,
    }
    return render(request, 'accreditation/reviewer_clarifications.html', context)


@login_required
def reviewer_clarification_create(request, pk):
    """
    إنشاء طلب استفسار أو طلب دليل إضافي من قبل أحد أعضاء فريق التحكيم.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    if not has_access:
        messages.error(request, "غير مصرح لك بتقديم استفسارات لهذا الطلب.")
        return redirect('portal:reviewer_dashboard')

    if request.method == 'POST':
        document_name = request.POST.get('document_name', '').strip()
        request_reason = request.POST.get('request_reason', '').strip()
        inquiry_text = request.POST.get('inquiry_text', '').strip()
        responsible_department = request.POST.get('responsible_department', '').strip()
        deadline_str = request.POST.get('deadline', '').strip()

        if not document_name or not request_reason or not inquiry_text:
            messages.error(request, "يرجى ملء جميع الحقول المطلوبة (اسم الوثيقة، سبب الطلب، وتفاصيل الاستفسار).")
            return redirect('accreditation:reviewer_clarifications_manage', pk=application.pk)

        deadline = None
        if deadline_str:
            try:
                from datetime import datetime
                deadline = datetime.strptime(deadline_str, '%Y-%m-%d').date()
            except ValueError:
                pass

        clarification = ReviewerClarificationRequest.objects.create(
            application=application,
            requested_by=request.user,
            document_name=document_name,
            request_reason=request_reason,
            inquiry_text=inquiry_text,
            responsible_department=responsible_department,
            deadline=deadline,
            status=ReviewerClarificationRequest.RequestStatus.SUBMITTED_TO_COUNCIL
        )

        record_audit_log(
            user=request.user,
            action='CLARIFICATION_REQUEST_CREATED',
            target_model='ReviewerClarificationRequest',
            target_id=clarification.pk,
            details=f"طلب إيضاح ودليل إضافي ({document_name}) لطلب الاعتماد ({application.application_number})",
            request=request
        )
        messages.success(request, f"تم إنشاء وإرسال طلب الدليل الإضافي ({document_name}) بنجاح.")

    return redirect('accreditation:reviewer_clarifications_manage', pk=application.pk)


@login_required
def reviewer_clarification_respond(request, pk):
    """
    تسجيل رد المؤسسة التعليمية ورفع الوثيقة المطلوبة على الاستفسار.
    """
    clarification = get_object_or_404(ReviewerClarificationRequest, pk=pk)
    app = clarification.application

    # التحقق من أن المستخدم يتبع الجامعة المعنية أو مدير نظام
    if not (request.user.is_superuser or (request.user.institution == app.institution and (request.user.role in [User.Roles.INSTITUTION_OFFICER, User.Roles.UNIVERSITY_PRESIDENT] or request.user.is_institution_rep))):
        raise PermissionDenied("غير مصرح لك بالرد على هذا الاستفسار.")

    if request.method == 'POST':
        response_text = request.POST.get('institution_response_text', '').strip()
        if not response_text:
            messages.error(request, "يرجى كتابة نص التوضيح أو الرد الرسمي.")
            return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)

        clarification.institution_response_text = response_text
        if 'response_attachment' in request.FILES:
            clarification.response_attachment = request.FILES['response_attachment']

        clarification.status = ReviewerClarificationRequest.RequestStatus.REPLIED
        clarification.replied_at = timezone.now()
        clarification.save()

        # Sync University reply into Secretariat Central Hub Section 2 (إدارة تقارير الجامعات)
        from .models import SecretariatHubState
        from .phase2_views import get_council_secretary_users
        from apps.accounts.models import send_notification
        hub = SecretariatHubState.for_app(app)
        hub.uni_reply_received_at = timezone.now()
        hub.uni_reply_notes = f"[{clarification.document_name}]: {response_text[:400]}"
        hub.save(update_fields=['uni_reply_received_at', 'uni_reply_notes', 'updated_at'])
        for sec in get_council_secretary_users():
            send_notification(
                user=sec,
                title=f"وصول رد وملاحظات من الجامعة: {app.institution.name} ({app.application_number})",
                message=f"أرسلت مؤسسة ({app.institution.name}) رداً وإيضاحاً رسمياً على ({clarification.document_name}). يُعرض في القسم الثاني (إدارة تقارير الجامعات).",
                url="/accreditation/secretariat-hub/?section=2",
            )

        record_audit_log(
            user=request.user,
            action='CLARIFICATION_REPLIED',
            target_model='ReviewerClarificationRequest',
            target_id=clarification.pk,
            details=f"رد الجامعة على طلب الإيضاح ({clarification.document_name}) لطلب ({app.application_number})",
            request=request
        )
        messages.success(request, "تم تسجيل وإرسال رد وإيضاحات المؤسسة بنجاح لفريق التقييم.")

    return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)


# ==============================================================================
# المخرج 4: محضر ونتائج الزيارة الميدانية (Site Visit Findings & Minutes)
# ==============================================================================

@login_required
def reviewer_visit_minutes_manage(request, pk):
    """
    توثيق واعتماد محضر ونتائج الزيارة الميدانية من قبل فريق التحكيم.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    if not has_access:
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('portal:reviewer_dashboard')

    schedule = SiteVisitSchedule.objects.filter(application=application).first()

    visit_minutes, created = ReviewerVisitMinutes.objects.get_or_create(
        application=application,
        defaults={
            'visit_schedule': schedule,
            'recorded_by': request.user,
            'interviews_summary': "تم تنفيذ المقابلات الميدانية المقررة مع قيادة المؤسسة والعمداء وأعضاء هيئة التدريس والطلبة.",
            'facilities_inspected_summary': "معاينة القاعات الدراسية، المعامل التخصصية، المكتبة المركزية، والمرافق المساندة.",
            'audited_records_summary': "فحص عينات عشوائية من الاختبارات، كشوف الدرجات، وملفات المقررات الدراسية.",
            'field_observations': "الملاحظات الميدانية المسجلة أثناء المعاينة المباشرة...",
        }
    )

    is_chair = bool(application.review_team and application.review_team.chairperson_id == request.user.id) or request.user.is_superuser

    if request.method == 'POST':
        action = request.POST.get('action', 'save_draft')

        visit_minutes.interviews_summary = request.POST.get('interviews_summary', visit_minutes.interviews_summary)
        visit_minutes.facilities_inspected_summary = request.POST.get('facilities_inspected_summary', visit_minutes.facilities_inspected_summary)
        visit_minutes.audited_records_summary = request.POST.get('audited_records_summary', visit_minutes.audited_records_summary)
        visit_minutes.field_observations = request.POST.get('field_observations', visit_minutes.field_observations)
        visit_minutes.critical_findings_needing_verification = request.POST.get('critical_findings_needing_verification', visit_minutes.critical_findings_needing_verification)
        visit_minutes.incidents_or_obstacles = request.POST.get('incidents_or_obstacles', visit_minutes.incidents_or_obstacles)

        if 'minutes_document_file' in request.FILES:
            visit_minutes.minutes_document_file = request.FILES['minutes_document_file']

        if action == 'sign_and_submit':
            if not is_chair:
                messages.error(request, "صلاحية التوقيع والرفع الرسمي لمحضر الزيارة محصورة برئيس فريق التحكيم.")
                return redirect('accreditation:reviewer_visit_minutes_manage', pk=application.pk)

            visit_minutes.is_signed_by_chair = True
            visit_minutes.is_submitted_to_council = True
            visit_minutes.submitted_at = timezone.now()
            visit_minutes.save()

            # Sync Stage 4 Site Visit Minutes & Evidences into Secretariat Central Hub Section 3
            from .models import SecretariatHubState
            from .phase2_views import get_council_secretary_users
            from apps.accounts.models import send_notification
            hub = SecretariatHubState.for_app(application)
            hub.site_visit_evidence_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['site_visit_evidence_status', 'updated_at'])
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول شواهد ومحضر الزيارة الميدانية (المرحلة 4): {application.institution.name}",
                    message=(
                        f"رفع رئيس فريق التقييم الخارجي شواهد ومحضر الزيارة الميدانية (المرحلة 4) "
                        f"للطلب ({application.application_number}). يُعرض في القسم الثالث لحفظه أو إرساله لمدير عام التقييم."
                    ),
                    url="/accreditation/secretariat-hub/?section=3",
                )

            record_audit_log(
                user=request.user,
                action='VISIT_MINUTES_SIGNED',
                target_model='ReviewerVisitMinutes',
                target_id=visit_minutes.pk,
                details=f"توقيع واعتماد محضر الزيارة الميدانية للطلب ({application.application_number}) ورفعه للأمانة",
                request=request
            )
            messages.success(request, "تم اعتماد وتوقيع محضر الزيارة الميدانية ورفعه رسمياً للأمانة العامة بالمجلس.")
        else:
            visit_minutes.save()
            messages.success(request, "تم حفظ بيانات وملاحظات محضر الزيارة الميدانية بنجاح.")

        return redirect('accreditation:reviewer_visit_minutes_manage', pk=application.pk)

    context = {
        'application': application,
        'schedule': schedule,
        'visit_minutes': visit_minutes,
        'is_chair': is_chair,
    }
    return render(request, 'accreditation/reviewer_visit_minutes.html', context)


# ==============================================================================
# المخرج 5: تقرير النتائج الأولية للتقييم الخارجي (Preliminary Findings Report)
# ==============================================================================

@login_required
def reviewer_preliminary_findings_manage(request, pk):
    """
    توثيق تقرير النتائج الأولية للتقييم الخارجي بعد الزيارة وقبل المسودة النهائية.
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    if not has_access:
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('portal:reviewer_dashboard')

    report, created = ExternalReviewReport.objects.get_or_create(
        application=application,
        defaults={
            'draft_executive_summary': 'مسودة تقرير المراجعة الخارجية قيد الإعداد...',
            'draft_findings_per_standard': 'نتائج تقييم المعايير التفصيلية...',
        }
    )

    is_chair = bool(application.review_team and application.review_team.chairperson_id == request.user.id) or request.user.is_superuser

    if request.method == 'POST':
        report.preliminary_summary = request.POST.get('preliminary_summary', report.preliminary_summary)
        report.preliminary_strengths = request.POST.get('preliminary_strengths', report.preliminary_strengths)
        report.preliminary_gaps = request.POST.get('preliminary_gaps', report.preliminary_gaps)
        report.preliminary_critical_issues = request.POST.get('preliminary_critical_issues', report.preliminary_critical_issues)

        if 'preliminary_report_file' in request.FILES:
            report.preliminary_report_file = request.FILES['preliminary_report_file']

        action = request.POST.get('action', 'save_draft')
        if action == 'submit_preliminary':
            report.preliminary_submitted_date = timezone.now()
            messages.success(request, "تم اعتماد وتوثيق تقرير النتائج الأولية للتقييم الخارجي بنجاح.")
        else:
            messages.success(request, "تم حفظ مسودة النتائج الأولية بنجاح.")

        report.save()
        return redirect('accreditation:reviewer_preliminary_findings_manage', pk=application.pk)

    context = {
        'application': application,
        'report': report,
        'is_chair': is_chair,
    }
    return render(request, 'accreditation/reviewer_preliminary_findings.html', context)


# ==============================================================================
# سجل الوثائق الشامل للمقيم الخارجي (Inbound / Internal / Outbound Registry)
# ==============================================================================

@login_required
def reviewer_dossier_registry_view(request, pk):
    """
    سجل الوثائق والمخرجات الكامل لملف الاعتماد الأكاديمي:
    1. الوثائق الواردة للمقيم (Inbound Documents)
    2. وثائق العمل الداخلية للمحكمين (Internal Working Papers)
    3. الوثائق والتقارير الصادرة الرسمية (Outbound Reports)
    """
    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, is_chair_or_clean = _verify_reviewer_access_strict(request, application)

    if not has_access:
        messages.error(request, "غير مصرح لك بالوصول لهذا الطلب.")
        return redirect('portal:reviewer_dashboard')

    user = request.user
    is_chair = bool(application.review_team and application.review_team.chairperson_id == user.id) or user.is_superuser

    # 1. المخرجات والتقارير السبعة
    scores_count = IndicatorEvaluationScore.objects.filter(application=application, evaluator=user).count()
    desk_report = ReviewerDeskReport.objects.filter(application=application).first()
    clarifications = ReviewerClarificationRequest.objects.filter(application=application).order_by('-created_at')
    visit_minutes = ReviewerVisitMinutes.objects.filter(application=application).first()
    external_report = ExternalReviewReport.objects.filter(application=application).first()
    visit_schedule = SiteVisitSchedule.objects.filter(application=application).first()
    coi = application.coi_declarations.filter(reviewer=user).first()

    # 2. الشواهد والدراسة الذاتية الواردة
    evidences = application.evidences.all().order_by('-uploaded_at')
    self_study = getattr(application, 'self_study_report', None)

    context = {
        'application': application,
        'is_chair': is_chair,
        'coi': coi,
        'scores_count': scores_count,
        'desk_report': desk_report,
        'clarifications': clarifications,
        'visit_minutes': visit_minutes,
        'external_report': external_report,
        'visit_schedule': visit_schedule,
        'evidences': evidences,
        'self_study': self_study,
    }
    return render(request, 'accreditation/reviewer_dossier_registry.html', context)
