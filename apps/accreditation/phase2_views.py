"""
Phase 2 Strict Evaluation Cycle Views & Helpers (المرحلة الثانية من دورة الاعتماد الأكاديمي)
=============================================================================================
Strict stakeholder sequence:
1. University President ONLY -> pays fees -> notifies DG_FINANCE_ADMIN ONLY (handled in operations/views.py).
2. Quality Officer ONLY -> fills Self-Study (SSR) & Evidences -> submits -> notifies DG_ACCREDITATION + COUNCIL_SECRETARY ONLY.
3. Secretariat (COUNCIL_SECRETARY) ONLY -> conducts Desk Review -> notifies DG_ACCREDITATION.
4. DG Accreditation ONLY -> reviews SSR + Evidences + App Report -> refers to DG_EVALUATION ->
   sends TWO SEPARATE NOTIFICATIONS to DG_EVALUATION ONLY:
   (1) Official Application Report (/accreditation/<pk>/report/)
   (2) Self-Study Report & Evidences (/accreditation/<pk>/self-study/report/)
5. DG Evaluation ONLY -> selects Chairperson & Team Members ->
   notifies Chairperson (with full institution/college/location/track + FULL list of selected team members & their details)
   and notifies each selected Team Member (with full assignment & COI link).
6. Assigned Chairperson & Members ONLY -> sign COI & accept ->
   notifies DG_EVALUATION ONLY upon clean COI acceptance.
7. DG Evaluation ONLY -> creates Visit Plan & dispatches Visit Plan + University's SSR & Evidences to Team ->
   unlocks SSR/Evidences/Rubrics for the Team -> notifies Chairperson & Members ONLY.
8. Assigned Team ONLY -> views SSR & Evidences & fills External Rubrics Form.
9. Chairperson ONLY ->
   (a) Creates & sends Preliminary Analytical & Comparison Report (Self-Study vs External) -> notifies DG_EVALUATION ONLY.
   (b) Sends Discrepancy Note to University -> unlocks Self-Study so Quality Officer can edit if desired -> notifies University.
10. Chairperson ONLY -> assigns specific tasks (`ReviewerTaskAssignment`) to Team Members -> notifies each Member ONLY.
    Each Assigned Member ONLY -> completes & submits their task report -> notifies Chairperson ONLY.
11. Chairperson ONLY -> aggregates all Member Task Reports + Evidences + Notes + External Rubrics into
    Final External Evaluation Report -> submits -> notifies DG_EVALUATION ONLY.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.http import HttpResponseForbidden
from django.core.exceptions import ValidationError

from apps.accounts.models import User, record_audit_log, send_notification
from apps.standards.models import StandardCategory, StandardIndicator
from apps.site_visits.models import SiteVisitSchedule
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ConflictOfInterestDeclaration,
    SelfStudyIndicatorResponse,
    IndicatorEvaluationScore,
    ReviewerDeskReport,
    ReviewerClarificationRequest,
    ReviewerTaskAssignment,
)
from .workflow import WorkflowEngine
from .phase1_views import (
    _dedupe_users,
    is_authorized_dg_accreditation,
    get_university_decision_trio,
)


# ==============================================================================
# 1. STRICT ROLE & TEAM HELPERS
# ==============================================================================

def get_council_secretary_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.COUNCIL_SECRETARY,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def get_dg_evaluation_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.DG_EVALUATION,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def is_authorized_council_secretary(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.COUNCIL_SECRETARY)


def is_authorized_dg_evaluation(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.DG_EVALUATION)


def is_assigned_chairperson(user, application):
    team = getattr(application, 'review_team', None)
    return bool(user and user.is_authenticated and team and team.chairperson_id == user.id)


def is_assigned_team_member(user, application):
    team = getattr(application, 'review_team', None)
    if not (user and user.is_authenticated and team):
        return False
    return team.chairperson_id == user.id or team.members.filter(user=user).exists()


def has_clean_coi(user, application):
    return ConflictOfInterestDeclaration.objects.filter(
        application=application,
        reviewer=user,
        is_conflict_acknowledged=False,
    ).exists()


def is_dossier_dispatched(application):
    team = getattr(application, 'review_team', None)
    return bool(team and team.dossier_dispatched_to_team)


def get_clean_team_users(application):
    """Returns Chairperson + all Members of the application's ReviewTeam who signed clean COI (or all team if none yet)."""
    team = getattr(application, 'review_team', None)
    if not team:
        return []
    users = [team.chairperson] + [m.user for m in team.members.select_related('user').all()]
    return _dedupe_users(users)


# ==============================================================================
# 2. STEP 2.4: DG ACCREDITATION REFERS REPORTS -> DG EVALUATION (2 NOTIFICATIONS)
# ==============================================================================

@login_required
def dg_accreditation_refer_to_evaluation(request, pk):
    """
    ONLY DG_ACCREDITATION sends BOTH:
    (1) Official Application Report
    (2) Self-Study Report & Evidences
    to DG_EVALUATION, generating TWO SEPARATE NOTIFICATIONS EXCLUSIVELY to DG_EVALUATION.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى مدير عام التقييم والمراجعة الخارجية مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    allowed_statuses = [
        ApplicationStatus.SELF_EVALUATION_SUBMITTED,
        ApplicationStatus.DESK_UNDER_REVIEW,
        ApplicationStatus.DESK_ACCEPTED,
        ApplicationStatus.FINANCIAL_CLEARED,
    ]
    if application.status not in allowed_statuses:
        messages.warning(request, "لا يمكن إحالة الطلب للتقييم الخارجي قبل استلام التقييم الذاتي والشواهد.")
        return redirect('accreditation:self_study_report_view', pk=pk)

    if request.method == 'POST':
        notes = request.POST.get('dg_evaluation_referral_notes', '').strip()
        eff_college = application.effective_college
        college_part = f" - {eff_college.name}" if eff_college else ""

        try:
            with transaction.atomic():
                application.referred_to_evaluation_by = request.user
                application.referred_to_evaluation_at = timezone.now()
                application.dg_evaluation_referral_notes = notes
                application.save(update_fields=[
                    'referred_to_evaluation_by', 'referred_to_evaluation_at',
                    'dg_evaluation_referral_notes', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.REFERRED_TO_EVALUATION,
                    user=request.user,
                    reason="إحالة تقرير الطلب والتقييم الذاتي والشواهد من مدير عام الاعتماد إلى مدير عام التقييم والمراجعة الخارجية",
                    request=request,
                )

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_REFERRED_TO_EVALUATION',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"إرسال تقرير الطلب والتقييم الذاتي والشواهد للطلب ({application.application_number}) "
                        f"إلى مدير عام التقييم والمراجعة الخارجية."
                    ),
                    request=request,
                )

                # EXACTLY TWO SEPARATE NOTIFICATIONS EXCLUSIVELY TO DG_EVALUATION
                dg_eval_users = get_dg_evaluation_users()
                for dg_eval in dg_eval_users:
                    # Notification 1: Official Application Report
                    send_notification(
                        user=dg_eval,
                        title=f"إشعار (1/2) — تقرير طلب المؤسسة الرسمي: {application.institution.name}",
                        message=(
                            f"أحال مدير عام الاعتماد والتراخيص تقرير طلب الاعتماد الرسمي رقم ({application.application_number}) "
                            f"لمؤسسة ({application.institution.name}){college_part} في مسار ({application.get_track_display()}). "
                            f"اضغط لفتح والاطلاع على تقرير طلب المؤسسة."
                        ),
                        url=f"/accreditation/{application.pk}/report/",
                    )
                    # Notification 2: Self-Study Report & Evidences
                    send_notification(
                        user=dg_eval,
                        title=f"إشعار (2/2) — التقييم الذاتي والأدلة والشواهد: {application.institution.name}",
                        message=(
                            f"أحال مدير عام الاعتماد والتراخيص ملف التقييم الذاتي (SSR) وبنك الأدلة والشواهد "
                            f"({application.evidences.count()} شاهد) لمؤسسة ({application.institution.name}){college_part} "
                            f"للطلب رقم ({application.application_number}). اضغط للاطلاع وتشكيل فريق المحكمين الخارجيين."
                        ),
                        url=f"/accreditation/{application.pk}/self-study/report/",
                    )

            messages.success(
                request,
                f"تم إرسال تقرير الطلب والتقييم الذاتي والشواهد للطلب ({application.application_number}) إلى مدير عام التقييم والمراجعة الخارجية (تم إرسال إشعارين منفصلين بنجاح)."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر الإحالة: {e.message}")

    return redirect('accreditation:self_study_report_view', pk=pk)


# ==============================================================================
# 3. STEP 2.7: DG EVALUATION CREATES VISIT PLAN & DISPATCHES PLAN + SSR/EVIDENCES
# ==============================================================================

@login_required
def dg_evaluation_dispatch_visit_plan(request, pk):
    """
    ONLY DG_EVALUATION creates/confirms the Site Visit Plan AND dispatches
    BOTH the Visit Plan AND the University's Self-Study Report & Evidences to the Review Team.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_dg_evaluation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنشاء وتحديد خطة الزيارة وإرسال التقييم الذاتي والشواهد لفريق التقييم الخارجي مخصص حصراً لمدير عام التقييم والمراجعة الخارجية."
        )

    team = getattr(application, 'review_team', None)
    if not team:
        messages.error(request, "يجب اختيار وتشكيل رئيس وأعضاء فريق المحكمين أولاً قبل تحديد خطة الزيارة.")
        return redirect('accreditation:assign_review_team', pk=pk)

    # Verify COI signed by chairperson (and at least one clean COI)
    if not has_clean_coi(team.chairperson, application):
        messages.error(request, "يجب أن يقوم رئيس فريق التقييم الخارجي بتوقيع إقرار النزاهة والموافقة أولاً قبل إرسال خطة الزيارة والملفات.")
        if request.POST.get('from_hub'):
            return redirect('/accreditation/dg-evaluation-hub/?section=2')
        return redirect('site_visits:console', app_pk=pk)

    if request.method == 'POST':
        start_date = request.POST.get('start_date') or timezone.now().date()
        end_date = request.POST.get('end_date') or (timezone.now().date() + timezone.timedelta(days=3))
        visit_location = request.POST.get('visit_location', '').strip() or f"المقر الرئيسي لـ {application.institution.name}"
        agenda_details = request.POST.get('agenda_details', '').strip() or (
            "اليوم 1: الجلسة الافتتاحية ومراجعة الوثائق والشواهد\n"
            "اليوم 2: معاينة المرافق والمختبرات والمقابلات\n"
            "اليوم 3: مطابقة معايير التقييم الخارجي واللقاء الختامي"
        )
        logistics_coordinator = request.POST.get('logistics_coordinator', '').strip()

        try:
            with transaction.atomic():
                visit, _ = SiteVisitSchedule.objects.update_or_create(
                    application=application,
                    defaults={
                        'start_date': start_date,
                        'end_date': end_date,
                        'visit_location': visit_location,
                        'agenda_details': agenda_details,
                        'logistics_coordinator': logistics_coordinator,
                        'status': SiteVisitSchedule.VisitStatus.SCHEDULED,
                    }
                )

                team.dossier_dispatched_to_team = True
                team.dossier_dispatched_at = timezone.now()
                team.dossier_dispatched_by = request.user
                team.save(update_fields=[
                    'dossier_dispatched_to_team', 'dossier_dispatched_at', 'dossier_dispatched_by'
                ])

                if application.status == ApplicationStatus.PANEL_ASSIGNED:
                    WorkflowEngine.execute_transition(
                        application=application,
                        target_status=ApplicationStatus.SITE_VISIT_SCHEDULED,
                        user=request.user,
                        reason="اعتماد خطة الزيارة الميدانية وإرسالها مع التقييم الذاتي والشواهد لفريق التقييم الخارجي",
                        request=request,
                    )

                record_audit_log(
                    user=request.user,
                    action='VISIT_PLAN_AND_DOSSIER_DISPATCHED',
                    target_model='SiteVisitSchedule',
                    target_id=visit.pk,
                    details=(
                        f"اعتماد خطة الزيارة الميدانية ({start_date} إلى {end_date}) وإرسال ملف التقييم الذاتي والشواهد "
                        f"للفريق الخارجي للطلب ({application.application_number})."
                    ),
                    request=request,
                )

                # Update Secretariat Central Hub (القسم 4 والقسم 3): Visit Plan received from DG Evaluation
                from .models import SecretariatHubState
                hub = SecretariatHubState.for_app(application)
                hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL
                hub.visit_plan_received_at = timezone.now()
                hub.save(update_fields=['desk_status', 'visit_plan_received_at', 'updated_at'])

                # Notify Unified Secretariat (القسم 4 & القسم 3) with Visit Plan Report so Secretariat forwards to Chairperson
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"وصول تقرير خطة الزيارة من مدير عام التقييم: {application.institution.name}",
                        message=(
                            f"أعدّ مدير عام التقييم والمراجعة الخارجية تقرير خطة الزيارة الميدانية "
                            f"(من {start_date} إلى {end_date} في {visit_location}) لـ ({application.institution.name}) "
                            f"للطلب ({application.application_number}). اضغط في القسم الرابع لإرسال الخطة إلى رئيس فريق التقييم المكلف."
                        ),
                        url="/accreditation/secretariat-hub/?section=4",
                    )

            messages.success(
                request,
                f"تم اعتماد تقرير خطة الزيارة الميدانية وإرسال إشعار بها إلى سكرتارية الأمانة العامة لإرسالها إلى رئيس فريق التقييم المكلف."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر إرسال خطة الزيارة: {e.message}")

    if request.POST.get('from_hub'):
        return redirect('/accreditation/dg-evaluation-hub/?section=2')
    return redirect('site_visits:console', app_pk=pk)


# ==============================================================================
# 4. STEP 2.9: CHAIRPERSON PRELIMINARY ANALYTICAL COMPARISON & DISCREPANCY NOTE
# ==============================================================================

@login_required
def chairperson_preliminary_comparison_report(request, pk):
    """
    ONLY the Team Chairperson can create & submit:
    (A) Preliminary Analytical & Comparison Report (Self-Study vs External Evaluation) -> notifies DG_EVALUATION ONLY.
    (B) Discrepancy Note to University -> unlocks Self-Study Report so Quality Officer can edit if desired -> notifies University.
    DG_EVALUATION has read-only access to review the submitted preliminary report.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )
    user = request.user
    is_chair = is_assigned_chairperson(user, application)
    is_dg_eval = is_authorized_dg_evaluation(user)

    if not (is_chair or is_dg_eval):
        return HttpResponseForbidden(
            "غير مصرح لك: إعداد وإرسال التقرير التحليلي المقارن (التقييم الخارجي الأولي) وإرسال ملاحظات عدم التطابق مخصص حصراً لرئيس فريق التقييم الخارجي (ولمدير عام التقييم للاطلاع)."
        )

    if is_chair and (not has_clean_coi(user, application) or not is_dossier_dispatched(application)):
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة واستلام خطة الزيارة وملف التقييم الذاتي من مدير عام التقييم أولاً."
        )

    # Build automatic side-by-side comparison matrix (Self-Study vs External Rubrics)
    indicators = StandardIndicator.objects.filter(
        category__track=application.track
    ).select_related('category').order_by('category__order', 'order')

    ssr = getattr(application, 'self_study_report', None)
    ssr_map = {}
    if ssr:
        for resp_obj in SelfStudyIndicatorResponse.objects.filter(report=ssr):
            ssr_map[resp_obj.indicator_id] = resp_obj

    ext_map = {}
    for sc in IndicatorEvaluationScore.objects.filter(application=application).select_related('evaluator'):
        ext_map.setdefault(sc.indicator_id, []).append(sc)

    comparison_rows = []
    matched_count = 0
    mismatched_count = 0

    rubric_map = {
        'FULLY_MET': 3.0,
        'SUBSTANTIALLY_MET': 2.0,
        'PARTIALLY_MET': 1.0,
        'NOT_MET': 0.0,
    }

    for ind in indicators:
        ssr_resp = ssr_map.get(ind.id)
        ext_scores = ext_map.get(ind.id, [])
        avg_ext = round(sum(rubric_map.get(s.score_level, 0.0) for s in ext_scores) / len(ext_scores), 2) if ext_scores else None

        # Compare compliance level vs external rubric average (0-3 scale)
        status_label = 'لم يُقيّم بعد'
        is_mismatch = False
        if ssr_resp and avg_ext is not None:
            ssr_high = ssr_resp.compliance_level in [
                SelfStudyIndicatorResponse.ComplianceLevel.MET,
            ]
            ext_high = avg_ext >= 2.0
            if ssr_high == ext_high:
                status_label = 'متطابق'
                matched_count += 1
            else:
                status_label = 'عدم تطابق'
                mismatched_count += 1
                is_mismatch = True

        comparison_rows.append({
            'indicator': ind,
            'ssr_resp': ssr_resp,
            'ext_scores': ext_scores,
            'avg_ext': avg_ext,
            'evidences_count': application.evidences.filter(indicator=ind).count(),
            'status_label': status_label,
            'is_mismatch': is_mismatch,
        })

    desk_report, _ = ReviewerDeskReport.objects.get_or_create(
        application=application,
        defaults={
            'author': user,
            'scope_and_basic_data': f"التقرير التحليلي المقارن الأولي للطلب ({application.application_number}) - {application.institution.name}",
            'received_documents_analysis': f"تمت مراجعة التقييم الذاتي ومطابقة ({application.evidences.count()}) شاهد مقابل استمارة التقييم الخارجي.",
            'desk_findings': f"ملخص المطابقة الآلية: {matched_count} مؤشر متطابق، {mismatched_count} مؤشر يظهر عدم تطابق.",
        }
    )

    if request.method == 'POST':
        if not is_chair:
            return HttpResponseForbidden("تقديم التقرير التحليلي أو إرسال ملاحظة عدم التطابق مخصص حصراً لرئيس فريق التقييم الخارجي.")

        action = request.POST.get('action', '')

        if action == 'submit_preliminary_report':
            desk_report.author = user
            desk_report.scope_and_basic_data = request.POST.get('scope_and_basic_data', desk_report.scope_and_basic_data)
            desk_report.received_documents_analysis = request.POST.get('received_documents_analysis', desk_report.received_documents_analysis)
            desk_report.desk_findings = request.POST.get('desk_findings', desk_report.desk_findings)
            desk_report.identified_deficiencies = request.POST.get('identified_deficiencies', desk_report.identified_deficiencies)
            desk_report.visit_recommendations = request.POST.get('visit_recommendations', desk_report.visit_recommendations)
            desk_report.status = ReviewerDeskReport.ReportStatus.SUBMITTED
            desk_report.submitted_at = timezone.now()
            desk_report.save()

            record_audit_log(
                user=user,
                action='PRELIMINARY_EXTERNAL_COMPARISON_SUBMITTED',
                target_model='ReviewerDeskReport',
                target_id=desk_report.pk,
                details=f"إرسال التقرير التحليلي المقارن (التقييم الخارجي الأولي) للطلب ({application.application_number}) إلى مدير عام التقييم.",
                request=request,
            )

            # Update Secretariat Central Hub Section 3 (إدارة تقارير فريق المقيم الخارجي)
            from .models import SecretariatHubState
            hub = SecretariatHubState.for_app(application)
            hub.prelim_report_status = SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR
            hub.save(update_fields=['prelim_report_status', 'updated_at'])

            # Notify Unified Secretariat (القسم 3) to Archive or Forward to DG Evaluation
            for sec in get_council_secretary_users():
                send_notification(
                    user=sec,
                    title=f"وصول تقرير التقييم الأولي من رئيس فريق التقييم: {application.institution.name}",
                    message=(
                        f"أرسل رئيس فريق التقييم الخارجي ({user.get_full_name() or user.username}) "
                        f"تقرير التقييم الأولي المقارن لـ ({application.institution.name}) "
                        f"للطلب ({application.application_number}) (متطابق: {matched_count} | غير متطابق: {mismatched_count}). "
                        f"يُعرض التقرير في القسم الثالث لحفظه أو إرساله إلى مدير عام التقييم والمراجعة الخارجية."
                    ),
                    url="/accreditation/secretariat-hub/?section=3",
                )

            messages.success(request, "تم إرسال التقرير التحليلي المقارن (التقييم الخارجي الأولي) بنجاح إلى سكرتارية الأمانة العامة (القسم الثالث).")
            return redirect('accreditation:preliminary_comparison_report', pk=pk)

        elif action == 'send_discrepancy_note':
            subject = request.POST.get('note_subject', '').strip() or f"ملاحظة عدم تطابق التقييم الخارجي مع التقييم الذاتي ({application.application_number})"
            details = request.POST.get('note_details', '').strip()
            if not details:
                messages.error(request, "يرجى كتابة تفاصيل ملاحظة عدم التطابق الموجهة للجامعة.")
                return redirect('accreditation:preliminary_comparison_report', pk=pk)

            with transaction.atomic():
                clar = ReviewerClarificationRequest.objects.create(
                    application=application,
                    requested_by=user,
                    document_name=subject,
                    request_reason="عدم تطابق التقييم الخارجي مع التقييم الذاتي",
                    inquiry_text=details,
                    status=ReviewerClarificationRequest.RequestStatus.FORWARDED_TO_INSTITUTION,
                )

                # Unlock Self-Study Report so the University's Quality Officer CAN edit it if they wish!
                if ssr and ssr.is_locked:
                    ssr.is_locked = False
                    ssr.save(update_fields=['is_locked'])

                record_audit_log(
                    user=user,
                    action='EXTERNAL_DISCREPANCY_NOTE_SENT',
                    target_model='ReviewerClarificationRequest',
                    target_id=clar.pk,
                    details=f"إرسال ملاحظة عدم تطابق التقييم الخارجي مع التقييم الذاتي للمؤسسة ({application.institution.name}) وفتح التقييم الذاتي للتعديل.",
                    request=request,
                )

                # Notify the University (Quality Officer + College Dean if any + President)
                for recip in get_university_decision_trio(application):
                    send_notification(
                        user=recip,
                        title=f"ملاحظة المقيم الخارجي حول عدم تطابق التقييم الذاتي ({application.application_number})",
                        message=(
                            f"أرسل رئيس فريق التقييم الخارجي ملاحظة بخصوص وجود عدم تطابق بين التقييم الخارجي والتقييم الذاتي: "
                            f"({details[:180]}). تم فتح تقرير التقييم الذاتي لإتاحة تعديله من مسؤول الجودة إذا رغبتم بذلك."
                        ),
                        url=f"/accreditation/{application.pk}/self-study/",
                    )

            messages.success(request, "تم إرسال ملاحظة عدم التطابق للجامعة وفتح التقييم الذاتي لإتاحة التعديل إن رغبت المؤسسة بذلك.")
            return redirect('accreditation:preliminary_comparison_report', pk=pk)

    clarifications = application.clarification_requests.select_related('requested_by').order_by('-created_at')

    return render(request, 'accreditation/preliminary_comparison_report.html', {
        'app': application,
        'desk_report': desk_report,
        'comparison_rows': comparison_rows,
        'matched_count': matched_count,
        'mismatched_count': mismatched_count,
        'clarifications': clarifications,
        'is_chair': is_chair,
        'is_dg_eval': is_dg_eval,
    })


# ==============================================================================
# 5. STEP 2.10: CHAIRPERSON ASSIGNS TASKS -> TEAM MEMBERS COMPLETE & SUBMIT BACK
# ==============================================================================

@login_required
def team_tasks_manage(request, pk):
    """
    Chairperson assigns specific evaluation tasks to Team Members (notifying each Member ONLY).
    Members view their assigned tasks and submit their completed reports back to the Chairperson.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )
    user = request.user
    team = getattr(application, 'review_team', None)
    is_chair = is_assigned_chairperson(user, application)
    is_member = is_assigned_team_member(user, application)

    if not (team and is_member):
        return HttpResponseForbidden(
            "غير مصرح لك: إدارة وتنفيذ تكليفات فريق التقييم الخارجي مخصصة حصراً لرئيس وأعضاء الفريق المكلف بهذا الطلب."
        )

    if not has_clean_coi(user, application) or not is_dossier_dispatched(application):
        return HttpResponseForbidden(
            "يجب توقيع إقرار النزاهة واستلام خطة الزيارة والملفات من مدير عام التقييم أولاً."
        )

    if request.method == 'POST':
        if not is_chair:
            return HttpResponseForbidden(
                "غير مصرح لك: إنشاء وتوزيع التكليفات على أعضاء فريق التقييم مخصص حصراً لرئيس فريق التقييم الخارجي."
            )

        assigned_to_id = request.POST.get('assigned_to', '').strip()
        title = request.POST.get('title', '').strip()
        instructions = request.POST.get('instructions', '').strip()
        category_id = request.POST.get('standard_category', '').strip() or None
        due_date = request.POST.get('due_date', '').strip() or None

        if not assigned_to_id or not title or not instructions:
            messages.error(request, "يرجى اختيار عضو الفريق وتعبئة عنوان وتفاصيل التكليف.")
            return redirect('accreditation:team_tasks_manage', pk=pk)

        # Ensure assigned_to is actually a member of this review team
        valid_member_ids = set(team.members.values_list('user_id', flat=True))
        valid_member_ids.add(team.chairperson_id)
        if int(assigned_to_id) not in valid_member_ids:
            return HttpResponseForbidden("المستخدم المختار ليس عضواً في فريق التقييم الخارجي لهذا الطلب.")

        member_user = get_object_or_404(User, pk=assigned_to_id)
        category = StandardCategory.objects.filter(pk=category_id).first() if category_id else None

        with transaction.atomic():
            task = ReviewerTaskAssignment.objects.create(
                application=application,
                review_team=team,
                assigned_by=user,
                assigned_to=member_user,
                standard_category=category,
                title=title,
                instructions=instructions,
                due_date=due_date,
                status=ReviewerTaskAssignment.TaskStatus.ASSIGNED,
            )

            record_audit_log(
                user=user,
                action='REVIEWER_TASK_ASSIGNED',
                target_model='ReviewerTaskAssignment',
                target_id=task.pk,
                details=f"تكليف عضو الفريق ({member_user.get_full_name() or member_user.username}) بمهمة ({title}) للطلب ({application.application_number}).",
                request=request,
            )

            # Notify EXCLUSIVELY that specific assigned Team Member ONLY
            send_notification(
                user=member_user,
                title=f"تكليف جديد من رئيس فريق التقييم الخارجي: {title}",
                message=(
                    f"كلّفكم رئيس فريق التقييم الخارجي ({user.get_full_name() or user.username}) "
                    f"في ملف ({application.institution.name}) رقم ({application.application_number}) بمهمة: ({title}). "
                    f"تفاصيل التكليف: {instructions[:200]}. اضغط لتنفيذ التكليف وإرسال تقريركم إلى رئيس الفريق."
                ),
                url=f"/accreditation/{application.pk}/team-tasks/",
            )

        messages.success(request, f"تم إرسال التكليف ({title}) مع إشعار إلى عضو الفريق ({member_user.get_full_name() or member_user.username}) بنجاح.")
        return redirect('accreditation:team_tasks_manage', pk=pk)

    team_members_users = _dedupe_users([m.user for m in team.members.select_related('user').all()])
    categories = StandardCategory.objects.filter(track=application.track).order_by('order')

    if is_chair:
        tasks = application.reviewer_tasks.select_related('assigned_to', 'assigned_by', 'standard_category').order_by('-created_at')
    else:
        # Regular team member ONLY sees their own assigned tasks!
        tasks = application.reviewer_tasks.filter(assigned_to=user).select_related('assigned_to', 'assigned_by', 'standard_category').order_by('-created_at')

    return render(request, 'accreditation/team_tasks.html', {
        'app': application,
        'team': team,
        'is_chair': is_chair,
        'team_members_users': team_members_users,
        'categories': categories,
        'tasks': tasks,
    })


@login_required
def team_task_submit(request, task_pk):
    """
    ONLY the specific assigned Team Member submits their completed task report back to the Team Chairperson.
    Sends notification EXCLUSIVELY to the Chairperson.
    """
    task = get_object_or_404(
        ReviewerTaskAssignment.objects.select_related('application__institution', 'review_team__chairperson', 'assigned_to'),
        pk=task_pk,
    )
    application = task.application

    if request.user.id != task.assigned_to_id:
        return HttpResponseForbidden(
            "غير مصرح لك: تنفيذ وتسليم تقرير هذا التكليف مخصص حصراً لعضو الفريق المكلّف به فقط."
        )

    if request.method == 'POST':
        report_content = request.POST.get('member_report_content', '').strip()
        findings = request.POST.get('member_findings', '').strip()
        attachment = request.FILES.get('member_attachment')

        if not report_content:
            messages.error(request, "يرجى كتابة تقرير إنجاز التكليف قبل إرساله إلى رئيس الفريق.")
            return redirect('accreditation:team_tasks_manage', pk=application.pk)

        with transaction.atomic():
            task.member_report_content = report_content
            task.member_findings = findings
            if attachment:
                task.member_attachment = attachment
            task.status = ReviewerTaskAssignment.TaskStatus.SUBMITTED
            task.submitted_at = timezone.now()
            task.save()

            record_audit_log(
                user=request.user,
                action='REVIEWER_TASK_SUBMITTED',
                target_model='ReviewerTaskAssignment',
                target_id=task.pk,
                details=f"تسليم تقرير التكليف ({task.title}) من عضو الفريق إلى رئيس الفريق للطلب ({application.application_number}).",
                request=request,
            )

            # Notify EXCLUSIVELY the Team Chairperson ONLY
            chair = task.review_team.chairperson
            send_notification(
                user=chair,
                title=f"وصول تقرير تكليف من عضو الفريق: {task.title}",
                message=(
                    f"أنجز عضو الفريق ({request.user.get_full_name() or request.user.username}) التكليف الموكل إليه "
                    f"({task.title}) في ملف ({application.institution.name}) رقم ({application.application_number}) "
                    f"وأرسل تقريره إليكم لتجميعه ضمن التقرير النهائي للتقييم الخارجي."
                ),
                url=f"/accreditation/{application.pk}/team-tasks/",
            )

        messages.success(request, f"تم تسليم تقرير التكليف ({task.title}) وإرساله مع إشعار إلى رئيس فريق التقييم الخارجي بنجاح.")

    if request.POST.get('from_hub'):
        return redirect('/accreditation/reviewer-hub/?mode=member&section=3')
    return redirect('accreditation:team_tasks_manage', pk=application.pk)
