import logging
import os
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, HttpResponseNotAllowed, Http404, FileResponse
from django.contrib import messages
from django.utils import timezone
from django.urls import reverse

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ExternalReviewReport,
    FinalExternalEvaluationReport,
    IndicatorEvaluationScore,
    ConflictOfInterestDeclaration,
    ReviewerDeskReport,
    ReviewerClarificationRequest,
    ReviewerVisitMinutes,
    ReviewerTaskAssignment,
    EvidenceDocument,
    SelfStudyReport,
    SecretariatHubState,
)
from apps.site_visits.models import (
    SiteVisitSchedule,
    FacilityInspection,
    StakeholderInterview,
    AcademicAuditRecord,
)

logger = logging.getLogger(__name__)

LOCKED_DECISION_STATUSES = {
    ApplicationStatus.IN_COUNCIL_REVIEW,
    ApplicationStatus.FULL_ACCREDITATION,
    ApplicationStatus.CONDITIONAL_ACCREDITATION,
    ApplicationStatus.DENIED,
}


def get_stakeholder_back_nav(user, application):
    """
    Returns role-safe (back_url, back_label, viewer_role_badge) so that non-reviewer
    stakeholders (Secretariat, DG Evaluation, DG Accreditation, Board, University)
    never hit a 403 when clicking 'Return' on deliverable/registry screens.
    """
    if user.role == User.Roles.EXTERNAL_REVIEWER:
        team = getattr(application, 'review_team', None)
        is_chair = bool(team and team.chairperson_id == user.id)
        badge = 'رئيس فريق التقييم الخارجي' if is_chair else 'عضو فريق التقييم الخارجي'
        return reverse('accreditation:reviewer_hub'), 'العودة لبوابة المحكمين', badge
    if user.role == User.Roles.COUNCIL_SECRETARY:
        return '/accreditation/secretariat-hub/?section=3', 'العودة لبوابة سكرتارية الأمانة', 'سكرتارية الأمانة العامة'
    if user.role == User.Roles.DG_EVALUATION:
        return '/accreditation/dg-evaluation-hub/?section=3', 'العودة لبوابة مدير عام التقييم', 'مدير عام التقييم والمراجعة الخارجية'
    if user.role == User.Roles.DG_ACCREDITATION:
        return '/accreditation/dg-accreditation-hub/', 'العودة لبوابة مدير عام الاعتماد', 'مدير عام الاعتماد والتراخيص'
    if user.role == User.Roles.COUNCIL_SECRETARY_GENERAL:
        return '/accreditation/secgen-hub/', 'العودة لبوابة الأمين العام', 'أمين عام الأمانة العامة'
    if user.role in [User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN, User.Roles.BOARD_MEMBER]:
        return reverse('portal:council_dashboard'), 'العودة لبوابة مجلس الإدارة', user.get_role_display()
    if user.is_institution_rep:
        return reverse('accreditation:application_detail', args=[application.pk]), 'العودة لملف الطلب', user.get_role_display()
    return reverse('accreditation:application_detail', args=[application.pk]), 'العودة لملف الطلب', user.get_role_display()


def _verify_reviewer_access_strict(request, application):
    """
    التحقق الصارم من صلاحية الوصول لمخرجات وتقارير التقييم الخارجي.
    يعيد tuple من 4 قيم:
      (has_access, coi_and_dossier_ok, is_chair, is_panel_member)
    - أعضاء الأمانة/الإدارات/المجلس: وصول للاطلاع (read-only) ما عدا ADMIN/superuser.
    - المحكّم الخارجي: يُشترط انتماؤه لفريق الطلب + توجيه التكليف من السكرتارية (عدم وجوده في TEAM_ASSIGNED_AT_SEC)
      + توقيع إقرار النزاهة بلا تعارض (clean COI) + إرسال الملف من السكرتارية (dossier_dispatched_to_team).
    """
    user = request.user
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True, True, True, False

    if user.role in [
        User.Roles.DG_EVALUATION,
        User.Roles.DG_ACCREDITATION,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.BOARD_MEMBER,
    ]:
        return True, True, False, False

    review_team = getattr(application, 'review_team', None)
    if not review_team:
        return False, False, False, False

    is_chair = (review_team.chairperson_id == user.id)
    is_member = review_team.members.filter(user=user).exists()

    if not (is_chair or is_member):
        return False, False, False, False

    # Secretariat Central Broker Gate: hidden while TEAM_ASSIGNED_AT_SEC
    hub = getattr(application, 'secretariat_hub', None)
    if hub and hub.desk_status == SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC:
        return False, False, False, False

    # Strict Clean COI Check
    coi = application.coi_declarations.filter(reviewer=user, is_conflict_acknowledged=False).first()
    if not coi or not coi.signed_at:
        return True, False, is_chair, (is_member and not is_chair)

    # Strict Dossier Dispatched Check
    if not review_team.dossier_dispatched_to_team:
        return True, False, is_chair, (is_member and not is_chair)

    return True, True, is_chair, (is_member and not is_chair)


# ==============================================================================
# المخرج 2: تقرير المراجعة المكتبية الأولي (Preliminary Desk Review Report)
# ==============================================================================

@login_required
def reviewer_desk_report_manage(request, pk):
    """
    إعداد واعتماد تقرير المراجعة المكتبية الأولي لفريق التقييم الخارجي.
    - المسودة: متاحة لأعضاء الفريق ورئيسه (قراءة فقط للسكرتارية/مدير التقييم/المجلس).
    - الاعتماد والرفع الرسمي: محصور برئيس الفريق فقط -> يُحدّث القسم 3 بالسكرتارية ويُخطر السكرتارية حصراً.
    - مقفل نهائياً بعد الرفع الرسمي (SUBMITTED / APPROVED) أو صدور قرار المجلس.
    """
    from .views import _validate_uploaded_file
    from .phase2_views import get_council_secretary_users
    from .secretariat_hub_views import _log_sec_action

    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    if not has_access:
        return HttpResponseForbidden("غير مصرح لك بالوصول لملف هذا الطلب.")
    if not coi_and_dossier_ok:
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة وخلو المصلحة (COI) واستلام ملف التقييم الذاتي والشواهد من سكرتارية الأمانة العامة أولاً."
        )

    desk_report = ReviewerDeskReport.objects.filter(application=application).first()
    if not desk_report and (is_chair or is_panel_member):
        desk_report = ReviewerDeskReport.objects.create(
            application=application,
            author=request.user,
            scope_and_basic_data=f"طلب الاعتماد رقم: {application.application_number} - المؤسسة: {application.institution.name} - المسار: {application.get_track_display()}",
            received_documents_analysis="تم استلام تقرير دراسة التقييم الذاتي (SSR) وقائمة الشواهد والأدلة المرفوعة.",
            desk_findings="جاري فحص وتدقيق المؤشرات والمعايير مكتبياً...",
        )

    is_locked = bool(
        (desk_report and desk_report.status in [ReviewerDeskReport.ReportStatus.SUBMITTED, ReviewerDeskReport.ReportStatus.APPROVED])
        or application.status in LOCKED_DECISION_STATUSES
    )
    can_edit_desk_report = bool((is_chair or is_panel_member) and not is_locked)

    if request.method == 'POST':
        if not (is_chair or is_panel_member):
            return HttpResponseForbidden("تعديل تقرير المراجعة المكتبية الأولي محصور بأعضاء فريق التقييم الخارجي المكلف فقط.")
        if is_locked and not request.user.is_superuser:
            return HttpResponseForbidden("تقرير المراجعة المكتبية الأولي مرفوع ومقفل رسمياً ولا يمكن تعديله بعد الاعتماد.")

        action = request.POST.get('action', 'save_draft')
        if action == 'submit_to_secretariat' and not is_chair:
            return HttpResponseForbidden("صلاحية الرفع الرسمي لتقرير المراجعة المكتبية الأولي محصورة برئيس فريق التحكيم فقط.")

        if 'report_file' in request.FILES:
            ok_f, err_f = _validate_uploaded_file(request.FILES['report_file'])
            if not ok_f:
                messages.error(request, err_f)
                return redirect('accreditation:reviewer_desk_report_manage', pk=application.pk)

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
            desk_report.status = ReviewerDeskReport.ReportStatus.SUBMITTED
            desk_report.submitted_at = timezone.now()
            desk_report.save()

            # Sync Deliverable 2 into Unified Secretariat Central Hub (Section 3)
            hub = SecretariatHubState.for_app(application)
            hub.prelim_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['prelim_report_status', 'updated_at'])

            try:
                _log_sec_action(
                    section_number=3,
                    action_code='CHAIR_DESK_REPORT_SUBMITTED',
                    title=f"وصول تقرير المراجعة المكتبية الأولي (المخرج 2) للطلب ({application.application_number})",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                )
            except Exception:
                pass

            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول تقرير المراجعة المكتبية الأولي (المخرج 2): {application.institution.name}",
                    message=(
                        f"رفع رئيس فريق التقييم الخارجي ({request.user.get_full_name() or request.user.username}) "
                        f"تقرير المراجعة المكتبية الأولي (المخرج 2) للطلب ({application.application_number}). "
                        f"يُعرض التقرير في القسم الثالث بسكرتارية الأمانة لحفظه أو إرساله إلى مدير عام التقييم."
                    ),
                    url="/accreditation/secretariat-hub/?section=3",
                )

            record_audit_log(
                user=request.user,
                action='DESK_REPORT_SUBMITTED',
                target_model='ReviewerDeskReport',
                target_id=desk_report.pk,
                details=f"رفع تقرير المراجعة المكتبية الأولي للطلب ({application.application_number}) لسكرتارية الأمانة العامة (القسم 3)",
                request=request
            )
            messages.success(request, "تم اعتماد ورفع تقرير المراجعة المكتبية الأولي بنجاح إلى سكرتارية الأمانة العامة (القسم الثالث).")
        else:
            desk_report.save()
            messages.success(request, "تم حفظ مسودة تقرير المراجعة المكتبية الأولي بنجاح.")

        return redirect('accreditation:reviewer_desk_report_manage', pk=application.pk)

    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(request.user, application)
    context = {
        'application': application,
        'desk_report': desk_report,
        'is_chair': is_chair,
        'is_panel_member': is_panel_member,
        'can_edit_desk_report': can_edit_desk_report,
        'is_locked': is_locked,
        'review_team': getattr(application, 'review_team', None),
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/reviewer_desk_report.html', context)


# ==============================================================================
# المخرج 3: تقرير طلب الأدلة والاستفسارات الإضافية (Clarification Requests)
# ==============================================================================

@login_required
def reviewer_clarifications_manage(request, pk):
    """
    إدارة ومتابعة طلبات الأدلة والاستفسارات الإضافية بين فريق التحكيم والسكرتارية والمؤسسة:
    - إنشاء استفسار: أعضاء فريق التحكيم ورئيسه فقط (can_create_clarification).
    - إحالة الاستفسار للجامعة: سكرتارية الأمانة العامة فقط (can_forward_clarification).
    - الرد ورفع الدليل: ممثل المؤسسة/الكلية المعنية فقط (is_inst_rep).
    - إغلاق الاستفسار بعد الاستيفاء: رئيس الفريق فقط (can_close_clarification).
    """
    from .views import _verify_tenant_access

    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    is_inst_rep = bool(
        request.user.is_institution_rep and _verify_tenant_access(request, application)
    )

    if is_inst_rep:
        pass
    elif has_access:
        if not coi_and_dossier_ok:
            return HttpResponseForbidden(
                "يجب توقيع إقرار النزاهة وخلو المصلحة واستلام ملف التقييم الذاتي من السكرتارية أولاً."
            )
    else:
        return HttpResponseForbidden("غير مصرح لك بالوصول لاستفسارات هذا الطلب.")

    clarifications = ReviewerClarificationRequest.objects.filter(
        application=application
    ).select_related('indicator', 'requested_by').order_by('-created_at')

    can_create_clarification = bool(
        (is_chair or is_panel_member) and application.status not in LOCKED_DECISION_STATUSES
    )
    can_forward_clarification = bool(
        request.user.role == User.Roles.COUNCIL_SECRETARY or request.user.is_superuser
    )
    can_close_clarification = bool(
        is_chair and application.status not in LOCKED_DECISION_STATUSES
    )
    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(request.user, application)

    context = {
        'application': application,
        'clarifications': clarifications,
        'is_chair': is_chair,
        'is_panel_member': is_panel_member,
        'is_inst_rep': is_inst_rep,
        'can_create_clarification': can_create_clarification,
        'can_forward_clarification': can_forward_clarification,
        'can_close_clarification': can_close_clarification,
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/reviewer_clarifications.html', context)


@login_required
def reviewer_clarification_create(request, pk):
    """
    إنشاء طلب استفسار أو طلب دليل إضافي من قبل أحد أعضاء فريق التحكيم الملتزمين بـ COI بعد إرسال الملف.
    يُرسل إشعاراً فورياً لسكرتارية الأمانة العامة (القسم 2/3) لإحالته رسمياً للجامعة.
    """
    from .phase2_views import get_council_secretary_users
    from .secretariat_hub_views import _log_sec_action

    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    if not has_access or not coi_and_dossier_ok or not (is_chair or is_panel_member):
        return HttpResponseForbidden("غير مصرح لك بتقديم استفسارات لهذا الطلب قبل توقيع إقرار النزاهة واستلام الملف.")
    if application.status in LOCKED_DECISION_STATUSES:
        return HttpResponseForbidden("الملف مقفل بقرار المجلس ولا يمكن إنشاء استفسارات جديدة.")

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

        # Notify Unified Secretariat (Central Broker) to forward the clarification to the University
        try:
            _log_sec_action(
                section_number=3,
                action_code='REVIEWER_CLARIFICATION_CREATED',
                title=f"طلب دليل واستفسار إضافي (المخرج 3): {document_name} ({application.application_number})",
                actor=request.user,
                application=application,
                target_role=User.Roles.COUNCIL_SECRETARY,
            )
        except Exception:
            pass

        for sec in get_council_secretary_users():
            send_notification(
                user=sec,
                title=f"طلب دليل واستفسار إضافي (المخرج 3) من فريق التحكيم: {application.institution.name}",
                message=(
                    f"قدّم المحكّم ({request.user.get_full_name() or request.user.username}) طلب دليل/استفسار إضافي "
                    f"بعنوان ({document_name}) للطلب ({application.application_number}). يرجى مراجعته وإحالته رسمياً للجامعة للرد."
                ),
                url=f"/accreditation/{application.pk}/clarifications/",
            )

        record_audit_log(
            user=request.user,
            action='CLARIFICATION_REQUEST_CREATED',
            target_model='ReviewerClarificationRequest',
            target_id=clarification.pk,
            details=f"طلب إيضاح ودليل إضافي ({document_name}) لطلب الاعتماد ({application.application_number})",
            request=request
        )
        messages.success(request, f"تم إنشاء طلب الدليل الإضافي ({document_name}) وإشعار سكرتارية الأمانة العامة لإحالته للجامعة.")

    return redirect('accreditation:reviewer_clarifications_manage', pk=application.pk)


@login_required
def reviewer_clarification_forward_to_uni(request, pk):
    """
    إجراء حصري لسكرتارية الأمانة العامة (COUNCIL_SECRETARY):
    إحالة طلب الدليل/الاستفسار الإضافي رسمياً إلى المؤسسة التعليمية وإشعارها للرد.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not (request.user.role == User.Roles.COUNCIL_SECRETARY or request.user.is_superuser):
        return HttpResponseForbidden("إحالة طلبات الاستيضاح والأدلة الإضافية للمؤسسة محصورة بسكرتارية الأمانة العامة فقط.")

    from .phase1_views import get_university_decision_trio
    from .secretariat_hub_views import _log_sec_action

    clarification = get_object_or_404(ReviewerClarificationRequest.objects.select_related('application__institution'), pk=pk)
    app = clarification.application

    clarification.status = ReviewerClarificationRequest.RequestStatus.FORWARDED_TO_INSTITUTION
    clarification.save(update_fields=['status', 'updated_at'])

    try:
        _log_sec_action(
            section_number=2,
            action_code='SEC_FORWARDED_CLARIFICATION_TO_UNI',
            title=f"إحالة طلب الاستيضاح ({clarification.document_name}) إلى جامعة ({app.institution.name})",
            actor=request.user,
            application=app,
            target_role='UNIVERSITY',
        )
    except Exception:
        pass

    for recip in get_university_decision_trio(app):
        send_notification(
            user=recip,
            title=f"مطلوب رد وإيضاح إضافي على طلب الاعتماد ({app.application_number})",
            message=(
                f"أحالت سكرتارية الأمانة العامة طلب دليل/استفسار إضافي من فريق التقييم الخارجي بعنوان: "
                f"({clarification.document_name}). يرجى الدخول وتسجيل رد المؤسسة وإرفاق الوثيقة المطلوبة."
            ),
            url=f"/accreditation/{app.pk}/clarifications/",
        )

    record_audit_log(
        user=request.user,
        action='CLARIFICATION_FORWARDED_TO_INSTITUTION',
        target_model='ReviewerClarificationRequest',
        target_id=clarification.pk,
        details=f"إحالة طلب الاستيضاح ({clarification.document_name}) من السكرتارية إلى جامعة ({app.institution.name})",
        request=request,
    )
    messages.success(request, f"تمت إحالة طلب الدليل ({clarification.document_name}) وإشعار الجامعة رسمياً بنجاح.")
    return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)


@login_required
def reviewer_clarification_respond(request, pk):
    """
    تسجيل رد المؤسسة التعليمية ورفع الوثيقة المطلوبة على الاستفسار (بعزل تام على مستوى الجامعة والكلية).
    """
    from .views import _verify_tenant_access, _validate_uploaded_file

    clarification = get_object_or_404(ReviewerClarificationRequest, pk=pk)
    app = clarification.application

    is_allowed_inst = bool(
        request.user.is_superuser
        or (request.user.is_institution_rep and _verify_tenant_access(request, app))
    )
    if not is_allowed_inst:
        return HttpResponseForbidden("غير مصرح لك بالرد على هذا الاستفسار؛ الصلاحية محصورة بالمؤسسة أو الكلية المعنية فقط.")

    if clarification.status == ReviewerClarificationRequest.RequestStatus.SATISFIED:
        return HttpResponseForbidden("تم استيفاء وإغلاق هذا الاستفسار من رئيس الفريق ولا يمكن تعديل الرد.")

    if request.method == 'POST':
        response_text = request.POST.get('institution_response_text', '').strip()
        if not response_text:
            messages.error(request, "يرجى كتابة نص التوضيح أو الرد الرسمي.")
            return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)

        if 'response_attachment' in request.FILES:
            ok_f, err_f = _validate_uploaded_file(request.FILES['response_attachment'])
            if not ok_f:
                messages.error(request, err_f)
                return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)
            clarification.response_attachment = request.FILES['response_attachment']

        clarification.institution_response_text = response_text
        clarification.status = ReviewerClarificationRequest.RequestStatus.REPLIED
        clarification.replied_at = timezone.now()
        clarification.save()

        # Sync University reply into Secretariat Central Hub Section 2 (إدارة تقارير الجامعات)
        from .phase2_views import get_council_secretary_users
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
        team = getattr(app, 'review_team', None)
        if team and team.chairperson:
            send_notification(
                user=team.chairperson,
                title=f"تم استلام رد الجامعة على الاستفسار: {clarification.document_name}",
                message=f"قدمت مؤسسة ({app.institution.name}) ردها الرسمي على الاستفسار ({clarification.document_name}) للطلب ({app.application_number}).",
                url=f"/accreditation/{app.pk}/clarifications/",
            )

        record_audit_log(
            user=request.user,
            action='CLARIFICATION_REPLIED',
            target_model='ReviewerClarificationRequest',
            target_id=clarification.pk,
            details=f"رد الجامعة على طلب الإيضاح ({clarification.document_name}) لطلب ({app.application_number})",
            request=request
        )
        messages.success(request, "تم تسجيل وإرسال رد وإيضاحات المؤسسة بنجاح لسكرتارية الأمانة وفريق التقييم.")

    return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)


@login_required
def reviewer_clarification_close(request, pk):
    """
    إجراء حصري لرئيس فريق التقييم الخارجي (Chairperson ONLY):
    اعتماد استيفاء رد المؤسسة وإغلاق طلب الاستيضاح رسمياً (SATISFIED).
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    clarification = get_object_or_404(ReviewerClarificationRequest.objects.select_related('application'), pk=pk)
    app = clarification.application
    has_access, coi_and_dossier_ok, is_chair, _ = _verify_reviewer_access_strict(request, app)

    if not (has_access and coi_and_dossier_ok and is_chair):
        return HttpResponseForbidden("إغلاق واعتماد استيفاء طلبات الاستيضاح محصور برئيس فريق التقييم الخارجي فقط.")

    clarification.status = ReviewerClarificationRequest.RequestStatus.SATISFIED
    clarification.save(update_fields=['status', 'updated_at'])

    record_audit_log(
        user=request.user,
        action='CLARIFICATION_SATISFIED_CLOSED',
        target_model='ReviewerClarificationRequest',
        target_id=clarification.pk,
        details=f"اعتماد استيفاء وإغلاق طلب الاستيضاح ({clarification.document_name}) للطلب ({app.application_number})",
        request=request,
    )
    messages.success(request, f"تم اعتماد استيفاء وإغلاق الاستفسار ({clarification.document_name}) بنجاح.")
    return redirect('accreditation:reviewer_clarifications_manage', pk=app.pk)


# ==============================================================================
# المخرج 4: محضر ونتائج الزيارة الميدانية (Site Visit Findings & Minutes)
# ==============================================================================

@login_required
def reviewer_visit_minutes_manage(request, pk):
    """
    توثيق واعتماد محضر ونتائج الزيارة الميدانية.
    - تحرير وتوقيع ورفع المحضر الرسمي محصور برئيس فريق التقييم الخارجي فقط (بعد COI واستلام الملف).
    - مقفل نهائياً بعد التوقيع والرفع الرسمي (`is_signed_by_chair`) أو صدور قرار المجلس.
    """
    from .views import _validate_uploaded_file

    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    if not has_access:
        return HttpResponseForbidden("غير مصرح لك بالوصول لمحضر الزيارة الميدانية لهذا الطلب.")
    if not coi_and_dossier_ok:
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة وخلو المصلحة (COI) واستلام ملف التقييم الذاتي والشواهد أولاً."
        )

    schedule = SiteVisitSchedule.objects.filter(application=application).first()

    visit_minutes = ReviewerVisitMinutes.objects.filter(application=application).first()
    if not visit_minutes and is_chair:
        visit_minutes = ReviewerVisitMinutes.objects.create(
            application=application,
            visit_schedule=schedule,
            recorded_by=request.user,
            interviews_summary="تم تنفيذ المقابلات الميدانية المقررة مع قيادة المؤسسة والعمداء وأعضاء هيئة التدريس والطلبة.",
            facilities_inspected_summary="معاينة القاعات الدراسية، المعامل التخصصية، المكتبة المركزية، والمرافق المساندة.",
            audited_records_summary="فحص عينات عشوائية من الاختبارات، كشوف الدرجات، وملفات المقررات الدراسية.",
            field_observations="الملاحظات الميدانية المسجلة أثناء المعاينة المباشرة...",
        )

    is_locked = bool(
        (visit_minutes and visit_minutes.is_signed_by_chair)
        or application.status in LOCKED_DECISION_STATUSES
    )
    can_edit_minutes = bool(is_chair and not is_locked)

    if request.method == 'POST':
        if not is_chair:
            return HttpResponseForbidden("تحرير وتوقيع ورفع محضر الزيارة الميدانية الرسمي محصور برئيس فريق التقييم الخارجي فقط.")
        if is_locked and not request.user.is_superuser:
            return HttpResponseForbidden("محضر الزيارة الميدانية موقّع ومقفل رسمياً ولا يمكن تعديله بعد الاعتماد.")

        if 'minutes_document_file' in request.FILES:
            ok_f, err_f = _validate_uploaded_file(request.FILES['minutes_document_file'])
            if not ok_f:
                messages.error(request, err_f)
                return redirect('accreditation:reviewer_visit_minutes_manage', pk=application.pk)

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
            visit_minutes.is_signed_by_chair = True
            visit_minutes.is_submitted_to_council = True
            visit_minutes.submitted_at = timezone.now()
            visit_minutes.save()

            # Sync Stage 4 Site Visit Minutes & Evidences into Secretariat Central Hub Section 3
            from .phase2_views import get_council_secretary_users
            from .secretariat_hub_views import _log_sec_action
            hub = SecretariatHubState.for_app(application)
            hub.site_visit_evidence_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['site_visit_evidence_status', 'updated_at'])
            try:
                _log_sec_action(
                    section_number=3,
                    action_code='CHAIR_VISIT_MINUTES_SIGNED',
                    title=f"وصول شواهد ومحضر الزيارة الميدانية الموقّع (المخرج 4) للطلب ({application.application_number})",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                )
            except Exception:
                pass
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
            messages.success(request, "تم اعتماد وتوقيع محضر الزيارة الميدانية ورفعه رسمياً إلى سكرتارية الأمانة العامة (القسم الثالث).")
        else:
            visit_minutes.save()
            messages.success(request, "تم حفظ بيانات وملاحظات محضر الزيارة الميدانية بنجاح.")

        return redirect('accreditation:reviewer_visit_minutes_manage', pk=application.pk)

    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(request.user, application)
    context = {
        'application': application,
        'schedule': schedule,
        'visit_minutes': visit_minutes,
        'is_chair': is_chair,
        'can_edit_minutes': can_edit_minutes,
        'is_locked': is_locked,
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/reviewer_visit_minutes.html', context)


# ==============================================================================
# المخرج 5: تقرير النتائج الأولية للتقييم الخارجي (Preliminary Findings Report)
# ==============================================================================

@login_required
def reviewer_preliminary_findings_manage(request, pk):
    """
    توثيق تقرير النتائج الأولية للتقييم الخارجي بعد الزيارة وقبل المسودة النهائية.
    - التحرير والاعتماد محصور برئيس فريق التقييم الخارجي فقط.
    - مقفل بعد الاعتماد (`preliminary_submitted_date`) أو صدور قرار المجلس، ويُخطر السكرتارية (القسم 3) ويسجل AuditLog.
    """
    from .views import _validate_uploaded_file
    from .phase2_views import get_council_secretary_users
    from .secretariat_hub_views import _log_sec_action

    application = get_object_or_404(AccreditationApplication, pk=pk)
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    if not has_access:
        return HttpResponseForbidden("غير مصرح لك بالوصول لتقرير النتائج الأولية لهذا الطلب.")
    if not coi_and_dossier_ok:
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة وخلو المصلحة (COI) واستلام ملف التقييم الذاتي والشواهد أولاً."
        )

    report = ExternalReviewReport.objects.filter(application=application).first()
    if not report and is_chair:
        report = ExternalReviewReport.objects.create(
            application=application,
            draft_executive_summary='مسودة تقرير المراجعة الخارجية قيد الإعداد...',
            draft_findings_per_standard='نتائج تقييم المعايير التفصيلية...',
        )

    is_locked = bool(
        (report and report.preliminary_submitted_date is not None)
        or application.status in LOCKED_DECISION_STATUSES
    )
    can_edit_preliminary = bool(is_chair and not is_locked)

    if request.method == 'POST':
        if not is_chair:
            return HttpResponseForbidden("تحرير واعتماد تقرير النتائج الأولية للتقييم الخارجي محصور برئيس فريق التقييم الخارجي فقط.")
        if is_locked and not request.user.is_superuser:
            return HttpResponseForbidden("تقرير النتائج الأولية معتمد ومقفل رسمياً ولا يمكن تعديله بعد الاعتماد.")

        if 'preliminary_report_file' in request.FILES:
            ok_f, err_f = _validate_uploaded_file(request.FILES['preliminary_report_file'])
            if not ok_f:
                messages.error(request, err_f)
                return redirect('accreditation:reviewer_preliminary_findings_manage', pk=application.pk)

        report.preliminary_summary = request.POST.get('preliminary_summary', report.preliminary_summary)
        report.preliminary_strengths = request.POST.get('preliminary_strengths', report.preliminary_strengths)
        report.preliminary_gaps = request.POST.get('preliminary_gaps', report.preliminary_gaps)
        report.preliminary_critical_issues = request.POST.get('preliminary_critical_issues', report.preliminary_critical_issues)

        if 'preliminary_report_file' in request.FILES:
            report.preliminary_report_file = request.FILES['preliminary_report_file']

        action = request.POST.get('action', 'save_draft')
        if action == 'submit_preliminary':
            report.preliminary_submitted_date = timezone.now()
            report.save()

            # Sync into Secretariat Hub Section 3 + AuditLog + Exclusive Secretariat Notification
            hub = SecretariatHubState.for_app(application)
            if hub.prelim_report_status == SecretariatHubState.ExternalReportBrokerStatus.NONE:
                hub.prelim_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
                hub.save(update_fields=['prelim_report_status', 'updated_at'])

            try:
                _log_sec_action(
                    section_number=3,
                    action_code='CHAIR_PRELIMINARY_FINDINGS_SUBMITTED',
                    title=f"اعتماد تقرير النتائج الأولية للتقييم الخارجي (المخرج 5) للطلب ({application.application_number})",
                    actor=request.user,
                    application=application,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                )
            except Exception:
                pass

            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"اعتماد تقرير النتائج الأولية (المخرج 5): {application.institution.name}",
                    message=(
                        f"اعتمد رئيس فريق التقييم الخارجي ({request.user.get_full_name() or request.user.username}) "
                        f"تقرير النتائج الأولية (المخرج 5) للطلب ({application.application_number}). "
                        f"يُعرض في القسم الثالث بسكرتارية الأمانة العامة."
                    ),
                    url="/accreditation/secretariat-hub/?section=3",
                )

            record_audit_log(
                user=request.user,
                action='PRELIMINARY_FINDINGS_SUBMITTED',
                target_model='ExternalReviewReport',
                target_id=report.pk,
                details=f"اعتماد وتوثيق تقرير النتائج الأولية (المخرج 5) للطلب ({application.application_number})",
                request=request,
            )
            messages.success(request, "تم اعتماد وتوثيق تقرير النتائج الأولية وإشعار سكرتارية الأمانة العامة (القسم الثالث) بنجاح.")
        else:
            report.save()
            messages.success(request, "تم حفظ مسودة النتائج الأولية بنجاح.")

        return redirect('accreditation:reviewer_preliminary_findings_manage', pk=application.pk)

    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(request.user, application)
    context = {
        'application': application,
        'report': report,
        'is_chair': is_chair,
        'can_edit_preliminary': can_edit_preliminary,
        'is_locked': is_locked,
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/reviewer_preliminary_findings.html', context)


# ==============================================================================
# تنزيل آمن محمي بالصلاحيات وسجل التدقيق لمرفقات المخرجات السبعة (DR-5)
# ==============================================================================

@login_required
def reviewer_deliverable_download(request, doc_kind, pk):
    """
    Secure RBAC/COI/Audit-logged file download for all 7 External Review deliverable attachments:
      - desk_report (ReviewerDeskReport.report_file)
      - clarification (ReviewerClarificationRequest.response_attachment)
      - visit_minutes (ReviewerVisitMinutes.minutes_document_file)
      - preliminary_findings (ExternalReviewReport.preliminary_report_file)
      - institution_reply (ExternalReviewReport.institution_reply_file)
      - final_report (FinalExternalEvaluationReport.report_pdf_file)
      - task_attachment (ReviewerTaskAssignment.member_attachment)
    """
    from .views import _verify_tenant_access

    file_field = None
    application = None
    target_model = ''
    allow_institution = False

    if doc_kind == 'desk_report':
        obj = get_object_or_404(ReviewerDeskReport.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.report_file
        target_model = 'ReviewerDeskReport'
    elif doc_kind == 'clarification':
        obj = get_object_or_404(ReviewerClarificationRequest.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.response_attachment
        target_model = 'ReviewerClarificationRequest'
        allow_institution = True
    elif doc_kind == 'visit_minutes':
        obj = get_object_or_404(ReviewerVisitMinutes.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.minutes_document_file
        target_model = 'ReviewerVisitMinutes'
    elif doc_kind == 'preliminary_findings':
        obj = get_object_or_404(ExternalReviewReport.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.preliminary_report_file
        target_model = 'ExternalReviewReport'
    elif doc_kind == 'institution_reply':
        obj = get_object_or_404(ExternalReviewReport.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.institution_reply_file
        target_model = 'ExternalReviewReport'
        allow_institution = True
    elif doc_kind == 'final_report':
        obj = get_object_or_404(FinalExternalEvaluationReport.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.report_pdf_file
        target_model = 'FinalExternalEvaluationReport'
        allow_institution = True
    elif doc_kind == 'task_attachment':
        obj = get_object_or_404(ReviewerTaskAssignment.objects.select_related('application'), pk=pk)
        application = obj.application
        file_field = obj.member_attachment
        target_model = 'ReviewerTaskAssignment'
    else:
        raise Http404("نوع الوثيقة غير معروف.")

    # Authorization Check
    is_authorized = False
    if request.user.is_institution_rep:
        if allow_institution and _verify_tenant_access(request, application):
            is_authorized = True
    else:
        has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)
        if has_access and coi_and_dossier_ok:
            if doc_kind == 'task_attachment' and is_panel_member and obj.assigned_to_id != request.user.id:
                is_authorized = False
            else:
                is_authorized = True

    if not is_authorized:
        return HttpResponseForbidden("غير مصرح لك بتحميل هذه الوثيقة (تتطلب صلاحية الدور وتوقيع النزاهة وإرسال الملف).")

    if not file_field or not os.path.exists(file_field.path):
        raise Http404("الملف المرفق غير متوفر على الخادم.")

    record_audit_log(
        user=request.user,
        action='DELIVERABLE_FILE_DOWNLOADED',
        target_model=target_model,
        target_id=pk,
        details=f"تحميل مرفق المخرج ({doc_kind}) للطلب ({application.application_number})",
        request=request,
    )
    return FileResponse(
        open(file_field.path, 'rb'),
        as_attachment=(request.GET.get('inline') != '1'),
        filename=os.path.basename(file_field.path),
    )


# ==============================================================================
# سجل الوثائق الشامل للمقيم الخارجي (Inbound / Internal / Outbound Registry)
# ==============================================================================

@login_required
def reviewer_dossier_registry_view(request, pk):
    """
    سجل الوثائق والمخرجات الكامل لملف الاعتماد الأكاديمي (3 خزائن + تسلسل زمني للمخرجات السبعة).
    متوافق بالكامل مع صلاحيات رئيس الفريق، عضو الفريق، السكرتارية الموحدة، مدير عام التقييم، ومجلس الإدارة.
    """
    from .phase2_views import is_initial_visit_plan_dispatched_to_chair

    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'college', 'program__college', 'review_team__chairperson', 'secretariat_hub'
        ),
        pk=pk,
    )
    has_access, coi_and_dossier_ok, is_chair, is_panel_member = _verify_reviewer_access_strict(request, application)

    if not has_access:
        return HttpResponseForbidden("غير مصرح لك بالوصول لسجل وثائق هذا الطلب.")
    if not coi_and_dossier_ok:
        return HttpResponseForbidden(
            "لا يمكن استعراض سجل الوثائق والشواهد قبل توقيع إقرار النزاهة وخلو المصلحة (COI) وإرسال الملف من سكرتارية الأمانة العامة."
        )

    user = request.user
    is_reviewer_user = (user.role == User.Roles.EXTERNAL_REVIEWER)
    is_council_viewer = not is_reviewer_user

    # 1. المخرجات والتقارير السبعة + التقرير النهائي (12 قسماً)
    scores_count = (
        IndicatorEvaluationScore.objects.filter(application=application, evaluator=user).count()
        if is_reviewer_user
        else IndicatorEvaluationScore.objects.filter(application=application).count()
    )
    desk_report = ReviewerDeskReport.objects.filter(application=application).first()
    clarifications = ReviewerClarificationRequest.objects.filter(application=application).order_by('-created_at')
    visit_minutes = ReviewerVisitMinutes.objects.filter(application=application).first()
    external_report = ExternalReviewReport.objects.filter(application=application).first()
    final_evaluation_report = FinalExternalEvaluationReport.objects.filter(application=application).first()
    visit_schedule = SiteVisitSchedule.objects.filter(application=application).first()
    visit_plan_ready = is_initial_visit_plan_dispatched_to_chair(application)
    hub = getattr(application, 'secretariat_hub', None)

    # 2. إقرارات النزاهة (للمحكم الشخصي + إحصائية الفريق للسكرتارية/مدير التقييم)
    coi = application.coi_declarations.filter(reviewer=user).first() if is_reviewer_user else None
    coi_is_clean = bool(coi and coi.signed_at and not coi.is_conflict_acknowledged)
    team = getattr(application, 'review_team', None)
    team_user_ids = set()
    if team:
        if team.chairperson_id:
            team_user_ids.add(team.chairperson_id)
        team_user_ids.update(team.members.values_list('user_id', flat=True))
    team_total_members = len(team_user_ids)
    coi_clean_count = application.coi_declarations.filter(
        reviewer_id__in=team_user_ids, is_conflict_acknowledged=False
    ).count() if team_user_ids else 0

    # 3. سجلات الزيارة الميدانية الفعلية (مرافق، مقابلات، تدقيق أكاديمي)
    facilities_count = visit_schedule.facility_inspections.count() if visit_schedule else 0
    interviews_count = visit_schedule.interviews.count() if visit_schedule else 0
    audits_count = visit_schedule.academic_audits.count() if visit_schedule else 0

    # 4. تكليفات وتقارير أعضاء الفريق (Working Papers)
    all_tasks_qs = ReviewerTaskAssignment.objects.filter(application=application)
    team_tasks_count = all_tasks_qs.count()
    submitted_tasks_count = all_tasks_qs.filter(
        status__in=[ReviewerTaskAssignment.TaskStatus.SUBMITTED, ReviewerTaskAssignment.TaskStatus.ACCEPTED]
    ).count()
    my_tasks_count = all_tasks_qs.filter(assigned_to=user).count() if is_panel_member else team_tasks_count

    # 5. الشواهد والدراسة الذاتية الواردة
    evidences = application.evidences.all().order_by('-uploaded_at')
    self_study = getattr(application, 'self_study_report', None)

    # 6. اكتمال المخرج 7 (المسار الحديث 12 قسماً أو النموذج القديم)
    is_final_report_submitted = bool(
        (final_evaluation_report and final_evaluation_report.workflow_stage != FinalExternalEvaluationReport.WorkflowStep.DRAFT)
        or (external_report and external_report.final_submitted_to_council_date)
    )

    back_url, back_label, viewer_role_badge = get_stakeholder_back_nav(user, application)

    context = {
        'application': application,
        'is_chair': is_chair,
        'is_panel_member': is_panel_member,
        'is_reviewer_user': is_reviewer_user,
        'is_council_viewer': is_council_viewer,
        'coi': coi,
        'coi_is_clean': coi_is_clean,
        'team_total_members': team_total_members,
        'coi_clean_count': coi_clean_count,
        'scores_count': scores_count,
        'desk_report': desk_report,
        'clarifications': clarifications,
        'visit_minutes': visit_minutes,
        'external_report': external_report,
        'final_evaluation_report': final_evaluation_report,
        'is_final_report_submitted': is_final_report_submitted,
        'visit_schedule': visit_schedule,
        'visit_plan_ready': visit_plan_ready,
        'facilities_count': facilities_count,
        'interviews_count': interviews_count,
        'audits_count': audits_count,
        'team_tasks_count': team_tasks_count,
        'submitted_tasks_count': submitted_tasks_count,
        'my_tasks_count': my_tasks_count,
        'evidences': evidences,
        'self_study': self_study,
        'hub': hub,
        'back_url': back_url,
        'back_label': back_label,
        'viewer_role_badge': viewer_role_badge,
    }
    return render(request, 'accreditation/reviewer_dossier_registry.html', context)
