"""
Phase 1 Strict Workflow Views & Helpers (المرحلة الأولى من دورة الاعتماد الأكاديمي)
===================================================================================
Exact stakeholder chain:
1. Quality Officer (COLLEGE_QUALITY_OFFICER / INSTITUTION_OFFICER):
   Creates application, selects track, sends application report:
   - Multi-college university (with college) -> College Dean (PENDING_DEAN_APPROVAL)
   - Single-college private university / university-wide -> University President directly (PENDING_PRESIDENT_APPROVAL)
2. College Dean (COLLEGE_DEAN of that specific college):
   Receives notification, opens report, signs, forwards -> University President (PENDING_PRESIDENT_APPROVAL)
3. University President (UNIVERSITY_PRESIDENT of that institution):
   Receives notification, opens report, signs, officially submits -> DG Accreditation & Licensing ONLY (PENDING_REVIEW)
4. DG Accreditation & Licensing (DG_ACCREDITATION ONLY):
   Receives notification (EXCLUSIVELY), opens report, verifies signatures & completeness,
   refers -> DG Finance & Admin (PENDING_FINANCE_ESTIMATION)
5. DG Finance & Admin (DG_FINANCE_ADMIN ONLY):
   Receives notification (EXCLUSIVELY), opens report, determines financial cost & breakdown,
   returns -> DG Accreditation & Licensing (PENDING_DG_FINAL_DECISION)
6. DG Accreditation & Licensing (DG_ACCREDITATION ONLY):
   Receives notification (EXCLUSIVELY), reviews report + cost, makes decision:
   - Approve -> ACCEPTED_PENDING_SELF_EVALUATION + notifies University President, College Dean (if applicable), and Quality Officer
   - Reject  -> REJECTED with Rejection Reason Report + notifies University President, College Dean (if applicable), and Quality Officer
"""
from decimal import Decimal, InvalidOperation
from django.shortcuts import get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.core.exceptions import ValidationError

from apps.accounts.models import User, record_audit_log, send_notification
from apps.operations.models import Invoice, FeeSchedule
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    StageChoices,
)
from .workflow import WorkflowEngine


# ==============================================================================
# 1. STRICT ROLE & SCOPE AUTHORIZATION HELPERS (التحقق الصارم من الصلاحيات)
# ==============================================================================

def is_authorized_quality_officer(user, application=None):
    """Only COLLEGE_QUALITY_OFFICER or INSTITUTION_OFFICER within their own institution/college."""
    if not user or not user.is_authenticated:
        return False
    if user.role not in [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER]:
        return False
    if not user.institution_id:
        return False
    if application is None:
        return True
    if application.institution_id != user.institution_id:
        return False
    if user.role == User.Roles.COLLEGE_QUALITY_OFFICER:
        eff_college = application.effective_college
        if eff_college and user.college_id and eff_college.id != user.college_id:
            if eff_college.quality_officer_user_id != user.id and application.applicant_user_id != user.id:
                return False
    return True


def is_authorized_college_dean(user, application):
    """Only the COLLEGE_DEAN of the specific college and institution."""
    if not user or not user.is_authenticated:
        return False
    if user.role != User.Roles.COLLEGE_DEAN:
        return False
    if not user.institution_id or application.institution_id != user.institution_id:
        return False
    eff_college = application.effective_college
    if not eff_college:
        return False
    return (
        (user.college_id == eff_college.id) or
        (eff_college.dean_user_id == user.id)
    )


def is_authorized_university_president(user, application):
    """Only the UNIVERSITY_PRESIDENT of the specific institution."""
    if not user or not user.is_authenticated:
        return False
    if user.role != User.Roles.UNIVERSITY_PRESIDENT:
        return False
    if not user.institution_id or application.institution_id != user.institution_id:
        return False
    return True


def is_authorized_dg_accreditation(user):
    """Only DG_ACCREDITATION (مدير عام الاعتماد والتراخيص) or superuser."""
    return bool(user and user.is_authenticated and (user.role == User.Roles.DG_ACCREDITATION or user.is_superuser))


def is_authorized_dg_finance(user):
    """Only DG_FINANCE_ADMIN (مدير عام الشؤون المالية والإدارية) or superuser."""
    return bool(user and user.is_authenticated and (user.role == User.Roles.DG_FINANCE_ADMIN or user.is_superuser))


def verify_phase1_report_access(user, application):
    """
    Strictly controls who can view /accreditation/<pk>/report/ at each Phase 1 stage.
    During Phase 1 in-progress statuses, ONLY the designated stakeholders involved up to that step may view it.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True

    status = application.status

    # 1. Draft: ONLY the Quality Officer of this institution/college
    if status == ApplicationStatus.DRAFT:
        return is_authorized_quality_officer(user, application)

    # 2. Pending Dean Approval: ONLY Quality Officer + College Dean of that college
    if status == ApplicationStatus.PENDING_DEAN_APPROVAL:
        return (
            is_authorized_quality_officer(user, application) or
            is_authorized_college_dean(user, application)
        )

    # 3. Pending President Approval: ONLY Quality Officer + College Dean (if any) + University President
    if status == ApplicationStatus.PENDING_PRESIDENT_APPROVAL:
        return (
            is_authorized_quality_officer(user, application) or
            is_authorized_college_dean(user, application) or
            is_authorized_university_president(user, application)
        )

    # 4. Pending Review (arrived at Secretariat Central Hub): University stakeholders + Secretariat + DG Accreditation
    if status == ApplicationStatus.PENDING_REVIEW:
        return (
            is_authorized_quality_officer(user, application) or
            is_authorized_college_dean(user, application) or
            is_authorized_university_president(user, application) or
            user.role == User.Roles.COUNCIL_SECRETARY or
            is_authorized_dg_accreditation(user)
        )

    # 5. Pending Finance Cost Estimation OR Pending DG Final Decision:
    # University stakeholders + Secretariat + DG Accreditation + DG Finance
    if status in [ApplicationStatus.PENDING_FINANCE_ESTIMATION, ApplicationStatus.PENDING_DG_FINAL_DECISION]:
        return (
            is_authorized_quality_officer(user, application) or
            is_authorized_college_dean(user, application) or
            is_authorized_university_president(user, application) or
            user.role == User.Roles.COUNCIL_SECRETARY or
            is_authorized_dg_accreditation(user) or
            is_authorized_dg_finance(user)
        )

    # 6. Rejected or Approved (Phase 1 complete -> Phase 2+):
    # University stakeholders (scoped) + DG Accreditation + DG Finance + Council/Secretariat/Reviewers
    if user.role in [
        User.Roles.COLLEGE_QUALITY_OFFICER,
        User.Roles.INSTITUTION_OFFICER,
        User.Roles.COLLEGE_DEAN,
        User.Roles.UNIVERSITY_PRESIDENT,
    ]:
        return (
            is_authorized_quality_officer(user, application) or
            is_authorized_college_dean(user, application) or
            is_authorized_university_president(user, application)
        )

    if status == ApplicationStatus.REJECTED:
        return (
            is_authorized_dg_accreditation(user)
            or is_authorized_dg_finance(user)
            or user.role in [User.Roles.COUNCIL_SECRETARY, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.ADMIN]
        )

    # For ACCEPTED_PENDING_SELF_EVALUATION and subsequent phases: allow authorized CAQA staff / reviewers
    if user.is_council or user.is_board or user.is_staff or user.is_superuser:
        return True
    if user.role == User.Roles.EXTERNAL_REVIEWER:
        if hasattr(application, 'review_team'):
            return (
                application.review_team.chairperson_id == user.id or
                application.review_team.members.filter(user=user).exists()
            )
    return False


# ==============================================================================
# 2. TARGETED RECIPIENT RESOLVERS (تحديد مستلمي الإشعارات بدقة حصرية)
# ==============================================================================

def _dedupe_users(users_iterable):
    seen = set()
    result = []
    for u in users_iterable:
        if u and u.is_active and u.pk not in seen:
            seen.add(u.pk)
            result.append(u)
    return result


def get_college_deans_for_app(application):
    eff_college = application.effective_college
    if not eff_college:
        return []
    qs = User.objects.filter(
        role=User.Roles.COLLEGE_DEAN,
        institution=application.institution,
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    ).filter(
        Q(college=eff_college) | Q(pk=eff_college.dean_user_id)
    )
    users = list(qs)
    if eff_college.dean_user and eff_college.dean_user.role == User.Roles.COLLEGE_DEAN:
        users.append(eff_college.dean_user)
    return _dedupe_users(users)


def get_university_presidents_for_app(application):
    qs = User.objects.filter(
        role=User.Roles.UNIVERSITY_PRESIDENT,
        institution=application.institution,
        is_active=True,
        approval_status=User.ApprovalStatus.APPROVED,
    )
    return _dedupe_users(qs)


def get_quality_officers_for_app(application):
    users = []
    if application.applicant_user and application.applicant_user.role in [
        User.Roles.COLLEGE_QUALITY_OFFICER,
        User.Roles.INSTITUTION_OFFICER,
    ]:
        users.append(application.applicant_user)

    eff_college = application.effective_college
    if eff_college:
        college_qos = User.objects.filter(
            role=User.Roles.COLLEGE_QUALITY_OFFICER,
            institution=application.institution,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        ).filter(
            Q(college=eff_college) | Q(pk=eff_college.quality_officer_user_id)
        )
        users.extend(list(college_qos))
        if eff_college.quality_officer_user and eff_college.quality_officer_user.role == User.Roles.COLLEGE_QUALITY_OFFICER:
            users.append(eff_college.quality_officer_user)

    # If institutional track or no college quality officer found, include university quality center officer
    if not eff_college or not users:
        inst_qos = User.objects.filter(
            role=User.Roles.INSTITUTION_OFFICER,
            institution=application.institution,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        users.extend(list(inst_qos))

    return _dedupe_users(users)


def get_university_decision_trio(application):
    """
    Returns the exact university recipients for the DG Accreditation decision:
    1. University President (رئيس الجامعة)
    2. College Dean (عميد الكلية - if multi-college & college is linked)
    3. Quality Officer (مسؤول الجودة)
    """
    recipients = []
    recipients.extend(get_university_presidents_for_app(application))
    if application.requires_dean_approval:
        recipients.extend(get_college_deans_for_app(application))
    recipients.extend(get_quality_officers_for_app(application))
    return _dedupe_users(recipients)


def get_dg_accreditation_users():
    """EXCLUSIVELY DG_ACCREDITATION."""
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.DG_ACCREDITATION,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def get_dg_finance_users():
    """EXCLUSIVELY DG_FINANCE_ADMIN."""
    return _dedupe_users(
        User.objects.filter(
            role=User.Roles.DG_FINANCE_ADMIN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


# ==============================================================================
# 3. PHASE 1 WORKFLOW EXECUTION & STRICT VIEWS
# ==============================================================================

def dispatch_quality_officer_submission(application, user, request=None):
    """
    Routes a Quality Officer's application report to the right first approver:
    - Multi-college university with a college -> College Dean (PENDING_DEAN_APPROVAL)
    - Single-college private university (or university-wide) -> University President directly (PENDING_PRESIDENT_APPROVAL)
    Returns (target_status, success_message).
    """
    creator_name = user.get_full_name() or user.username
    eff_college = application.effective_college

    if application.requires_dean_approval:
        target_status = ApplicationStatus.PENDING_DEAN_APPROVAL
        reason = f"إرسال تقرير طلب الاعتماد من مسؤول جودة كلية ({eff_college.name}) إلى عميد الكلية للتوقيع"
        WorkflowEngine.execute_transition(
            application=application,
            target_status=target_status,
            user=user,
            reason=reason,
            request=request,
        )

        # Notify ONLY the College Dean
        deans = get_college_deans_for_app(application)
        for dean in deans:
            send_notification(
                user=dean,
                title=f"تم إنشاء طلب تقييم جديد من مسؤول جودة كلية {eff_college.name}",
                message=(
                    f"تم إنشاء طلب التقييم والاعتماد رقم ({application.application_number}) "
                    f"من قِبل مسؤول جودة كليتكم ({creator_name}) في مسار ({application.get_track_display()})"
                    f"{f' لبرنامج ({application.program.name})' if application.program else ''}. "
                    f"يرجى فتح تقرير الطلب ومراجعته والتوقيع عليه وإرساله إلى رئيس الجامعة."
                ),
                url=f"/accreditation/{application.pk}/report/",
            )

        msg = (
            f"تم إرسال تقرير طلب الاعتماد رقم ({application.application_number}) بنجاح "
            f"إلى عميد كلية ({eff_college.name}) للمراجعة والتوقيع وإحالته لرئيس الجامعة."
        )
        return target_status, msg

    else:
        target_status = ApplicationStatus.PENDING_PRESIDENT_APPROVAL
        reason = (
            f"إرسال تقرير طلب الاعتماد مباشرة إلى رئيس الجامعة ({application.institution.name}) للتوقيع"
            + (" (جامعة ذات كلية واحدة)" if getattr(application.institution, 'is_single_college', False) else "")
        )
        WorkflowEngine.execute_transition(
            application=application,
            target_status=target_status,
            user=user,
            reason=reason,
            request=request,
        )

        # Notify ONLY the University President
        presidents = get_university_presidents_for_app(application)
        for pres in presidents:
            send_notification(
                user=pres,
                title=f"تم إنشاء طلب تقييم جديد لـ ({application.institution.name}) بانتظار توقيعكم",
                message=(
                    f"تم إنشاء طلب التقييم والاعتماد رقم ({application.application_number}) "
                    f"من قِبل مسؤول الجودة ({creator_name}) لمؤسستكم ({application.institution.name}) "
                    f"في مسار ({application.get_track_display()})"
                    f"{f' لبرنامج ({application.program.name})' if application.program else ''}. "
                    f"يرجى فتح تقرير الطلب والتوقيع عليه وإرساله رسمياً إلى مدير عام الاعتماد والتراخيص."
                ),
                url=f"/accreditation/{application.pk}/report/",
            )

        msg = (
            f"تم إرسال تقرير طلب الاعتماد رقم ({application.application_number}) مباشرة "
            f"إلى رئيس الجامعة ({application.institution.name}) للتوقيع والإرسال الرسمي إلى مدير عام الاعتماد والتراخيص."
        )
        return target_status, msg


@login_required
def college_dean_endorse(request, pk):
    """
    Step 2 (Multi-College Universities):
    ONLY the College Dean of the linked college can sign the application report
    and forward it to the University President.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_college_dean(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك: هذه العملية مخصصة حصراً لعميد الكلية المعنية بهذا الطلب."
        )

    if application.status != ApplicationStatus.PENDING_DEAN_APPROVAL:
        messages.warning(request, "هذا الطلب ليس في مرحلة انتظار توقيع عميد الكلية حالياً.")
        return redirect('accreditation:application_report', pk=pk)

    if request.method == 'POST':
        decree_ref = request.POST.get('dean_decree_ref', '').strip()
        dean_notes = request.POST.get('dean_notes', '').strip()
        confirm_sign = request.POST.get('confirm_dean_signature')

        if not confirm_sign:
            messages.error(request, "يرجى تأكيد إقرار التوقيع الإلكتروني لعميد الكلية قبل الإرسال.")
            return redirect('accreditation:application_report', pk=pk)

        eff_college = application.effective_college
        dean_name = request.user.get_full_name() or request.user.username

        try:
            with transaction.atomic():
                application.dean_endorsed = True
                application.dean_endorsed_by = request.user
                application.dean_endorsed_at = timezone.now()
                application.dean_decree_ref = decree_ref or f"اعتماد عميد كلية {eff_college.name}"
                application.dean_notes = dean_notes
                application.save(update_fields=[
                    'dean_endorsed', 'dean_endorsed_by', 'dean_endorsed_at',
                    'dean_decree_ref', 'dean_notes', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
                    user=request.user,
                    reason=f"توقيع عميد كلية ({eff_college.name}) وإرسال تقرير الطلب إلى رئيس الجامعة",
                    request=request,
                )

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_DEAN_ENDORSEMENT',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"توقيع عميد كلية ({eff_college.name}) ({dean_name}) على تقرير طلب الاعتماد "
                        f"({application.application_number}) وإرساله إلى رئيس الجامعة."
                    ),
                    request=request,
                )

                # Notify ONLY the University President
                presidents = get_university_presidents_for_app(application)
                for pres in presidents:
                    send_notification(
                        user=pres,
                        title=f"تم إنشاء وتوقيع طلب تقييم من كلية {eff_college.name}",
                        message=(
                            f"تم إنشاء طلب التقييم والاعتماد رقم ({application.application_number}) "
                            f"من كلية ({eff_college.name}) بجامعتكم ({application.institution.name}) "
                            f"في مسار ({application.get_track_display()})"
                            f"{f' لبرنامج ({application.program.name})' if application.program else ''}، "
                            f"وقد قام عميد الكلية ({dean_name}) بمراجعته والتوقيع عليه وإرساله إليكم. "
                            f"يرجى فتح تقرير الطلب والتوقيع عليه وإرساله رسمياً إلى مدير عام الاعتماد والتراخيص."
                        ),
                        url=f"/accreditation/{application.pk}/report/",
                    )

            messages.success(
                request,
                f"تم توقيع تقرير الطلب ({application.application_number}) بنجاح وإرساله مع إشعار إلى رئيس الجامعة."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر إتمام التوقيع: {e.message}")

    return redirect('accreditation:application_report', pk=pk)


@login_required
def university_president_endorse_phase1(request, pk):
    """
    Step 3:
    ONLY the University President of that specific institution can sign the application report
    and officially submit it to DG Accreditation & Licensing (EXCLUSIVELY).
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_university_president(request.user, application):
        return HttpResponseForbidden(
            "غير مصرح لك: توقيع وإرسال طلب الاعتماد رسمياً مخصص حصراً لرئيس الجامعة المعنية."
        )

    if application.status != ApplicationStatus.PENDING_PRESIDENT_APPROVAL:
        messages.warning(request, "هذا الطلب ليس في مرحلة انتظار توقيع رئيس الجامعة حالياً.")
        return redirect('accreditation:application_report', pk=pk)

    if application.requires_dean_approval and not application.dean_endorsed:
        messages.error(request, "لا يمكن توقيع رئيس الجامعة قبل توقيع عميد الكلية المعنية.")
        return redirect('accreditation:application_report', pk=pk)

    if request.method == 'POST':
        decree_ref = request.POST.get('president_decree_ref', '').strip()
        notes = request.POST.get('president_notes', '').strip()
        confirm_sign = request.POST.get('confirm_president_signature')

        if not confirm_sign:
            messages.error(request, "يرجى تأكيد إقرار التوقيع الإلكتروني لرئيس الجامعة قبل الإرسال الرسمي.")
            return redirect('accreditation:application_report', pk=pk)

        pres_name = request.user.get_full_name() or request.user.username
        eff_college = application.effective_college

        try:
            with transaction.atomic():
                application.president_endorsed = True
                application.president_endorsed_by = request.user
                application.president_endorsed_at = timezone.now()
                application.president_decree_ref = decree_ref or f"تفويض وتوقيع رئيس {application.institution.name}"
                application.submission_date = timezone.now()
                if notes:
                    application.notes = (application.notes or '') + f"\n[توقيع رئيس الجامعة {timezone.now().strftime('%Y-%m-%d')}]: {notes}"
                application.save()

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.PENDING_REVIEW,
                    user=request.user,
                    reason=f"توقيع رئيس الجامعة ({pres_name}) والإرسال الرسمي إلى مدير عام الاعتماد والتراخيص",
                    request=request,
                )

                try:
                    from apps.decisions.models import SovereignTransaction
                    SovereignTransaction.record_lifecycle_movement(
                        transaction_type=SovereignTransaction.TransactionType.PRESIDENT_ENDORSEMENT,
                        subject=f"توقيع وإرسال رئيس الجامعة لطلب الاعتماد ({application.application_number})",
                        description=(
                            f"توقيع رئيس ({application.institution.name}) على تقرير طلب الاعتماد رقم "
                            f"({application.application_number}) وإرساله رسمياً إلى مدير عام الاعتماد والتراخيص."
                        ),
                        sender=request.user,
                        sending_authority=f"رئاسة {application.institution.name}",
                        receiving_authority="الإدارة العامة للاعتماد والتراخيص - الأمانة العامة",
                        status=SovereignTransaction.TransactionStatus.APPROVED,
                        action_reason=notes or "توقيع ومصادقة رئيس الجامعة الرسمية",
                        from_status=ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
                        application=application,
                        prefix='END',
                    )
                except Exception:
                    pass

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_PRESIDENTIAL_ENDORSEMENT',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"توقيع رئيس الجامعة ({pres_name}) على تقرير طلب الاعتماد ({application.application_number}) "
                        f"وإرساله رسمياً إلى مدير عام الاعتماد والتراخيص بالأمانة العامة."
                    ),
                    request=request,
                )

                # Secretariat Central Hub (القسم 1: إدارة طلبات الاعتماد من الجامعات)
                from .models import SecretariatHubState
                hub = SecretariatHubState.for_app(application)
                hub.app_intake_status = SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI
                hub.app_received_at = timezone.now()
                hub.save(update_fields=['app_intake_status', 'app_received_at', 'updated_at'])

                # STRICT NOTIFICATION: EXCLUSIVELY to Council Secretariat (سكرتارية الأمانة العامة) ONLY!
                # No direct notification from University to any other CAQA stakeholder.
                college_part = f" - كلية ({eff_college.name})" if eff_college else ""
                dean_part = " وعميد الكلية" if application.dean_endorsed else ""
                sec_users = _dedupe_users(
                    User.objects.filter(
                        role=User.Roles.COUNCIL_SECRETARY,
                        is_active=True,
                        approval_status=User.ApprovalStatus.APPROVED,
                    )
                )
                for sec_user in sec_users:
                    send_notification(
                        user=sec_user,
                        title=f"وصول تقرير طلب اعتماد رسمي جديد من {application.institution.name}",
                        message=(
                            f"وصل تقرير طلب اعتماد رسمي جديد رقم ({application.application_number}) "
                            f"من ({application.institution.name}){college_part} في مسار ({application.get_track_display()})"
                            f"{f' لبرنامج ({application.program.name})' if application.program else ''}، "
                            f"موقّع رسمياً من رئيس الجامعة ({pres_name}){dean_part}. "
                            f"يُعرض الطلب في القسم الأول (إدارة طلبات الاعتماد من الجامعات) لاتخاذ إجراء الرفض أو الإرسال لمدير عام الاعتماد والتراخيص."
                        ),
                        url="/accreditation/secretariat-hub/?section=1",
                    )

            messages.success(
                request,
                f"تم توقيع تقرير الطلب ({application.application_number}) وإرساله رسمياً إلى سكرتارية الأمانة العامة للمجلس بنجاح."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر إتمام التوقيع والإرسال: {e.message}")

    return redirect('accreditation:application_report', pk=pk)


@login_required
def dg_accreditation_refer_to_finance(request, pk):
    """
    Step 4:
    ONLY DG_ACCREDITATION verifies signatures (Dean if multi-college + President) and report completeness,
    then forwards the application report to DG_FINANCE_ADMIN (EXCLUSIVELY) to determine cost.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: التحقق من التوقيعات وإحالة تقرير الطلب للشؤون المالية مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    if application.status != ApplicationStatus.PENDING_REVIEW:
        messages.warning(request, "هذا الطلب ليس في مرحلة انتظار التحقق والإحالة للشؤون المالية.")
        return redirect('accreditation:application_report', pk=pk)

    if request.method == 'POST':
        verified_signatures = request.POST.get('verified_signatures')
        verified_completeness = request.POST.get('verified_completeness')
        referral_notes = request.POST.get('dg_finance_referral_notes', '').strip()

        if not verified_signatures or not verified_completeness:
            messages.error(request, "يجب تأكيد التحقق من اكتمال التوقيعات الرسمية واستيفاء بيانات التقرير قبل إحالته للشؤون المالية.")
            return redirect('accreditation:application_report', pk=pk)

        if not application.president_endorsed or (application.requires_dean_approval and not application.dean_endorsed):
            messages.error(request, "لا يمكن إحالة الطلب للشؤون المالية قبل اكتمال التوقيعات المطلوبة (عميد الكلية ورئيس الجامعة).")
            return redirect('accreditation:application_report', pk=pk)

        try:
            with transaction.atomic():
                application.dg_verified_signatures = True
                application.referred_to_finance_by = request.user
                application.referred_to_finance_at = timezone.now()
                application.dg_finance_referral_notes = referral_notes
                application.save(update_fields=[
                    'dg_verified_signatures', 'referred_to_finance_by',
                    'referred_to_finance_at', 'dg_finance_referral_notes', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.PENDING_FINANCE_ESTIMATION,
                    user=request.user,
                    reason="تحقق مدير عام الاعتماد والتراخيص من التوقيعات واستيفاء التقرير وإحالته للشؤون المالية لتحديد التكلفة",
                    request=request,
                )

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_REFERRED_TO_FINANCE',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"تحقق مدير عام الاعتماد والتراخيص من توقيعات واستيفاء طلب ({application.application_number}) "
                        f"وإحالته إلى مدير عام الشؤون المالية والإدارية لتحديد التكلفة."
                    ),
                    request=request,
                )

                # STRICT NOTIFICATION: EXCLUSIVELY to DG Finance & Admin ONLY
                for fin_user in get_dg_finance_users():
                    send_notification(
                        user=fin_user,
                        title=f"تقرير طلب اعتماد محال لتحديد التكلفة ({application.application_number})",
                        message=(
                            f"أحال إليكم مدير عام الاعتماد والتراخيص تقرير طلب الاعتماد رقم ({application.application_number}) "
                            f"المقدم من ({application.institution.name}) في مسار ({application.get_track_display()})"
                            f"{f' لبرنامج ({application.program.name})' if application.program else ''} "
                            f"بعد التحقق من التوقيعات واستيفاء التقرير. "
                            f"يرجى فتح تقرير الطلب وتحديد التكلفة المالية وإعادته إلى مدير عام الاعتماد والتراخيص."
                        ),
                        url=f"/accreditation/{application.pk}/report/",
                    )

            messages.success(
                request,
                f"تم التحقق من التوقيعات وإحالة تقرير الطلب ({application.application_number}) إلى مدير عام الشؤون المالية والإدارية لتحديد التكلفة."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر الإحالة للشؤون المالية: {e.message}")

    return redirect('accreditation:application_report', pk=pk)


@login_required
def dg_finance_determine_cost(request, pk):
    """
    Step 5:
    ONLY DG_FINANCE_ADMIN determines the financial cost for the application
    and returns the application report back to DG_ACCREDITATION (EXCLUSIVELY).
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_dg_finance(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تحديد التكلفة المالية لطلبات الاعتماد مخصص حصراً لمدير عام الشؤون المالية والإدارية."
        )

    if application.status != ApplicationStatus.PENDING_FINANCE_ESTIMATION:
        messages.warning(request, "هذا الطلب ليس في مرحلة تحديد التكلفة المالية حالياً.")
        return redirect('accreditation:application_report', pk=pk)

    if request.method == 'POST':
        cost_str = request.POST.get('cost_amount', '').strip()
        currency = request.POST.get('cost_currency', 'YER').strip() or 'YER'
        cost_notes = request.POST.get('cost_breakdown_notes', '').strip()

        if not cost_str:
            messages.error(request, "يرجى إدخال قيمة التكلفة المالية المحددة للطلب.")
            return redirect('accreditation:application_report', pk=pk)

        try:
            cost_val = Decimal(cost_str)
            if cost_val <= 0:
                messages.error(request, "يجب أن تكون التكلفة المالية قيمة موجبة أكبر من صفر.")
                return redirect('accreditation:application_report', pk=pk)
        except (InvalidOperation, ValueError):
            messages.error(request, "يرجى إدخال مبلغ رقمي صحيح للتكلفة المالية.")
            return redirect('accreditation:application_report', pk=pk)

        fin_name = request.user.get_full_name() or request.user.username

        try:
            with transaction.atomic():
                application.cost_amount = cost_val
                application.cost_currency = currency
                application.cost_breakdown_notes = cost_notes
                application.finance_cost_determined = True
                application.finance_estimated_by = request.user
                application.finance_estimated_at = timezone.now()
                application.save(update_fields=[
                    'cost_amount', 'cost_currency', 'cost_breakdown_notes',
                    'finance_cost_determined', 'finance_estimated_by', 'finance_estimated_at', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.PENDING_DG_FINAL_DECISION,
                    user=request.user,
                    reason=f"تحديد التكلفة المالية بمبلغ ({cost_val:,.2f} {currency}) من مدير عام الشؤون المالية وإعادته لمدير عام الاعتماد",
                    request=request,
                )

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_FINANCE_COST_DETERMINED',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"تحديد التكلفة المالية لطلب الاعتماد ({application.application_number}) بمبلغ "
                        f"({cost_val:,.2f} {currency}) من قِبل مدير عام الشؤون المالية والإدارية ({fin_name}) وإعادته لمدير عام الاعتماد."
                    ),
                    request=request,
                )

                # Create/update official Invoice for the institution
                fee_schedule = FeeSchedule.objects.filter(track=application.track).first() or FeeSchedule.objects.first()
                if not fee_schedule:
                    fee_schedule = FeeSchedule.objects.create(
                        service_name=f"رسوم اعتماد {application.get_track_display()}",
                        track=application.track,
                        regulatory_reference="لائحة رسوم الاعتماد المعتمدة",
                        amount_yer=cost_val,
                    )
                inv = application.invoices.order_by('-issued_at').first()
                if inv:
                    inv.total_amount = cost_val
                    inv.save(update_fields=['total_amount'])
                else:
                    Invoice.objects.create(
                        application=application,
                        fee_schedule=fee_schedule,
                        invoice_number=f"INV-{timezone.now().year}-{application.pk:04d}",
                        total_amount=cost_val,
                        status=Invoice.PaymentStatus.UNPAID,
                    )

                # Update Secretariat Central Hub Section 8 (إدارة التكليفات المالية والإخلاءات)
                from .models import SecretariatHubState
                hub = SecretariatHubState.for_app(application)
                hub.finance_status = SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE
                hub.cost_received_at = timezone.now()
                hub.save(update_fields=['finance_status', 'cost_received_at', 'updated_at'])

                # STRICT NOTIFICATION: Return costed file to Council Secretariat (Section 8) to send to Institution
                sec_users = _dedupe_users(
                    User.objects.filter(
                        role=User.Roles.COUNCIL_SECRETARY,
                        is_active=True,
                        approval_status=User.ApprovalStatus.APPROVED,
                    )
                )
                for sec_user in sec_users:
                    send_notification(
                        user=sec_user,
                        title=f"تم تحديد التكلفة من الشؤون المالية ({application.application_number}) — جاهز للإرسال للمؤسسة",
                        message=(
                            f"قام مدير عام الشؤون المالية والإدارية ({fin_name}) بتحديد التكلفة المالية "
                            f"لتقرير طلب الاعتماد رقم ({application.application_number}) لـ ({application.institution.name}) "
                            f"بمبلغ ({cost_val:,.2f} {currency}) وإعادته للقسم الثامن بالسكرتارية لإرساله إلى المؤسسة."
                        ),
                        url="/accreditation/secretariat-hub/?section=8",
                    )

            messages.success(
                request,
                f"تم تحديد التكلفة المالية بمبلغ ({cost_val:,.2f} {currency}) وإعادة الملف إلى سكرتارية الأمانة العامة (القسم الثامن) لإرساله للمؤسسة بنجاح."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر حفظ التكلفة وإرسال الطلب: {e.message}")

    if request.POST.get('from_hub'):
        return redirect('/accreditation/dg-finance-hub/?section=1')
    return redirect('accreditation:application_report', pk=pk)


@login_required
def dg_accreditation_initial_decision(request, pk):
    """
    Step 6:
    ONLY DG_ACCREDITATION makes the final Phase 1 decision (Approve or Reject):
    - Approve (requires Finance cost determined): transitions to ACCEPTED_PENDING_SELF_EVALUATION,
      creates official Invoice, and sends report + cost + approval notification EXCLUSIVELY to:
      University President + College Dean (if multi-college) + Quality Officer.
    - Reject (requires rejection reason report): transitions to REJECTED and sends rejection reason report
      EXCLUSIVELY to: University President + College Dean (if multi-college) + Quality Officer.
    """
    application = get_object_or_404(
        AccreditationApplication.objects.select_related('institution', 'college', 'program__college'),
        pk=pk,
    )

    if not is_authorized_dg_accreditation(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: اتخاذ قرار الموافقة أو الرفض في المرحلة الأولى مخصص حصراً لمدير عام الاعتماد والتراخيص."
        )

    if request.method != 'POST':
        return redirect('accreditation:application_report', pk=pk)

    decision = request.POST.get('decision', '').strip()
    eff_college = application.effective_college
    college_text = f" - كلية ({eff_college.name})" if eff_college else ""

    if decision == 'approve':
        if application.status != ApplicationStatus.PENDING_DG_FINAL_DECISION:
            messages.error(request, "لا يمكن الموافقة على الطلب قبل إحالته للشؤون المالية وتحديد التكلفة المالية منه.")
            return redirect('accreditation:application_report', pk=pk)

        if not application.finance_cost_determined or not application.cost_amount or application.cost_amount <= 0:
            messages.error(request, "التكلفة المالية لم تُحدد بعد من قِبل مدير عام الشؤون المالية والإدارية.")
            return redirect('accreditation:application_report', pk=pk)

        approval_notes = request.POST.get('council_approval_notes', '').strip()

        try:
            with transaction.atomic():
                application.council_approval_notes = approval_notes
                application.reviewed_by = request.user
                application.reviewed_at = timezone.now()
                application.save(update_fields=[
                    'council_approval_notes', 'reviewed_by', 'reviewed_at', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
                    user=request.user,
                    reason=(
                        f"موافقة مدير عام الاعتماد والتراخيص على الطلب مع التكلفة المالية المحددة "
                        f"({application.cost_amount:,.2f} {application.cost_currency})"
                    ),
                    request=request,
                )

                # Create or update official Invoice linked to the Finance-determined cost
                fee_schedule = FeeSchedule.objects.filter(track=application.track).first() or FeeSchedule.objects.first()
                if not fee_schedule:
                    fee_schedule = FeeSchedule.objects.create(
                        service_name=f"رسوم اعتماد {application.get_track_display()}",
                        track=application.track,
                        regulatory_reference="قرار مجلس الإدارة واللائحة المالية",
                        amount_yer=application.cost_amount,
                        notes="لائحة رسوم الاعتماد المعتمدة",
                    )
                inv, _ = Invoice.objects.get_or_create(
                    application=application,
                    defaults={
                        'invoice_number': f"INV-2026-{application.pk:04d}",
                        'fee_schedule': fee_schedule,
                        'total_amount': application.cost_amount,
                        'status': Invoice.PaymentStatus.UNPAID,
                    },
                )
                inv.total_amount = application.cost_amount
                inv.save(update_fields=['total_amount'])

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_ACCEPTED_WITH_COST',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"موافقة مدير عام الاعتماد والتراخيص على طلب الاعتماد ({application.application_number}) "
                        f"بالتكلفة المحددة ({application.cost_amount:,.2f} {application.cost_currency}) وإرساله للجامعة."
                    ),
                    request=request,
                )

                # STRICT NOTIFICATION: EXCLUSIVELY to University President + College Dean (if multi-college) + Quality Officer
                recipients = get_university_decision_trio(application)
                for recipient in recipients:
                    send_notification(
                        user=recipient,
                        title=f"الموافقة على طلب الاعتماد وتحديد التكلفة ({application.application_number})",
                        message=(
                            f"وافق مدير عام الاعتماد والتراخيص رسمياً على تقرير طلب الاعتماد رقم ({application.application_number}) "
                            f"لـ ({application.institution.name}){college_text} في مسار ({application.get_track_display()})، "
                            f"مع اعتماد التكلفة المالية المحددة من الشؤون المالية بمبلغ ({application.cost_amount:,.2f} {application.cost_currency})."
                            f"{f' ملاحظات الاعتماد: {approval_notes}' if approval_notes else ''} "
                            f"اضغط للاطلاع على تقرير الطلب وتفاصيل التكلفة والموافقة الرسمية."
                        ),
                        url=f"/accreditation/{application.pk}/report/",
                    )

            messages.success(
                request,
                f"تمت الموافقة على الطلب ({application.application_number}) مع التكلفة المالية ({application.cost_amount:,.2f} {application.cost_currency}) وإرسال إشعار الموافقة وتقرير الطلب إلى رئيس الجامعة وعميد الكلية ومسؤول الجودة."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر اعتماد الموافقة: {e.message}")

    elif decision == 'reject':
        if application.status not in [ApplicationStatus.PENDING_DG_FINAL_DECISION, ApplicationStatus.PENDING_REVIEW]:
            messages.error(request, "الطلب ليس في مرحلة تقبل اتخاذ قرار الرفض حالياً.")
            return redirect('accreditation:application_report', pk=pk)

        rejection_reason = request.POST.get('rejection_reason', '').strip()
        if not rejection_reason:
            messages.error(request, "يجب كتابة تقرير سبب الرفض التفصيلي؛ لا يمكن رفض الطلب دون توضيح الأسباب الرسمية.")
            return redirect('accreditation:application_report', pk=pk)

        try:
            with transaction.atomic():
                application.rejection_reason = rejection_reason
                application.reviewed_by = request.user
                application.reviewed_at = timezone.now()
                application.save(update_fields=[
                    'rejection_reason', 'reviewed_by', 'reviewed_at', 'updated_at',
                ])

                WorkflowEngine.execute_transition(
                    application=application,
                    target_status=ApplicationStatus.REJECTED,
                    user=request.user,
                    reason=f"رفض طلب الاعتماد من مدير عام الاعتماد والتراخيص. سبب الرفض: {rejection_reason}",
                    request=request,
                )

                record_audit_log(
                    user=request.user,
                    action='APPLICATION_REJECTED',
                    target_model='AccreditationApplication',
                    target_id=application.pk,
                    details=(
                        f"رفض طلب الاعتماد ({application.application_number}) من مدير عام الاعتماد والتراخيص "
                        f"مع إصدار تقرير سبب الرفض: {rejection_reason}"
                    ),
                    request=request,
                )

                # STRICT NOTIFICATION: EXCLUSIVELY to University President + College Dean (if multi-college) + Quality Officer
                recipients = get_university_decision_trio(application)
                for recipient in recipients:
                    send_notification(
                        user=recipient,
                        title=f"تقرير رفض طلب الاعتماد ({application.application_number})",
                        message=(
                            f"أصدر مدير عام الاعتماد والتراخيص قراراً برفض طلب الاعتماد رقم ({application.application_number}) "
                            f"لـ ({application.institution.name}){college_text}. "
                            f"ملخص تقرير سبب الرفض: ({rejection_reason}). "
                            f"اضغط للاطلاع على تقرير سبب الرفض الرسمي كاملاً."
                        ),
                        url=f"/accreditation/{application.pk}/report/#rejection-report",
                    )

            messages.warning(
                request,
                f"تم رفض طلب الاعتماد ({application.application_number}) وإرسال تقرير سبب الرفض إلى رئيس الجامعة وعميد الكلية ومسؤول الجودة."
            )
        except ValidationError as e:
            messages.error(request, f"تعذر تنفيذ قرار الرفض: {e.message}")

    else:
        messages.error(request, "إجراء قرار غير معروف.")

    return redirect('accreditation:application_report', pk=pk)
