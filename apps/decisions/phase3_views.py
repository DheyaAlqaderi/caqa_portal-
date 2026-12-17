"""
Phase 3 Strict Council Governance & Decision Cycle Views (المرحلة الثالثة)
==========================================================================
Strict stakeholder chain:
1. DG_EVALUATION ONLY -> sends Final External Evaluation Report -> notifies COUNCIL_SECRETARY_GENERAL ONLY.
2. DG_ACCREDITATION ONLY -> sends Application Report (with signatures & cost) + Self-Study & Evidences (modified or original) ->
   sends TWO SEPARATE NOTIFICATIONS to COUNCIL_SECRETARY_GENERAL ONLY.
3. COUNCIL_SECRETARY_GENERAL ONLY -> reviews all reports + financial clearance -> compiles unified CouncilEvaluationDossier ->
   sends Comprehensive Evaluation Dossier -> notifies COUNCIL_CHAIRMAN ONLY.
4. COUNCIL_CHAIRMAN ONLY -> reviews Comprehensive Dossier -> creates CouncilMeeting embedding the full Dossier
   (plus optional Grievances or other reports requiring voting) -> meeting preserves the embedded Dossier.
5. COUNCIL_CHAIRMAN ONLY -> selects meeting -> invites selected Board Members -> notifies each invited Member ONLY.
6. Invited Board Members ONLY -> open meeting, review embedded Comprehensive Dossier, accept invitation ->
   notifies COUNCIL_CHAIRMAN ONLY on each acceptance until quorum is reached.
7. COUNCIL_CHAIRMAN ONLY -> starts session (STRICTLY blocked until quorum is met) -> opens ballots ->
   notifies all invited/confirmed Board Members that session has started.
8. Invited/Confirmed Board Members ONLY -> cast votes while session is IN_SESSION ->
   COUNCIL_CHAIRMAN ONLY ends session & tallies results.
9. COUNCIL_CHAIRMAN ONLY -> reviews voting results -> issues official Final AccreditationDecision (+ Digital Certificate) ->
   notifies University & Secretary General.
"""
import hashlib
import uuid
from datetime import timedelta
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    StageChoices,
    FinalExternalEvaluationReport,
    GrievanceAppeal,
)
from apps.accreditation.phase1_views import _dedupe_users, get_university_decision_trio
from .models import (
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilAgendaItem,
    CouncilMeetingAttachment,
    CouncilBallot,
    CouncilBallotVoterRecord,
    CouncilSecretVote,
    AccreditationTier,
    AccreditationDecision,
    AccreditationCertificate,
    CouncilEvaluationDossier,
)


# ==============================================================================
# 1. STRICT ROLE & RECIPIENT HELPERS
# ==============================================================================

def get_secgen_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.COUNCIL_SECRETARY_GENERAL,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def get_chairman_users():
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def is_dg_evaluation(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.DG_EVALUATION)


def is_dg_accreditation(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.DG_ACCREDITATION)


def is_secgen(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.COUNCIL_SECRETARY_GENERAL)


def is_chairman(user):
    return bool(user and user.is_authenticated and user.role == User.Roles.COUNCIL_CHAIRMAN)


def _get_or_create_dossier(application):
    dossier = getattr(application, 'council_dossier', None)
    if dossier:
        return dossier
    count = CouncilEvaluationDossier.objects.count() + 1
    dossier_num = f"DOSS-2026-{count:04d}"
    while CouncilEvaluationDossier.objects.filter(dossier_number=dossier_num).exists():
        count += 1
        dossier_num = f"DOSS-2026-{count:04d}"
    return CouncilEvaluationDossier.objects.create(
        application=application,
        dossier_number=dossier_num,
        title=f"ملف التقييم الجامع — {application.institution.name} ({application.application_number})",
    )


# ==============================================================================
# 2. STEP 3.1: DG EVALUATION SENDS FINAL EXTERNAL REPORT -> SECRETARY GENERAL ONLY
# ==============================================================================

@login_required
def dg_eval_send_final_to_secgen(request, app_pk):
    """
    ONLY DG_EVALUATION sends the Final External Evaluation Report to COUNCIL_SECRETARY_GENERAL.
    Notifies EXCLUSIVELY COUNCIL_SECRETARY_GENERAL ONLY.
    """
    if not is_dg_evaluation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إرسال التقرير النهائي للتقييم الخارجي إلى أمين عام المجلس مخصص حصراً لمدير عام التقييم والمراجعة الخارجية."
        )

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=app_pk,
    )
    final_report = getattr(application, 'final_evaluation_report', None)
    if not final_report:
        messages.error(request, "لا يوجد تقرير نهائي للتقييم الخارجي مستلم من رئيس الفريق لهذا الطلب بعد.")
        return redirect('accreditation:final_external_report_detail', pk=app_pk)

    if request.method == 'POST':
        notes = request.POST.get('dg_eval_notes', '').strip()
        with transaction.atomic():
            dossier = _get_or_create_dossier(application)
            dossier.dg_eval_sent = True
            dossier.dg_eval_sent_by = request.user
            dossier.dg_eval_sent_at = timezone.now()
            dossier.dg_eval_notes = notes
            if dossier.dg_acc_sent and dossier.status == CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS:
                dossier.status = CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION
            dossier.save()

            final_report.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.REGISTERED_AND_REFERRED
            final_report.registered_by_dg_at = timezone.now()
            final_report.save(update_fields=['workflow_stage', 'registered_by_dg_at'])

            record_audit_log(
                user=request.user,
                action='PHASE3_DG_EVAL_SENT_TO_SECGEN',
                target_model='CouncilEvaluationDossier',
                target_id=dossier.pk,
                details=f"إرسال التقرير النهائي للتقييم الخارجي للطلب ({application.application_number}) إلى أمين عام المجلس.",
                request=request,
            )

            # STRICT NOTIFICATION: EXCLUSIVELY to COUNCIL_SECRETARY_GENERAL ONLY
            for sg in get_secgen_users():
                send_notification(
                    user=sg,
                    title=f"تقرير التقييم الخارجي النهائي من مدير عام التقييم ({application.application_number})",
                    message=(
                        f"أرسل مدير عام التقييم والمراجعة الخارجية التقرير النهائي للتقييم الخارجي "
                        f"لمؤسسة ({application.institution.name}) رقم ({application.application_number}). "
                        f"اضغط للاطلاع وتجميع ملف التقييم الجامع."
                    ),
                    url=f"/decisions/phase3/dossier/{application.pk}/",
                )

        messages.success(request, "تم إرسال التقرير النهائي للتقييم الخارجي بنجاح إلى أمين عام الأمانة الفنية.")

    return redirect('decisions:phase3_dossier_detail', app_pk=app_pk)


# ==============================================================================
# 3. STEP 3.2: DG ACCREDITATION SENDS APP REPORT + SSR & EVIDENCES -> SECGEN (2 NOTIFS)
# ==============================================================================

@login_required
def dg_acc_send_reports_to_secgen(request, app_pk):
    """
    ONLY DG_ACCREDITATION sends BOTH:
    (1) Official Application Report (with signatures & cost)
    (2) Self-Study Report & Evidences (modified or original)
    to COUNCIL_SECRETARY_GENERAL, dispatching TWO SEPARATE NOTIFICATIONS EXCLUSIVELY to COUNCIL_SECRETARY_GENERAL.
    """
    if not is_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى أمين عام المجلس مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=app_pk,
    )

    if request.method == 'POST':
        notes = request.POST.get('dg_acc_notes', '').strip()
        with transaction.atomic():
            dossier = _get_or_create_dossier(application)
            dossier.dg_acc_sent = True
            dossier.dg_acc_sent_by = request.user
            dossier.dg_acc_sent_at = timezone.now()
            dossier.dg_acc_notes = notes
            if dossier.dg_eval_sent and dossier.status == CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS:
                dossier.status = CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION
            dossier.save()

            record_audit_log(
                user=request.user,
                action='PHASE3_DG_ACC_SENT_TO_SECGEN',
                target_model='CouncilEvaluationDossier',
                target_id=dossier.pk,
                details=f"إرسال تقرير الطلب (بالتوقيعات والتكلفة) والتقييم الذاتي والشواهد للطلب ({application.application_number}) إلى أمين عام المجلس.",
                request=request,
            )

            # STRICT NOTIFICATIONS: TWO SEPARATE NOTIFICATIONS EXCLUSIVELY to COUNCIL_SECRETARY_GENERAL ONLY
            for sg in get_secgen_users():
                # Notification 1: Application Report (with Signatures & Cost)
                send_notification(
                    user=sg,
                    title=f"تقرير طلب الاعتماد (التوقيعات والتكلفة) من مدير عام الاعتماد ({application.application_number})",
                    message=(
                        f"أرسل مدير عام الاعتماد والتراخيص تقرير طلب الاعتماد الرسمي بالتوقيعات والتكلفة "
                        f"لمؤسسة ({application.institution.name}) رقم ({application.application_number})."
                    ),
                    url=f"/accreditation/{application.pk}/report/",
                )
                # Notification 2: Self-Study Report & Evidences (Modified or Original)
                send_notification(
                    user=sg,
                    title=f"تقرير التقييم الذاتي والأدلة والشواهد من مدير عام الاعتماد ({application.application_number})",
                    message=(
                        f"أرسل مدير عام الاعتماد والتراخيص ملف التقييم الذاتي والأدلة والشواهد "
                        f"({application.evidences.count()} شاهد — أحدث نسخة) لمؤسسة ({application.institution.name}) "
                        f"رقم ({application.application_number}) لتجميعه ضمن ملف التقييم الجامع."
                    ),
                    url=f"/accreditation/{application.pk}/self-study/report/",
                )

        messages.success(
            request,
            "تم إرسال تقرير طلب الاعتماد وتقرير التقييم الذاتي والشواهد (إشعاران منفصلان) بنجاح إلى أمين عام المجلس."
        )

    return redirect('decisions:phase3_dossier_detail', app_pk=app_pk)


# ==============================================================================
# 4. STEP 3.3: COMPREHENSIVE DOSSIER VIEW & SECRETARY GENERAL COMPILATION -> CHAIRMAN
# ==============================================================================

def _can_view_phase3_dossier(user, application, dossier):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.role in [
        User.Roles.ADMIN,
        User.Roles.DG_EVALUATION,
        User.Roles.DG_ACCREDITATION,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
    ]:
        return True
    # Invited Board Members may view ONLY when the dossier is docketed in a meeting they are invited to!
    if dossier and dossier.docketed_meeting_id:
        return CouncilMeetingAttendance.objects.filter(
            meeting_id=dossier.docketed_meeting_id,
            member=user,
        ).exists()
    return False


@login_required
def phase3_dossier_detail(request, app_pk):
    """
    Unified Comprehensive Evaluation Dossier View (ملف التقييم الجامع) showing all 4 bundled reports:
    1. Application Report (Signatures + Cost)
    2. Self-Study Report & Evidences (Latest version)
    3. Final External Evaluation Report
    4. Financial Clearance Notice / Invoice
    With strict role-conditioned action controls for DG Eval, DG Acc, Secretary General, and Council Chairman.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related(
            'institution', 'college', 'program__college',
            'dean_endorsed_by', 'president_endorsed_by', 'finance_estimated_by', 'reviewed_by',
        ),
        pk=app_pk,
    )
    dossier = CouncilEvaluationDossier.objects.filter(application=application).first()

    if not _can_view_phase3_dossier(request.user, application, dossier):
        return HttpResponseForbidden(
            "غير مصرح لك بالاطلاع على ملف التقييم الجامع في هذه المرحلة؛ الصلاحية محصورة بالمستهدفين المعنيين فقط."
        )
    if not dossier:
        dossier = _get_or_create_dossier(application)

    final_report = getattr(application, 'final_evaluation_report', None)
    ssr = getattr(application, 'self_study_report', None)
    latest_invoice = dossier.latest_invoice
    evidences_count = application.evidences.count()
    submitted_tasks = application.reviewer_tasks.select_related('assigned_to', 'standard_category').all()

    can_dg_eval_send = is_dg_evaluation(request.user) and bool(final_report) and not dossier.dg_eval_sent
    can_dg_acc_send = is_dg_accreditation(request.user) and not dossier.dg_acc_sent
    can_secgen_compile = (
        is_secgen(request.user) and
        dossier.is_ready_for_secgen_compilation and
        dossier.status in [
            CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS,
            CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION,
        ]
    )
    can_chairman_create_meeting = (
        is_chairman(request.user) and
        dossier.status == CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN
    )

    return render(request, 'decisions/phase3_dossier_detail.html', {
        'app': application,
        'dossier': dossier,
        'final_report': final_report,
        'ssr': ssr,
        'latest_invoice': latest_invoice,
        'evidences_count': evidences_count,
        'submitted_tasks': submitted_tasks,
        'can_dg_eval_send': can_dg_eval_send,
        'can_dg_acc_send': can_dg_acc_send,
        'can_secgen_compile': can_secgen_compile,
        'can_chairman_create_meeting': can_chairman_create_meeting,
    })


@login_required
def secgen_compile_and_send_dossier(request, app_pk):
    """
    ONLY COUNCIL_SECRETARY_GENERAL compiles the unified CouncilEvaluationDossier
    (requiring BOTH DG Evaluation and DG Accreditation submissions + financial clearance summary)
    and sends it EXCLUSIVELY to COUNCIL_CHAIRMAN ONLY.
    """
    if not is_secgen(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تجميع ملف التقييم الجامع وإرساله إلى رئيس مجلس الاعتماد مخصص حصراً لأمين عام المجلس."
        )

    application = get_object_or_404(AccreditationApplication.objects.select_related('institution'), pk=app_pk)
    dossier = _get_or_create_dossier(application)

    # GS-1: Terminal & Post-Docketing Lock — never roll back docketed or decided dossiers/applications
    if dossier.status in [
        CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
        CouncilEvaluationDossier.DossierStatus.DECIDED,
    ] or application.status in [
        ApplicationStatus.FULL_ACCREDITATION,
        ApplicationStatus.CONDITIONAL_ACCREDITATION,
        ApplicationStatus.DENIED,
        ApplicationStatus.REJECTED,
    ]:
        return HttpResponseForbidden("ملف التقييم الجامع مدرج مسبقاً في جلسة مجلس الإدارة أو صدر بشأنه قرار نهائي ولا يمكن إعادة تجميعه.")

    if not dossier.is_ready_for_secgen_compilation:
        messages.error(
            request,
            "لا يمكن تجميع الملف الجامع قبل استلام تقارير كلٍ من مدير عام التقييم والمراجعة الخارجية ومدير عام الاعتماد والتراخيص."
        )
        return redirect('decisions:phase3_dossier_detail', app_pk=app_pk)

    if request.method == 'POST':
        memo = request.POST.get('secgen_executive_memo', '').strip()
        inv = dossier.latest_invoice
        fin_summary = request.POST.get('financial_clearance_summary', '').strip()
        if not fin_summary:
            if inv:
                fin_summary = (
                    f"المطالبة رقم ({inv.invoice_number}) بمبلغ ({inv.total_amount:,.2f}) — "
                    f"الحالة: {inv.get_status_display()} | رقم السند: {inv.payment_reference or 'مسجل'}"
                )
            else:
                fin_summary = "تم التحقق من الموقف المالي والإخلاء المالي."

        with transaction.atomic():
            dossier.compiled_by = request.user
            dossier.compiled_at = timezone.now()
            dossier.sent_to_chairman_at = timezone.now()
            dossier.secgen_executive_memo = memo or f"نرفع لمعالي رئيس مجلس الاعتماد ملف التقييم الجامع المكتمل لـ ({application.institution.name}) للعرض والتصويت."
            dossier.financial_clearance_summary = fin_summary
            dossier.application_report_included = True
            dossier.self_study_included = True
            dossier.final_external_report_included = True
            dossier.financial_clearance_included = True
            dossier.status = CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN
            dossier.save()

            application.status = ApplicationStatus.IN_COUNCIL_REVIEW
            application.current_stage = StageChoices.STAGE_6
            application.save(update_fields=['status', 'current_stage'])

            record_audit_log(
                user=request.user,
                action='PHASE3_SECGEN_COMPILED_AND_SENT_DOSSIER',
                target_model='CouncilEvaluationDossier',
                target_id=dossier.pk,
                details=f"تجميع ملف التقييم الجامع ({dossier.dossier_number}) وإرساله إلى رئيس مجلس الاعتماد.",
                request=request,
            )

            # STRICT NOTIFICATION: EXCLUSIVELY to COUNCIL_CHAIRMAN ONLY
            for chair in get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"وصول ملف التقييم الجامع من أمين عام المجلس — {application.institution.name}",
                    message=(
                        f"أعدّ وأرسل أمين عام المجلس ملف التقييم الجامع رقم ({dossier.dossier_number}) "
                        f"لـ ({application.institution.name}) رقم ({application.application_number}) "
                        f"شاملاً: تقرير الطلب بالتوقيعات والتكلفة، التقييم الذاتي والشواهد، التقرير النهائي للتقييم الخارجي، "
                        f"وإشعار الإخلاء المالي. اضغط للاطلاع وإنشاء جلسة وإدراج الملف فيها."
                    ),
                    url=f"/decisions/phase3/dossier/{application.pk}/",
                )

        messages.success(
            request,
            f"تم تجميع ملف التقييم الجامع ({dossier.dossier_number}) وإرساله مع إشعار رسمي إلى رئيس مجلس الاعتماد بنجاح."
        )

    if request.POST.get('from_hub'):
        return redirect('/accreditation/secgen-hub/?section=1')
    return redirect('decisions:phase3_dossier_detail', app_pk=app_pk)


# ==============================================================================
# 5. STEP 3.4: CHAIRMAN CREATES SESSION & DOCKETS COMPREHENSIVE DOSSIER (+ EXTRAS)
# ==============================================================================

@login_required
def chairman_create_meeting_with_dossier(request):
    """
    ONLY COUNCIL_CHAIRMAN creates a CouncilMeeting, defines session details & required quorum,
    and embeds one or more Comprehensive Evaluation Dossiers received from Secretary General
    (plus optional Grievances or other reports requiring Board voting).
    The meeting permanently preserves all docketed dossiers and items.
    """
    if not is_chairman(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنشاء جلسات مجلس الإدارة وإدراج ملفات التقييم الجامعة فيها مخصص حصراً لرئيس مجلس الاعتماد."
        )

    from apps.institutions.models import OpeningRequest
    from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal
    from apps.grievances.services import transition_grievance_status

    available_dossiers = CouncilEvaluationDossier.objects.filter(
        status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN
    ).select_related('application__institution', 'application__program')
    available_openings = OpeningRequest.objects.filter(
        stage=OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
        docketed_meeting__isnull=True,
    ).select_related('institution', 'target_college', 'secgen_endorsed_by').order_by('-secgen_endorsed_at', '-updated_at')
    available_registry_grievances = RegistryGrievanceAppeal.objects.filter(
        status=RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
        docketed_meeting__isnull=True,
    ).select_related(
        'institution',
        'decision__application',
        'committee__chairperson',
        'committee__legal_signed_by',
        'finance_cleared_by',
    ).order_by('-updated_at')
    available_grievances = GrievanceAppeal.objects.filter(
        status__in=[
            GrievanceAppeal.AppealStatus.SUBMITTED,
            GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_REVIEW,
        ]
    ).select_related('application__institution')
    preselected_dossier_id = request.GET.get('dossier_id', '')
    preselected_opening_id = request.GET.get('opening_id', '')
    preselected_registry_grievance_id = request.GET.get('registry_grievance_id', '')

    if request.method == 'POST':
        meeting_number = request.POST.get('meeting_number', '').strip() or f"جلسة-{timezone.now().year}-{CouncilMeeting.objects.count()+1:02d}"
        meeting_type = request.POST.get('meeting_type', CouncilMeeting.MeetingType.ORDINARY)
        meeting_date = request.POST.get('meeting_date') or timezone.now().date()
        meeting_time = request.POST.get('meeting_time') or None
        location = request.POST.get('location', '').strip() or 'مقر مجلس الاعتماد الأكاديمي - صنعاء'
        quorum_str = request.POST.get('quorum_required', '3').strip()
        agenda_text = request.POST.get('meeting_agenda', '').strip() or 'مناقشة والتصويت على ملفات التقييم والتظلمات وطلبات الافتتاح المدرجة.'
        dossier_ids = request.POST.getlist('dossier_ids')
        opening_ids = request.POST.getlist('opening_ids')
        registry_grievance_ids = request.POST.getlist('registry_grievance_ids')
        grievance_ids = request.POST.getlist('grievance_ids')
        extra_title = request.POST.get('extra_item_title', '').strip()
        extra_desc = request.POST.get('extra_item_description', '').strip()
        extra_file = request.FILES.get('extra_item_attachment')

        # Hard Financial Clearance Gate for Registry Grievances (must include DG Finance clearance certificate!)
        selected_reg_grievances = []
        if registry_grievance_ids:
            selected_reg_grievances = list(
                RegistryGrievanceAppeal.objects.filter(
                    pk__in=registry_grievance_ids,
                    status=RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
                    docketed_meeting__isnull=True,
                ).select_related('institution', 'decision__application', 'committee', 'finance_cleared_by')
            )
            uncleared = [
                g for g in selected_reg_grievances
                if g.finance_clearance_status != RegistryGrievanceAppeal.FinanceClearanceStatus.CLEARED
            ]
            if uncleared:
                nums = '، '.join(g.grievance_number for g in uncleared)
                messages.error(
                    request,
                    f"لا يمكن إدراج التظلم ({nums}) في جلسة التصويت قبل صدور سند الإخلاء المالي المعتمد من مدير عام الشؤون المالية."
                )
                return render(request, 'decisions/phase3_meeting_create.html', {
                    'available_dossiers': available_dossiers,
                    'available_openings': available_openings,
                    'available_registry_grievances': available_registry_grievances,
                    'available_grievances': available_grievances,
                    'preselected_dossier_id': preselected_dossier_id,
                    'preselected_opening_id': preselected_opening_id,
                    'preselected_registry_grievance_id': preselected_registry_grievance_id,
                })

        try:
            quorum_val = max(1, int(quorum_str))
        except ValueError:
            quorum_val = 3

        with transaction.atomic():
            meeting = CouncilMeeting.objects.create(
                meeting_number=meeting_number,
                meeting_type=meeting_type,
                meeting_date=meeting_date,
                meeting_time=meeting_time,
                location=location,
                status=CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
                chairperson_name=request.user.get_full_name() or request.user.username,
                chairperson_user=request.user,
                quorum_required=quorum_val,
                use_dynamic_quorum=False,
                meeting_agenda=agenda_text,
            )

            # CB-3: Automatically enroll presiding Chairman in attendance so Chairman counts toward quorum & can vote
            CouncilMeetingAttendance.objects.get_or_create(
                meeting=meeting,
                member=request.user,
                defaults={
                    'attendee_category': CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                    'status': CouncilMeetingAttendance.RSVPStatus.ATTENDED,
                    'is_currently_present': True,
                    'invitation_sent_at': timezone.now(),
                    'sent_by': request.user,
                    'created_by': request.user,
                },
            )

            pos = 1
            # 1. Embed selected Comprehensive Evaluation Dossiers into the meeting
            for did in dossier_ids:
                d_obj = CouncilEvaluationDossier.objects.select_related('application__institution', 'application__program').filter(pk=did).first()
                if not d_obj:
                    continue
                app = d_obj.application
                cat = (
                    CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION
                    if app.is_institutional
                    else CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION
                )
                item = CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    item_number=f"بند-{pos}",
                    position=pos,
                    title=f"البت والتصويت على ملف التقييم الجامع: {app.institution.name} ({app.application_number})",
                    item_category=cat,
                    referring_entity="أمين عام مجلس الاعتماد الأكاديمي",
                    presenter_name=d_obj.compiled_by.get_full_name() if d_obj.compiled_by else "أمين عام المجلس",
                    description=d_obj.secgen_executive_memo or d_obj.title,
                    initial_recommendation=(
                        app.final_evaluation_report.get_final_recommendation_display()
                        if hasattr(app, 'final_evaluation_report') else ''
                    ),
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                    application=app,
                    evaluation_dossier=d_obj,
                )
                # Preserve all 4 component reports as explicit meeting attachments linked to the agenda item
                CouncilMeetingAttachment.objects.create(
                    meeting=meeting, agenda_item=item, uploaded_by=request.user,
                    title=f"ملف التقييم الجامع ({d_obj.dossier_number}): تقرير الطلب + التقييم الذاتي والشواهد + التقرير النهائي + الإخلاء المالي",
                    document_type='COMPREHENSIVE_EVALUATION_DOSSIER',
                )
                d_obj.status = CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING
                d_obj.docketed_meeting = meeting
                d_obj.save(update_fields=['status', 'docketed_meeting', 'updated_at'])

                final_rep = getattr(app, 'final_evaluation_report', None)
                if final_rep:
                    final_rep.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.PREPARED_FOR_COUNCIL
                    final_rep.docketed_for_council_at = timezone.now()
                    final_rep.save(update_fields=['workflow_stage', 'docketed_for_council_at'])

                pos += 1

            # 1b. Embed selected Opening Requests elevated from Secretary General
            for oid in opening_ids:
                op_obj = OpeningRequest.objects.select_related('institution', 'target_college', 'secgen_endorsed_by').filter(
                    pk=oid,
                    stage=OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
                ).first()
                if not op_obj:
                    continue
                op_item = CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    item_number=f"بند-{pos}",
                    position=pos,
                    title=f"التوصية الفنية لطلب افتتاح ({op_obj.request_number}): {op_obj.proposed_name} — {op_obj.institution.name}",
                    item_category=CouncilAgendaItem.ItemCategory.ACCREDITATION_COMMITTEE_REPORT,
                    referring_entity="أمين عام مجلس الاعتماد الأكاديمي (دورة طلبات الافتتاح)",
                    presenter_name=op_obj.secgen_endorsed_by.get_full_name() if op_obj.secgen_endorsed_by else "أمين عام المجلس",
                    description=(
                        f"طلب افتتاح ({op_obj.get_entity_type_display()}): «{op_obj.proposed_name}» — "
                        f"الطاقة الاستيعابية المقترحة ميدانياً: ({op_obj.field_recommended_capacity or op_obj.proposed_capacity} مقعداً). "
                        f"{op_obj.secgen_endorsement_notes or op_obj.secretariat_final_memo[:300]}"
                    ),
                    initial_recommendation=(op_obj.secretariat_final_memo[:400] if op_obj.secretariat_final_memo else "إصدار التوصية الفنية للافتتاح"),
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                )
                CouncilMeetingAttachment.objects.create(
                    meeting=meeting,
                    agenda_item=op_item,
                    uploaded_by=request.user,
                    title=f"ملف جاهزية الافتتاح ({op_obj.request_number}): مذكرة السكرتارية + توصية الأمين العام + التقرير الميداني",
                    document_type='OPENING_READINESS_DOSSIER',
                )
                op_obj.docketed_meeting = meeting
                op_obj.docketed_agenda_item = op_item
                op_obj.save(update_fields=['docketed_meeting', 'docketed_agenda_item', 'updated_at'])
                pos += 1

            # 2a. Embed Rebuilt Registry Grievances (with all 5 statutory files including Financial Clearance Certificate)
            for grv in selected_reg_grievances:
                committee = getattr(grv, 'committee', None)
                rec_display = committee.get_committee_recommendation_display() if committee else ''
                grv_app = grv.decision.application if grv.decision_id else None
                grv_item = CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    item_number=f"بند-{pos}",
                    position=pos,
                    title=f"البت والتصويت على التظلم ({grv.grievance_number}) — {grv.institution.name}",
                    item_category=CouncilAgendaItem.ItemCategory.GRIEVANCE_APPEAL,
                    referring_entity="لجنة التظلم (موقّع من مدير عام الشؤون القانونية)",
                    presenter_name=(
                        committee.chairperson.get_full_name() or committee.chairperson.username
                        if committee and committee.chairperson_id else "رئيس لجنة التظلم"
                    ),
                    description=(
                        f"تظلم رقم ({grv.grievance_number}) — {grv.get_ground_category_display()} | "
                        f"سند الإخلاء المالي: ({grv.finance_clearance_number or 'معتمد'}). "
                        f"{grv.petition_summary[:300]}"
                    ),
                    initial_recommendation=rec_display,
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                    application=grv_app,
                    registry_grievance=grv,
                )
                CouncilMeetingAttachment.objects.create(
                    meeting=meeting,
                    agenda_item=grv_item,
                    uploaded_by=request.user,
                    title=(
                        f"حزمة ملفات التظلم الخمسة ({grv.grievance_number}): "
                        f"1) ملف التظلم | 2) التقييم الذاتي والشواهد | 3) التقرير النهائي للمقيم الخارجي | "
                        f"4) تقرير لجنة التظلم الموقع قانونياً | 5) سند الإخلاء المالي ({grv.finance_clearance_number})"
                    ),
                    document_type='GRIEVANCE_FIVE_FILE_DOSSIER',
                )
                grv.docketed_meeting = meeting
                grv.docketed_agenda_item = grv_item
                grv.save(update_fields=['docketed_meeting', 'docketed_agenda_item'])
                transition_grievance_status(
                    grievance=grv,
                    new_status=RegistryGrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL,
                    actor=request.user,
                    notes=f"إدراج التظلم بكامل تقاريره الـ 5 وسند الإخلاء المالي في جلسة المجلس ({meeting.meeting_number}).",
                )
                pos += 1

            # 2b. Embed optional Legacy Grievances requiring voting
            for gid in grievance_ids:
                gr = GrievanceAppeal.objects.select_related('application__institution').filter(pk=gid).first()
                if not gr:
                    continue
                CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    item_number=f"بند-{pos}",
                    position=pos,
                    title=f"البت والتصويت على التظلم رقم ({gr.appeal_number}) — {gr.application.institution.name}",
                    item_category=CouncilAgendaItem.ItemCategory.GRIEVANCE_APPEAL,
                    referring_entity="لجنة التظلمات والطعون",
                    description=gr.grounds_for_appeal or gr.subject,
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                    application=gr.application,
                    grievance=gr,
                )
                pos += 1

            # 3. Embed optional extra report/topic requiring voting
            if extra_title:
                CouncilAgendaItem.objects.create(
                    meeting=meeting,
                    item_number=f"بند-{pos}",
                    position=pos,
                    title=extra_title,
                    item_category=CouncilAgendaItem.ItemCategory.OTHER_TOPIC,
                    referring_entity="رئيس مجلس الاعتماد",
                    description=extra_desc or extra_title,
                    required_action=CouncilAgendaItem.RequiredAction.APPROVAL,
                    status=CouncilAgendaItem.ItemStatus.SCHEDULED,
                    attachment=extra_file,
                )

            record_audit_log(
                user=request.user,
                action='PHASE3_CHAIRMAN_CREATED_MEETING',
                target_model='CouncilMeeting',
                target_id=meeting.pk,
                details=f"إنشاء الجلسة ({meeting.meeting_number}) بنصاب ({quorum_val}) وإدراج ({pos - 1}) بنود/ملفات فيها.",
                request=request,
            )

        messages.success(
            request,
            f"تم إنشاء الجلسة ({meeting.meeting_number}) وإدراج الملفات المختارة فيها بنجاح. يمكنك الآن دعوة أعضاء مجلس الإدارة للجلسة."
        )
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    return render(request, 'decisions/phase3_meeting_create.html', {
        'available_dossiers': available_dossiers,
        'available_openings': available_openings,
        'available_registry_grievances': available_registry_grievances,
        'available_grievances': available_grievances,
        'preselected_dossier_id': preselected_dossier_id,
        'preselected_opening_id': preselected_opening_id,
        'preselected_registry_grievance_id': preselected_registry_grievance_id,
    })


# ==============================================================================
# 6. STEP 3.5: CHAIRMAN INVITES SELECTED BOARD MEMBERS TO MEETING
# ==============================================================================

@login_required
def chairman_invite_board_members(request, meeting_pk):
    """
    ONLY COUNCIL_CHAIRMAN invites Board Members to the chosen meeting.
    Notifies EXCLUSIVELY the invited Board Members with direct link to the meeting & embedded Dossier.
    """
    if not is_chairman(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: دعوة أعضاء مجلس الإدارة لحضور الجلسة مخصصة حصراً لرئيس مجلس الاعتماد."
        )

    meeting = get_object_or_404(CouncilMeeting, pk=meeting_pk)

    if request.method == 'POST':
        member_ids = request.POST.getlist('member_ids')
        if not member_ids:
            messages.error(request, "يرجى اختيار أعضاء مجلس الإدارة المراد دعوتهم للجلسة.")
            return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

        valid_members = list(
            User.objects.filter(
                pk__in=member_ids,
                role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )
        )
        if not valid_members:
            messages.error(request, "لم يتم العثور على أعضاء مجلس إدارة صالحين ومعتمدين ضمن الاختيار.")
            return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

        dossiers_titles = [
            item.title for item in meeting.agenda_items.all()[:3]
        ]
        dossiers_summary = " | ".join(dossiers_titles) if dossiers_titles else meeting.meeting_agenda[:100]

        with transaction.atomic():
            for member in valid_members:
                att, _ = CouncilMeetingAttendance.objects.get_or_create(
                    meeting=meeting,
                    member=member,
                    defaults={
                        'attendee_category': CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                        'status': CouncilMeetingAttendance.RSVPStatus.INVITED,
                        'created_by': request.user,
                        'sent_by': request.user,
                        'invitation_sent_at': timezone.now(),
                    }
                )
                att.sent_by = request.user
                att.invitation_sent_at = timezone.now()
                att.save(update_fields=['sent_by', 'invitation_sent_at'])

            if meeting.status in [CouncilMeeting.MeetingStatus.DRAFT, CouncilMeeting.MeetingStatus.UNDER_PREPARATION]:
                meeting.status = CouncilMeeting.MeetingStatus.INVITATIONS_SENT
                meeting.save(update_fields=['status'])

            record_audit_log(
                user=request.user,
                action='PHASE3_CHAIRMAN_INVITED_BOARD_MEMBERS',
                target_model='CouncilMeeting',
                target_id=meeting.pk,
                details=f"دعوة عدد ({len(valid_members)}) من أعضاء مجلس الإدارة للجلسة ({meeting.meeting_number}).",
                request=request,
            )

            # STRICT NOTIFICATION: EXCLUSIVELY to the invited Board Members ONLY
            for member in valid_members:
                send_notification(
                    user=member,
                    title=f"دعوة حضور جلسة مجلس الاعتماد رقم ({meeting.meeting_number})",
                    message=(
                        f"دعاكم رئيس مجلس الاعتماد الأكاديمي لحضور الجلسة رقم ({meeting.meeting_number}) "
                        f"بتاريخ ({meeting.meeting_date}) في ({meeting.location}). "
                        f"الملفات المدرجة للاطلاع والتصويت: ({dossiers_summary}). "
                        f"يرجى فتح الجلسة والاطلاع على ملف التقييم الجامع وإبداء موافقتكم على الحضور."
                    ),
                    url=f"/decisions/phase3/meetings/{meeting.pk}/",
                )

        messages.success(
            request,
            f"تم إرسال دعوات حضور الجلسة ({meeting.meeting_number}) بنجاح إلى عدد ({len(valid_members)}) من أعضاء مجلس الإدارة."
        )

    if request.POST.get('from_hub'):
        return redirect('/decisions/chairman-hub/?section=2')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


# ==============================================================================
# 7. STEP 3.6: PHASE 3 MEETING ROOM & BOARD MEMBER ACCEPTANCE (RSVP -> CHAIRMAN)
# ==============================================================================

@login_required
def phase3_meeting_room(request, meeting_pk):
    """
    The unified Phase 3 Council Session Room:
    STRICTLY restricted to COUNCIL_CHAIRMAN and invited Board Members of this meeting ONLY!
    Shows meeting details, quorum progress, embedded Comprehensive Evaluation Dossiers (with all 4 reports),
    RSVP acceptance for Members, Session Start/End for Chairman, Live Voting Ballots, and Final Decision issuance!
    """
    meeting = get_object_or_404(CouncilMeeting.objects.select_related('chairperson_user'), pk=meeting_pk)
    user = request.user
    user_is_chairman = is_chairman(user)
    my_attendance = CouncilMeetingAttendance.objects.filter(meeting=meeting, member=user).first()

    if not (user_is_chairman or my_attendance):
        return HttpResponseForbidden(
            "غير مصرح لك بدخول هذه الجلسة؛ الوصول محصور برئيس مجلس الاعتماد وأعضاء المجلس المدعوين لهذه الجلسة فقط."
        )

    if my_attendance and not my_attendance.invitation_read:
        my_attendance.invitation_read = True
        my_attendance.invitation_read_at = timezone.now()
        my_attendance.save(update_fields=['invitation_read', 'invitation_read_at'])

    agenda_items = meeting.agenda_items.select_related(
        'application__institution', 'application__program',
        'evaluation_dossier', 'grievance',
        'registry_grievance__institution',
        'registry_grievance__decision__application',
        'registry_grievance__committee__chairperson',
        'registry_grievance__committee__legal_signed_by',
        'registry_grievance__finance_cleared_by',
    ).prefetch_related('ballots', 'attachments').all()

    attendances = meeting.attendances.select_related('member').all()
    confirmed_count = meeting.confirmed_attendance_count()
    required_quorum = meeting.effective_quorum_required()
    quorum_met = meeting.is_quorum_met()

    # Board members available to invite (if Chairman)
    invited_ids = set(attendances.values_list('member_id', flat=True))
    available_board_members = (
        User.objects.filter(
            role__in=[User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_VICE_CHAIRMAN],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        ).exclude(pk__in=invited_ids)
        if user_is_chairman else User.objects.none()
    )

    # Enrich agenda items with their active/closed ballot, opening request dossier, registry grievance, and whether current user already voted
    from apps.institutions.models import OpeningRequest
    enriched_items = []
    for item in agenda_items:
        ballot = item.ballots.order_by('-opened_at').first()
        has_voted = False
        if ballot:
            has_voted = CouncilBallotVoterRecord.objects.filter(ballot=ballot, voter=user).exists()
        reg_grv = item.registry_grievance
        # Only attach accreditation decision display if this agenda item is NOT a grievance appeal item
        decision_obj = (
            getattr(item.application, 'council_decision', None)
            if (item.application_id and not reg_grv)
            else None
        )
        opening_req = item.opening_requests.select_related(
            'institution', 'target_college', 'secretariat_memo_by', 'secgen_endorsed_by', 'field_report_submitted_by'
        ).first()
        surv_cycle = item.surveillance_cycles.first() if hasattr(item, 'surveillance_cycles') else None
        is_tiered_eval_item = bool(
            (item.evaluation_dossier_id or (item.application_id and item.item_category in [
                CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION,
                CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION,
                CouncilAgendaItem.ItemCategory.EXTERNAL_EVALUATION_REPORT,
            ]))
            and not reg_grv
            and not opening_req
            and not surv_cycle
        )
        ballot_analytics = ballot.get_tier_analytics() if ballot else None
        enriched_items.append({
            'item': item,
            'dossier': item.evaluation_dossier,
            'opening_request': opening_req,
            'registry_grievance': reg_grv,
            'surveillance_cycle': surv_cycle,
            'is_tiered_eval_item': is_tiered_eval_item,
            'ballot': ballot,
            'analytics': ballot_analytics,
            'has_voted': has_voted,
            'decision': decision_obj,
        })

    official_minutes = getattr(meeting, 'official_minutes', None)

    can_accept_invite = bool(
        my_attendance and
        my_attendance.status == CouncilMeetingAttendance.RSVPStatus.INVITED and
        meeting.status == CouncilMeeting.MeetingStatus.INVITATIONS_SENT
    )
    can_start_session = bool(
        user_is_chairman and
        meeting.status == CouncilMeeting.MeetingStatus.INVITATIONS_SENT and
        quorum_met
    )
    can_end_session = bool(
        user_is_chairman and
        meeting.status == CouncilMeeting.MeetingStatus.IN_SESSION
    )
    can_vote_in_session = bool(
        meeting.status == CouncilMeeting.MeetingStatus.IN_SESSION and
        my_attendance and
        my_attendance.is_eligible_voter()
    )
    can_issue_decisions = bool(
        user_is_chairman and
        meeting.status in [
            CouncilMeeting.MeetingStatus.ADJOURNED,
            CouncilMeeting.MeetingStatus.COMPLETED,
            CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
        ]
    )

    from .session_comparison_views import discover_meeting_comparable_files
    comparable_file_groups, comparable_registry = discover_meeting_comparable_files(meeting)

    return render(request, 'decisions/phase3_meeting_room.html', {
        'meeting': meeting,
        'enriched_items': enriched_items,
        'attendances': attendances,
        'confirmed_count': confirmed_count,
        'required_quorum': required_quorum,
        'quorum_met': quorum_met,
        'available_board_members': available_board_members,
        'my_attendance': my_attendance,
        'user_is_chairman': user_is_chairman,
        'can_accept_invite': can_accept_invite,
        'can_start_session': can_start_session,
        'can_end_session': can_end_session,
        'can_vote_in_session': can_vote_in_session,
        'can_issue_decisions': can_issue_decisions,
        'official_minutes': official_minutes,
        'opening_board_rec_choices': OpeningRequest.BoardRecommendation.choices,
        'accreditation_tiers': AccreditationTier.choices,
        'comparable_file_groups': comparable_file_groups,
        'comparable_files_count': len(comparable_registry),
    })


@login_required
def board_member_accept_invitation(request, meeting_pk):
    """
    ONLY an invited voting Board Member accepts their invitation to the meeting.
    Notifies EXCLUSIVELY COUNCIL_CHAIRMAN ONLY with updated quorum count.
    """
    meeting = get_object_or_404(CouncilMeeting, pk=meeting_pk)
    attendance = CouncilMeetingAttendance.objects.filter(
        meeting=meeting,
        member=request.user,
        attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
    ).first()

    if not attendance:
        return HttpResponseForbidden(
            "غير مصرح لك: قبول دعوة حضور الجلسة مخصص حصراً لأعضاء مجلس الإدارة المدعوين لهذه الجلسة."
        )

    if meeting.status != CouncilMeeting.MeetingStatus.INVITATIONS_SENT:
        messages.warning(request, "لا يمكن تعديل حالة قبول الدعوة في المرحلة الحالية للجلسة.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    if request.method == 'POST':
        with transaction.atomic():
            attendance.status = CouncilMeetingAttendance.RSVPStatus.CONFIRMED
            attendance.confirmed_at = timezone.now()
            attendance.is_currently_present = True
            attendance.save(update_fields=['status', 'confirmed_at', 'is_currently_present'])
            meeting.attendees.add(request.user)

            confirmed_count = meeting.confirmed_attendance_count()
            required_quorum = meeting.effective_quorum_required()
            quorum_text = "اكتمل النصاب القانوني ويمكنكم بدء الجلسة الآن!" if meeting.is_quorum_met() else "بانتظار استكمال النصاب"
            member_name = request.user.get_full_name() or request.user.username

            record_audit_log(
                user=request.user,
                action='PHASE3_BOARD_MEMBER_ACCEPTED_MEETING',
                target_model='CouncilMeetingAttendance',
                target_id=attendance.pk,
                details=f"موافقة عضو المجلس ({member_name}) على حضور الجلسة ({meeting.meeting_number}). النصاب: {confirmed_count}/{required_quorum}",
                request=request,
            )

            # STRICT NOTIFICATION: EXCLUSIVELY to COUNCIL_CHAIRMAN ONLY
            for chair in get_chairman_users():
                send_notification(
                    user=chair,
                    title=f"قبول دعوة الجلسة ({meeting.meeting_number}) من العضو {member_name}",
                    message=(
                        f"وافق عضو مجلس الإدارة ({member_name}) على حضور الجلسة رقم ({meeting.meeting_number}). "
                        f"النصاب الحالي: ({confirmed_count} من {required_quorum}) — {quorum_text}."
                    ),
                    url=f"/decisions/phase3/meetings/{meeting.pk}/",
                )

        messages.success(request, "تم تسجيل موافقتك على حضور الجلسة وإرسال إشعار القبول إلى رئيس مجلس الاعتماد.")

    if request.POST.get('from_hub'):
        return redirect('/decisions/board-member-hub/?section=1')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


# ==============================================================================
# 8. STEP 3.7: CHAIRMAN STARTS SESSION (STRICT QUORUM GUARD) -> NOTIFIES MEMBERS
# ==============================================================================

@login_required
def chairman_start_session(request, meeting_pk):
    """
    ONLY COUNCIL_CHAIRMAN starts the session — STRICTLY blocked until quorum is met!
    Opens ballots for all agenda items and notifies EXCLUSIVELY invited/confirmed Board Members.
    """
    if not is_chairman(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بدء جلسة مجلس الإدارة مخصص حصراً لرئيس مجلس الاعتماد."
        )

    meeting = get_object_or_404(CouncilMeeting, pk=meeting_pk)

    if meeting.status != CouncilMeeting.MeetingStatus.INVITATIONS_SENT:
        messages.warning(request, "يجب إرسال الدعوات للأعضاء أولاً قبل بدء الجلسة.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    if not meeting.is_quorum_met():
        messages.error(
            request,
            f"لا يمكن بدء الجلسة قبل اكتمال النصاب القانوني! الموافقون حالياً: ({meeting.confirmed_attendance_count()}) من أصل النصاب المطلوب ({meeting.effective_quorum_required()})."
        )
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    if request.method == 'POST':
        with transaction.atomic():
            meeting.status = CouncilMeeting.MeetingStatus.IN_SESSION
            meeting.meeting_time = meeting.meeting_time or timezone.now().time()
            meeting.save(update_fields=['status', 'meeting_time'])

            # Mark confirmed members as ATTENDED
            meeting.attendances.filter(
                status=CouncilMeetingAttendance.RSVPStatus.CONFIRMED
            ).update(status=CouncilMeetingAttendance.RSVPStatus.ATTENDED, arrival_time=timezone.now().time())

            # Open voting ballots for all docketed agenda items (and link to any docketed OpeningRequest!)
            for item in meeting.agenda_items.all():
                open_ballot = item.ballots.filter(status=CouncilBallot.BallotStatus.OPEN).first()
                if not open_ballot:
                    is_eval_tiered = bool(
                        (
                            item.evaluation_dossier_id
                            or (
                                item.application_id
                                and item.item_category in [
                                    CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION,
                                    CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION,
                                    CouncilAgendaItem.ItemCategory.EXTERNAL_EVALUATION_REPORT,
                                ]
                            )
                        )
                        and not item.registry_grievance_id
                        and not item.grievance_id
                        and not item.opening_requests.exists()
                        and not (hasattr(item, 'surveillance_cycles') and item.surveillance_cycles.exists())
                    )
                    open_ballot = CouncilBallot.objects.create(
                        meeting=meeting,
                        agenda_item=item,
                        application=item.application,
                        title=f"تصويت على: {item.title}",
                        proposed_decision_text=item.initial_recommendation or item.title,
                        voting_mode=CouncilBallot.VotingMode.SECRET,
                        ballot_scheme=(
                            CouncilBallot.BallotScheme.TIERED_ACCREDITATION
                            if is_eval_tiered
                            else CouncilBallot.BallotScheme.STANDARD
                        ),
                        status=CouncilBallot.BallotStatus.OPEN,
                        opened_by=request.user,
                    )
                item.opening_requests.filter(docketed_ballot__isnull=True).update(docketed_ballot=open_ballot)
                item.docketed_grievances.filter(docketed_ballot__isnull=True).update(docketed_ballot=open_ballot)
                item.status = CouncilAgendaItem.ItemStatus.VOTING_OPEN
                item.save(update_fields=['status'])

            record_audit_log(
                user=request.user,
                action='PHASE3_CHAIRMAN_STARTED_SESSION',
                target_model='CouncilMeeting',
                target_id=meeting.pk,
                details=f"بدء جلسة مجلس الاعتماد ({meeting.meeting_number}) بعد اكتمال النصاب ({meeting.confirmed_attendance_count()}/{meeting.effective_quorum_required()}).",
                request=request,
            )

            # STRICT NOTIFICATION: EXCLUSIVELY to the invited/confirmed Board Members (excluding the presiding Chairman who just started the session)
            invited_members = _dedupe_users([
                att.member for att in meeting.attendances.filter(
                    attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER
                ).exclude(member_id=request.user.pk).select_related('member')
            ])
            for member in invited_members:
                send_notification(
                    user=member,
                    title=f"بدأت الآن جلسة مجلس الاعتماد رقم ({meeting.meeting_number})",
                    message=(
                        f"أعلن رئيس مجلس الاعتماد الأكاديمي بدء الجلسة رقم ({meeting.meeting_number}) "
                        f"بعد اكتمال النصاب القانوني وفتح باب التصويت على البنود والملفات المدرجة. "
                        f"اضغط للدخول إلى الجلسة والإدلاء بصوتك الآن."
                    ),
                    url=f"/decisions/phase3/meetings/{meeting.pk}/",
                )

        messages.success(request, f"تم بدء الجلسة ({meeting.meeting_number}) وفتح باب التصويت وإشعار أعضاء المجلس بنجاح.")

    if request.POST.get('from_hub'):
        return redirect('/decisions/chairman-hub/?section=2')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


# ==============================================================================
# 9. STEP 3.8: BOARD MEMBER CASTS VOTE & CHAIRMAN ENDS SESSION
# ==============================================================================

@login_required
def board_member_cast_vote(request, ballot_pk):
    """
    ONLY eligible invited/attending voting Board Members (including Council Chairman) cast their vote
    while session is IN_SESSION and quorum is met. Supports BOTH PUBLIC and SECRET voting modes.
    """
    from django.http import HttpResponseNotAllowed
    from .models import CouncilPublicVote

    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    ballot = get_object_or_404(CouncilBallot.objects.select_related('meeting', 'agenda_item', 'application'), pk=ballot_pk)
    meeting = ballot.meeting

    attendance = CouncilMeetingAttendance.objects.filter(meeting=meeting, member=request.user).first()
    is_presiding_chair = (
        request.user.role == User.Roles.COUNCIL_CHAIRMAN
        or (meeting.chairperson_user_id and meeting.chairperson_user_id == request.user.pk)
    )
    if is_presiding_chair and not attendance:
        attendance = CouncilMeetingAttendance.objects.create(
            meeting=meeting,
            member=request.user,
            attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
            status=CouncilMeetingAttendance.RSVPStatus.ATTENDED,
            is_currently_present=True,
        )

    if not (attendance and attendance.is_eligible_voter()):
        return HttpResponseForbidden(
            "غير مصرح لك بالتصويت: حق التصويت مخصص حصراً لأعضاء مجلس الإدارة المدعوين والحاضرين في هذه الجلسة."
        )

    if meeting.status != CouncilMeeting.MeetingStatus.IN_SESSION or ballot.status != CouncilBallot.BallotStatus.OPEN:
        return HttpResponseForbidden("التصويت مغلق حالياً؛ لا يمكن التصويت إلا أثناء انعقاد الجلسة.")

    if not meeting.is_quorum_met():
        return HttpResponseForbidden("تعذر قبول الصوت: النصاب القانوني للجلسة غير مكتمل حالياً.")

    if ballot.is_member_conflicted(request.user):
        return HttpResponseForbidden("يُحظر تصويتك على هذا البند لوجود تعارض مصالح مسجل.")

    if CouncilBallotVoterRecord.objects.filter(ballot=ballot, voter=request.user).exists():
        messages.warning(request, "لقد أدليت بصوتك مسبقاً في هذا البند.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    choice = request.POST.get('vote_choice', '').strip()
    abstain_reason = (
        request.POST.get('abstain_justification', '').strip()
        or request.POST.get('voter_notes', '').strip()
    )
    voter_recs = request.POST.get('voter_recommendations', '').strip()
    valid_choices = dict(CouncilSecretVote.VoteChoice.choices)
    if choice not in valid_choices:
        messages.error(request, "يرجى اختيار خيار تصويت صحيح.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    with transaction.atomic():
        CouncilBallotVoterRecord.objects.create(ballot=ballot, voter=request.user)
        if ballot.voting_mode == CouncilBallot.VotingMode.PUBLIC:
            CouncilPublicVote.objects.create(
                ballot=ballot,
                voter=request.user,
                vote_choice=choice,
                justification=abstain_reason,
                recommendations=voter_recs,
            )
        else:
            vote_hash = hashlib.sha256(f"{ballot.pk}:{choice}:{uuid.uuid4()}".encode()).hexdigest()
            CouncilSecretVote.objects.create(
                ballot=ballot,
                vote_choice=choice,
                abstain_justification=abstain_reason,
                voter_recommendations=voter_recs,
                cast_hash=vote_hash,
            )
        record_audit_log(
            user=request.user,
            action='PHASE3_BOARD_MEMBER_VOTED',
            target_model='CouncilBallot',
            target_id=ballot.pk,
            details=f"مشاركة عضو المجلس بالتصويت ({ballot.get_voting_mode_display()}) في الجلسة ({meeting.meeting_number}).",
            request=request,
        )

    messages.success(request, "تم تسجيل صوتك وملاحظاتك بنجاح في سجل الاقتراع.")

    if request.POST.get('from_hub'):
        return redirect('/decisions/board-member-hub/?section=2')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


@login_required
def chairman_end_session(request, meeting_pk):
    """
    ONLY COUNCIL_CHAIRMAN concludes the session and tallies all voting ballots.
    Generates complete tiered percentage breakdown + anonymized member notes/recommendations
    in the extracted CouncilMeetingMinutes.
    """
    if not is_chairman(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنهاء الجلسة وفرز نتائج التصويت مخصص حصراً لرئيس مجلس الاعتماد."
        )

    meeting = get_object_or_404(CouncilMeeting, pk=meeting_pk)
    if meeting.status != CouncilMeeting.MeetingStatus.IN_SESSION:
        messages.warning(request, "الجلسة ليست منعقدة حالياً.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    if request.method == 'POST':
        tie_break = request.POST.get('chairperson_tie_break', '').strip() or None
        with transaction.atomic():
            from .models import CouncilMeetingMinutes
            ballot_lines = []
            for ballot in meeting.ballots.filter(status=CouncilBallot.BallotStatus.OPEN):
                ballot.closed_by = request.user
                ballot.tally_results(chairperson_tie_break=tie_break)
                analytics = ballot.get_tier_analytics()
                if analytics['is_tiered']:
                    pct_map = {t['code']: f"{t['count']} ({t['percentage']}%)" for t in analytics['tiers']}
                    line = (
                        f"- {ballot.title}:\n"
                        f"  ذهبي: {pct_map['GOLD']} | فضي: {pct_map['SILVER']} | "
                        f"برونزي: {pct_map['BRONZE']} | جيد: {pct_map['GOOD']} | "
                        f"لا يوافق/مرفوض: {pct_map['DENIED']}\n"
                        f"  النتيجة المعتمدة: {analytics['final_result_ar']}"
                    )
                    if analytics['member_notes']:
                        notes_str = "؛ ".join(
                            (n['notes'] + (" — توصية: " + n['recommendations'] if n['recommendations'] else "")).strip(" —")
                            for n in analytics['member_notes']
                        )
                        line += f"\n  ملاحظات وتوصيات الأعضاء: {notes_str}"
                    ballot_lines.append(line)
                else:
                    ballot_lines.append(
                        f"- {ballot.title}: موافق/كامل ({ballot.votes_full_count}) | "
                        f"مشروط/إعادة تقييم ({ballot.votes_conditional_count}) | "
                        f"رفض/تأييد ({ballot.votes_denied_count}) | "
                        f"امتناع ({ballot.votes_abstain_count}) — النتيجة: {analytics['final_result_ar']}"
                    )

            extracted_summary = (
                f"خلاصة محضر وتقرير نتائج الجلسة رقم ({meeting.meeting_number}) بتاريخ ({meeting.meeting_date}):\n"
                f"عدد الحاضرين المؤهلين: ({meeting.confirmed_attendance_count()}) من النصاب المطلوب ({meeting.effective_quorum_required()}).\n"
                + ("\n".join(ballot_lines) if ballot_lines else "لا توجد صناديق اقتراع مفتوحة.")
            )
            meeting.status = CouncilMeeting.MeetingStatus.COMPLETED
            meeting.end_time = timezone.now().time()
            meeting.minutes_summary = extracted_summary
            meeting.save(update_fields=['status', 'end_time', 'minutes_summary'])

            # Auto-extract official CouncilMeetingMinutes record for immediate reporting & printing
            CouncilMeetingMinutes.objects.update_or_create(
                meeting=meeting,
                defaults={
                    'minutes_number': f"MIN-{meeting.meeting_date.year}-{meeting.pk:04d}",
                    'opening_statement': (
                        f"افتُتحت جلسة مجلس الاعتماد الأكاديمي رقم ({meeting.meeting_number}) برئاسة "
                        f"{meeting.chairperson_name} بتاريخ {meeting.meeting_date} بعد اكتمال النصاب القانوني "
                        f"({meeting.confirmed_attendance_count()}/{meeting.effective_quorum_required()})."
                    ),
                    'discussions_record': meeting.meeting_agenda,
                    'decisions_record': extracted_summary,
                    'closing_statement': f"اختُتمت الجلسة رسمياً الساعة {meeting.end_time.strftime('%H:%M')} وتم فرز نتائج الاقتراع السري واستخلاص النسب والتوصيات.",
                    'prepared_by': request.user,
                },
            )

            record_audit_log(
                user=request.user,
                action='PHASE3_CHAIRMAN_ENDED_SESSION',
                target_model='CouncilMeeting',
                target_id=meeting.pk,
                details=f"إنهاء الجلسة ({meeting.meeting_number}) واستخلاص تقرير ومحضر الجلسة وفرز نتائج التصويت والنسب.",
                request=request,
            )

        messages.success(request, f"تم إنهاء الجلسة ({meeting.meeting_number}) وفرز النتائج والنسب المئوية واستخلاص تقرير الجلسة بنجاح. يمكنك الآن مراجعة التقرير وإصدار القرار النهائي.")

    if request.POST.get('from_hub'):
        return redirect('/decisions/chairman-hub/?section=3')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


# ==============================================================================
# 10. STEP 3.9: CHAIRMAN ISSUES OFFICIAL FINAL ACCREDITATION DECISION
# ==============================================================================

@login_required
def chairman_issue_final_decision(request, app_pk):
    """
    ONLY COUNCIL_CHAIRMAN issues the official Final Accreditation Decision after reviewing
    the concluded session's voting results. Generates Digital Certificate if accredited.
    CB-3 / CB-6:
      - Enforces immutable terminal lock (cannot overwrite an already-issued decision).
      - Enforces ballot outcome alignment when a ballot exists for (meeting, application).
      - Uses absolute QR verification URL, calendar-anniversary expiry, and records status history.
    """
    from apps.operations.deadline_engine import calculate_calendar_anniversary
    from apps.accreditation.models import ApplicationStatusHistory
    from .views import allowed_decision_types_for_ballot

    if not is_chairman(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إصدار القرار النهائي للاعتماد بناءً على نتائج التصويت مخصص حصراً لرئيس مجلس الاعتماد."
        )

    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=app_pk,
    )
    dossier = getattr(application, 'council_dossier', None)
    if not dossier or not dossier.docketed_meeting:
        messages.error(request, "هذا الملف غير مدرج في جلسة لمجلس الإدارة بعد.")
        return redirect('decisions:phase3_dossier_detail', app_pk=app_pk)

    # CB-3: Immutable Decision Lock — finalized accreditation decrees cannot be overwritten silently
    if dossier.status == CouncilEvaluationDossier.DossierStatus.DECIDED or AccreditationDecision.objects.filter(application=application).exists():
        return HttpResponseForbidden(
            "تم إصدار القرار النهائي لمجلس الاعتماد لهذا الطلب مسبقاً وهو مقفل قانونياً؛ لا يجوز تعديله إلا عبر مسار التظلم والطعن الرسمي."
        )

    meeting = dossier.docketed_meeting
    if meeting.status not in [
        CouncilMeeting.MeetingStatus.ADJOURNED,
        CouncilMeeting.MeetingStatus.COMPLETED,
        CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
    ]:
        messages.error(request, "لا يمكن إصدار القرار النهائي قبل إنهاء الجلسة وفرز نتائج التصويت.")
        return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

    ballot = CouncilBallot.objects.filter(meeting=meeting, application=application).order_by('-closed_at').first()

    if request.method == 'POST':
        decision_type = request.POST.get('decision_type', '').strip()
        accreditation_tier = request.POST.get('accreditation_tier', '').strip()
        decree_number = request.POST.get('decree_number', '').strip() or f"قرار-مجلس-{timezone.now().year}-{application.pk:04d}"
        validity_years_str = request.POST.get('validity_years', '5').strip()
        justifications = request.POST.get('legal_justifications', '').strip()
        corrective = request.POST.get('corrective_requirements', '').strip()

        if decision_type not in dict(AccreditationDecision.DecisionType.choices):
            messages.error(request, "يرجى اختيار نوع قرار اعتماد صحيح.")
            return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

        # CB-3: Strict Ballot Outcome Integrity Check whenever a ballot exists for this application
        if ballot is not None:
            if ballot.status != CouncilBallot.BallotStatus.CLOSED:
                return HttpResponseForbidden("لا يمكن إصدار القرار قبل إغلاق الاقتراع وفرز الأصوات.")
            if ballot.final_result == 'TIE_PENDING_CHAIRPERSON':
                return HttpResponseForbidden("نتيجة الاقتراع متعادلة وتنتظر ترجيح رئيس المجلس قبل إصدار القرار.")
            allowed_types = allowed_decision_types_for_ballot(ballot)
            if allowed_types and decision_type not in allowed_types:
                return HttpResponseForbidden(
                    f"مخالفة لنتيجة تصويت المجلس: نوع القرار المطلوب ({decision_type}) لا يتطابق مع نتيجة الاقتراع المفرزة ({ballot.final_result})."
                )

        if AccreditationDecision.objects.filter(decree_number=decree_number).exists():
            messages.error(request, f"رقم القرار ({decree_number}) مسجل مسبقاً؛ يرجى إدخال رقم قرار فريد.")
            return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)

        # Resolve Accreditation Tier (defaults to ballot.winning_tier when accredited)
        if decision_type in [
            AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
        ]:
            if accreditation_tier not in dict(AccreditationTier.choices):
                accreditation_tier = (ballot.winning_tier if ballot else '') or ''
        else:
            accreditation_tier = ''

        try:
            validity_years = max(0, int(validity_years_str))
        except ValueError:
            validity_years = 5 if decision_type == AccreditationDecision.DecisionType.FULL_ACCREDITATION else 2

        today = timezone.now().date()
        start_dt = today if decision_type in [
            AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
        ] else None
        expiry_dt = calculate_calendar_anniversary(start_dt, validity_years) if (start_dt and validity_years > 0) else None

        votes_for = ballot.votes_approve_count if ballot else 0
        votes_against = ballot.votes_reject_count if ballot else 0
        tier_display = dict(AccreditationTier.choices).get(accreditation_tier, '')
        tier_clause = f" — الدرجة الممنوحة: [{tier_display}]" if tier_display else ""

        with transaction.atomic():
            decision = AccreditationDecision.objects.create(
                application=application,
                meeting=meeting,
                decision_type=decision_type,
                accreditation_tier=accreditation_tier,
                decree_number=decree_number,
                decision_date=today,
                validity_years=validity_years,
                start_date=start_dt,
                expiry_date=expiry_dt,
                legal_justifications=justifications or f"بناءً على نتائج التصويت في الجلسة ({meeting.meeting_number}) (مؤيد: {votes_for} / معارض: {votes_against}){tier_clause}.",
                corrective_requirements=corrective,
                votes_in_favor=votes_for,
                votes_against=votes_against,
            )

            # Generate official Digital Certificate & AUTOMATICALLY publish to National Registry + QR
            cert = None
            if decision_type in [
                AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            ]:
                now_ts = timezone.now()
                cert, created_cert = AccreditationCertificate.objects.get_or_create(
                    decision=decision,
                    defaults={
                        'national_registry_code': f"CAQA-CERT-{now_ts.year}-{application.pk:04d}",
                        'issue_date': today,
                        'status': AccreditationCertificate.CertificateStatus.ACTIVE,
                        'chairman_signed_by': request.user,
                        'chairman_signed_at': now_ts,
                        'is_published_in_registry': True,
                        'published_in_registry_at': now_ts,
                        'published_in_registry_by': request.user,
                        'registry_verification_notes': (
                            f"تم الإدراج والتنفيذ التلقائي الفوري في السجل الوطني للاعتماد ورمز QR "
                            f"بموجب قرار مجلس الإدارة رقم ({decree_number}){tier_clause}."
                        ),
                    }
                )
                if not created_cert:
                    cert.chairman_signed_by = request.user
                    cert.chairman_signed_at = now_ts
                    cert.is_published_in_registry = True
                    cert.published_in_registry_at = cert.published_in_registry_at or now_ts
                    cert.published_in_registry_by = cert.published_in_registry_by or request.user
                cert.generate_qr_code(request.build_absolute_uri(f"/decisions/verify/{cert.certificate_uuid}/"))
                cert.save()

                record_audit_log(
                    user=request.user,
                    action='CERTIFICATE_AUTO_PUBLISHED_TO_NATIONAL_REGISTRY',
                    target_model='AccreditationCertificate',
                    target_id=cert.pk,
                    details=(
                        f"تنفيذ تلقائي فوري في السجل الوطني ورمز QR للشهادة ({cert.national_registry_code}) "
                        f"لـ ({application.institution.name}){tier_clause}."
                    ),
                    request=request,
                )

                # Instantly synchronize newly issued tiered certificate into My Library (مكتبتي)
                try:
                    from apps.accounts.library_service import sync_system_assets_to_library
                    sync_system_assets_to_library()
                except Exception:
                    pass

                # Auto-draft External Track Notices (Ministry of Higher Education + Medical Council if medical track)
                from apps.decisions.models import AccreditationExternalNotice
                from apps.accreditation.models import AccreditationTrackType

                target_label = (
                    f"برنامج ({application.program.name}) بجامعة ({application.institution.name})"
                    if application.program else f"مؤسسة ({application.institution.name})"
                )
                ministry_notice_num = f"EXT-MOHE-{now_ts.year}-{application.pk:04d}"
                AccreditationExternalNotice.objects.get_or_create(
                    decision=decision,
                    target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
                    defaults={
                        'certificate': cert,
                        'notice_number': ministry_notice_num,
                        'target_authority_name': 'معالي وزير التعليم العالي والبحث العلمي',
                        'memo_subject': f"إخطار رسمي بصدور قرار الاعتماد الأكاديمي لـ {target_label}",
                        'memo_body': (
                            f"معالي وزير التعليم العالي والبحث العلمي المحترم،\n"
                            f"تحية طيبة وبعد،\n"
                            f"نرفق لمعاليكم صورة طبق الأصل من قرار مجلس الاعتماد الأكاديمي رقم ({decree_number}) "
                            f"بتاريخ ({today}) وشهادة الاعتماد رقم ({cert.national_registry_code}) القاضي بمنح "
                            f"[{decision.get_decision_type_display()}] لـ {target_label} لمدة ({validity_years}) سنوات "
                            f"(من {start_dt} حتى {expiry_dt})؛ وذلك للتكرم بالتوجيه بإدراجه ضمن قوائم التعليم العالي المعتمد رسمياً وتحديث بيانات التنسيق والقبول."
                        ),
                        'status': AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN,
                    }
                )

                if application.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
                    med_notice_num = f"EXT-MED-{now_ts.year}-{application.pk:04d}"
                    AccreditationExternalNotice.objects.get_or_create(
                        decision=decision,
                        target_authority_type=AccreditationExternalNotice.AuthorityType.SUPREME_MEDICAL_COUNCIL,
                        defaults={
                            'certificate': cert,
                            'notice_number': med_notice_num,
                            'target_authority_name': 'رئيس المجلس الطبي الأعلى',
                            'memo_subject': f"إخطار رسمي بالاعتماد البرامجي الطبي لـ {target_label}",
                            'memo_body': (
                                f"الأخ/ رئيس المجلس الطبي الأعلى المحترم،\n"
                                f"نحيطكم علماً بصدور قرار مجلس الاعتماد الأكاديمي رقم ({decree_number}) "
                                f"بمنح [{decision.get_decision_type_display()}] لـ {target_label} بموجب الشهادة رقم ({cert.national_registry_code}) "
                                f"السارية حتى ({expiry_dt})؛ وذلك للاعتماد والعمل بموجبه في سجلاتكم المهنية."
                            ),
                            'status': AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN,
                        }
                    )

            # Map final ApplicationStatus
            status_map = {
                AccreditationDecision.DecisionType.FULL_ACCREDITATION: ApplicationStatus.FULL_ACCREDITATION,
                AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION: ApplicationStatus.CONDITIONAL_ACCREDITATION,
                AccreditationDecision.DecisionType.POSTPONED: ApplicationStatus.DENIED,
                AccreditationDecision.DecisionType.DENIED: ApplicationStatus.DENIED,
            }
            application.status = status_map[decision_type]
            application.current_stage = StageChoices.STAGE_7 if decision_type in [
                AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            ] else StageChoices.STAGE_6
            application.save(update_fields=['status', 'current_stage'])

            dossier.status = CouncilEvaluationDossier.DossierStatus.DECIDED
            dossier.save(update_fields=['status', 'updated_at'])

            CouncilAgendaItem.objects.filter(meeting=meeting, application=application).update(
                status=CouncilAgendaItem.ItemStatus.DECIDED
            )

            final_rep = getattr(application, 'final_evaluation_report', None)
            if final_rep:
                final_rep.workflow_stage = FinalExternalEvaluationReport.WorkflowStep.DISCUSSED_IN_COUNCIL
                final_rep.council_discussion_date = today
                final_rep.save(update_fields=['workflow_stage', 'council_discussion_date'])

            record_audit_log(
                user=request.user,
                action='PHASE3_FINAL_DECISION_ISSUED',
                target_model='AccreditationDecision',
                target_id=decision.pk,
                details=f"إصدار القرار النهائي ({decision.get_decision_type_display()}) برقم ({decree_number}) للطلب ({application.application_number}).",
                request=request,
            )

            # Parallel Track Notifications (Execution & Public Promulgation)
            # 1) University Trio: Certificate signed & ready for download
            uni_url = f"/decisions/certificate/{cert.pk}/" if cert else f"/accreditation/{application.pk}/"
            for recip in _dedupe_users(get_university_decision_trio(application)):
                send_notification(
                    user=recip,
                    title=f"صدور وتوقيع قرار وشهادة الاعتماد الأكاديمي ({decree_number})",
                    message=(
                        f"وقع رئيس مجلس الاعتماد الأكاديمي القرار النهائي رقم ({decree_number}) "
                        f"لـ ({application.institution.name}): [{decision.get_decision_type_display()}]. "
                        + (f"الشهادة رقم ({cert.national_registry_code}) جاهزة للعرض والتحميل، وجارٍ تفعيل نشرها في السجل الوطني عبر الأمانة العامة." if cert else "")
                    ),
                    url=uni_url,
                )

            # 2) General Secretariat (SecGen + DG Accreditation + Secretariat): Execute Registry Publication & External Ministry Notice
            sec_roles = [
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.DG_ACCREDITATION,
                User.Roles.COUNCIL_SECRETARY,
            ]
            sec_users = list(User.objects.filter(role__in=sec_roles, is_active=True, approval_status=User.ApprovalStatus.APPROVED))
            for s_user in _dedupe_users(sec_users):
                s_url = (
                    "/accreditation/secgen-hub/?section=4"
                    if s_user.role == User.Roles.COUNCIL_SECRETARY_GENERAL
                    else ("/accreditation/dg-accreditation-hub/?section=3" if s_user.role == User.Roles.DG_ACCREDITATION else "/accreditation/secretariat-hub/?section=7")
                )
                send_notification(
                    user=s_user,
                    title=f"تكليف بالتنفيذ والإشهار: قرار الاعتماد ({decree_number})",
                    message=(
                        f"وقع رئيس المجلس القرار النهائي رقم ({decree_number}) لـ ({application.institution.name}) "
                        f"[{decision.get_decision_type_display()}]. يرجى مراجعة بيانات الشهادة وتفعيل النشر في السجل الوطني ورمز QR، "
                        f"واستكمال مسودة مذكرة الإخطار لوزارة التعليم العالي والجهات السيادية."
                    ),
                    url=s_url,
                )

            # Auto-activate Stage 1 of the 6-Stage Continuous Improvement & Surveillance Cycle (A1)
            if decision_type in [
                AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            ]:
                from apps.surveillance.cycle_service import auto_activate_improvement_cycle
                auto_activate_improvement_cycle(decision, actor=request.user, request=request, notify=True)

            # 3) Media Director: Heads-up to track prerequisites before public press release
            if cert:
                media_users = list(User.objects.filter(role=User.Roles.MEDIA_DIRECTOR, is_active=True, approval_status=User.ApprovalStatus.APPROVED))
                for m_user in media_users:
                    send_notification(
                        user=m_user,
                        title=f"قرار اعتماد جديد بانتظار استكمال شروط الإعلان العام ({decree_number})",
                        message=(
                            f"صدر القرار رقم ({decree_number}) وشهادة ({cert.national_registry_code}) لـ ({application.institution.name}). "
                            f"سيتم تفعيل زر نشر البيان الصحفي تلقائياً فور استكمال النشر في السجل الوطني وإخطار وزارة التعليم العالي."
                        ),
                        url="/decisions/media-hub/?section=1",
                    )

        messages.success(
            request,
            f"تم توقيع وإصدار القرار النهائي ({decision.get_decision_type_display()}) برقم ({decree_number}) بنجاح، وبدأت مرحلة التنفيذ والإشهار في المسارين الداخلي والخارجي."
        )

    if request.POST.get('from_hub'):
        return redirect('/decisions/chairman-hub/?section=3')
    return redirect('decisions:phase3_meeting_room', meeting_pk=meeting.pk)


# ==============================================================================
# 11. OFFICIAL PRINTABLE SESSION VOTING RESULTS & ANALYTICS REPORT
# ==============================================================================

@login_required
def phase3_session_results_report(request, meeting_pk):
    """
    Official Printable Council Session Voting Results Report (تقرير نتائج التصويت ومداولات الجلسة):
    Shows exact counts & percentages (%) for Gold, Silver, Bronze, Good, and Denied votes,
    the winning accreditation tier, anonymized member observations & recommendations,
    and direct decision issuance status/actions for the Council Chairman.
    """
    meeting = get_object_or_404(
        CouncilMeeting.objects.select_related('chairperson_user', 'secretary_user'),
        pk=meeting_pk,
    )
    user = request.user
    is_invited_or_attendee = CouncilMeetingAttendance.objects.filter(meeting=meeting, member=user).exists()
    is_authorized = bool(
        user.is_superuser
        or is_invited_or_attendee
        or user.role in [
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.ADMIN,
        ]
    )
    if not is_authorized:
        return HttpResponseForbidden(
            "غير مصرح لك بالاطلاع على تقرير نتائج التصويت لهذه الجلسة."
        )

    attendances = list(meeting.attendances.select_related('member').all())
    agenda_items = meeting.agenda_items.select_related(
        'application__institution',
        'application__program__college',
        'evaluation_dossier',
        'registry_grievance__institution',
    ).prefetch_related('ballots', 'discussions__speaker').all()

    report_items = []
    for item in agenda_items:
        ballot = item.ballots.order_by('-closed_at', '-opened_at').first()
        analytics = ballot.get_tier_analytics() if ballot else None
        decision_obj = (
            getattr(item.application, 'council_decision', None)
            if (item.application_id and not item.registry_grievance_id)
            else None
        )
        cert_obj = getattr(decision_obj, 'certificate', None) if decision_obj else None
        report_items.append({
            'item': item,
            'ballot': ballot,
            'analytics': analytics,
            'decision': decision_obj,
            'certificate': cert_obj,
            'discussions': list(item.discussions.all()),
        })

    sec_general_user = User.objects.filter(
        role=User.Roles.COUNCIL_SECRETARY_GENERAL, is_active=True
    ).first()
    chairman_user = meeting.chairperson_user or User.objects.filter(
        role=User.Roles.COUNCIL_CHAIRMAN, is_active=True
    ).first()

    can_issue_decisions = bool(
        is_chairman(user)
        and meeting.status in [
            CouncilMeeting.MeetingStatus.ADJOURNED,
            CouncilMeeting.MeetingStatus.COMPLETED,
            CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
        ]
    )

    return render(request, 'decisions/phase3_session_results_report.html', {
        'meeting': meeting,
        'attendances': attendances,
        'confirmed_count': meeting.confirmed_attendance_count(),
        'required_quorum': meeting.effective_quorum_required(),
        'quorum_met': meeting.is_quorum_met(),
        'report_items': report_items,
        'chairman_user': chairman_user,
        'sec_general_user': sec_general_user,
        'can_issue_decisions': can_issue_decisions,
        'accreditation_tiers': AccreditationTier.choices,
        'official_minutes': getattr(meeting, 'official_minutes', None),
    })
