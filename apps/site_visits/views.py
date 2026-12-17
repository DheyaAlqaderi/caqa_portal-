from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.utils import timezone
from .models import SiteVisitSchedule, FacilityInspection, StakeholderInterview, AcademicAuditRecord
from apps.accreditation.models import AccreditationApplication, StageChoices, ApplicationStatus

from apps.accounts.models import User, record_audit_log
from apps.accreditation.workflow import WorkflowEngine

@login_required
def site_visit_console(request, app_pk):
    from apps.accreditation.views import _verify_tenant_access, _verify_reviewer_access
    from apps.accreditation.phase2_views import (
        is_assigned_chairperson,
        is_assigned_team_member,
        has_clean_coi,
        is_dossier_dispatched,
    )

    application = get_object_or_404(AccreditationApplication, pk=app_pk)

    # Strict Tenant Isolation Guard (Covers INSTITUTION_OFFICER, COLLEGE_QUALITY_OFFICER, COLLEGE_DEAN, UNIVERSITY_PRESIDENT)
    if not _verify_tenant_access(request, application):
        return HttpResponseForbidden("غير مصرح لك: ملف الزيارة الميدانية يتبع مؤسسة تعليمية أو كلية أخرى.")

    # Strict Reviewer Assignment + COI + Dossier Dispatch Guard (no is_staff bypass)
    if request.user.role == User.Roles.EXTERNAL_REVIEWER and not request.user.is_superuser:
        if not _verify_reviewer_access(request, application):
            return HttpResponseForbidden("غير مصرح لك: لست عضواً مكلفاً بتحكيم هذا الطلب أو لم يتم توجيه التكليف من السكرتارية بعد.")
        if not has_clean_coi(request.user, application):
            return HttpResponseForbidden("يجب توقيع إقرار النزاهة وخلو المصلحة أولاً قبل الوصول لمنصة الزيارة الميدانية.")
        if not is_dossier_dispatched(application):
            return HttpResponseForbidden("بانتظار إرسال ملف التقييم الذاتي والشواهد وخطة الزيارة من سكرتارية الأمانة العامة أولاً.")

    is_panel_chair = is_assigned_chairperson(request.user, application)
    is_panel_member = is_assigned_team_member(request.user, application) and not is_panel_chair
    can_manage_visit_schedule = bool(
        request.user.is_superuser
        or request.user.role in [
            User.Roles.DG_EVALUATION,
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.ADMIN,
        ]
        or is_panel_chair
    )
    can_log_visit_activities = bool(is_panel_chair or is_panel_member or request.user.is_superuser)

    # Do NOT auto-create a SiteVisitSchedule on GET (prevents premature fake schedules in Stages 1-3!)
    visit = SiteVisitSchedule.objects.filter(application=application).first()

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'update_schedule':
            if not can_manage_visit_schedule:
                return HttpResponseForbidden("غير مصرح لك: تعديل واعتماد جدول الزيارة الميدانية وإتمامها محصور بأمانة المجلس ورئيس فريق التقييم الخارجي فقط.")

            if not visit:
                visit = SiteVisitSchedule.objects.create(
                    application=application,
                    start_date=request.POST.get('start_date') or timezone.now().date(),
                    end_date=request.POST.get('end_date') or (timezone.now().date() + timezone.timedelta(days=3)),
                    visit_location=request.POST.get('visit_location', '') or f"المقر الرئيسي لـ {application.institution.name}",
                    agenda_details=request.POST.get('agenda_details', ''),
                )

            old_start = str(visit.start_date)
            old_end = str(visit.end_date)
            old_status = visit.status

            visit.start_date = request.POST.get('start_date') or visit.start_date
            visit.end_date = request.POST.get('end_date') or visit.end_date
            visit.visit_location = request.POST.get('visit_location', visit.visit_location)
            visit.agenda_details = request.POST.get('agenda_details', visit.agenda_details)
            visit.logistics_coordinator = request.POST.get('logistics_coordinator', '')
            new_status = request.POST.get('status', visit.status)
            visit.status = new_status
            visit.final_exit_meeting_notes = request.POST.get('final_exit_meeting_notes', '')
            visit.save()

            record_audit_log(
                user=request.user,
                action='SITE_VISIT_SCHEDULE_UPDATED',
                target_model='SiteVisitSchedule',
                target_id=visit.pk,
                details=f"تحديث جدول الزيارة الميدانية للطلب ({application.application_number}) بالحالة ({visit.get_status_display()})",
                request=request
            )

            from apps.site_visits.services import (
                notify_site_visit_plan_published,
                notify_site_visit_schedule_changed,
                notify_site_visit_cancelled,
                notify_site_visit_completed,
            )

            if visit.status == SiteVisitSchedule.VisitStatus.COMPLETED:
                try:
                    if application.status == ApplicationStatus.PANEL_ASSIGNED:
                        WorkflowEngine.execute_transition(
                            application=application,
                            target_status=ApplicationStatus.SITE_VISIT_SCHEDULED,
                            user=request.user,
                            reason="تأكيد وجدولة الزيارة الميدانية",
                            request=request
                        )
                    WorkflowEngine.execute_transition(
                        application=application,
                        target_status=ApplicationStatus.SITE_VISIT_COMPLETED,
                        user=request.user,
                        reason="اختتام الزيارة الميدانية وتوثيق محضر اللقاء الختامي",
                        request=request
                    )
                    messages.success(request, "تم تسجيل اكتمال الزيارة الميدانية بنجاح وانتقال الطلب للمرحلة 5.")
                except Exception as e:
                    messages.warning(request, f"تم حفظ الزيارة: {e}")

                # Scenario 31: Site visit completion notification
                notify_site_visit_completed(visit)

            elif visit.status == SiteVisitSchedule.VisitStatus.POSTPONED or 'cancel_visit' in request.POST:
                cancel_reason = request.POST.get('cancel_reason', request.POST.get('final_exit_meeting_notes', '')).strip()
                # Scenario 30: Site visit cancelled / postponed
                notify_site_visit_cancelled(visit, reason=cancel_reason)
                messages.warning(request, "تم تسجيل تأجيل الزيارة الميدانية وإشعار كافة المشاركين والمؤسسة.")

            elif old_start != str(visit.start_date) or old_end != str(visit.end_date):
                if application.status == ApplicationStatus.PANEL_ASSIGNED:
                    try:
                        WorkflowEngine.execute_transition(
                            application=application,
                            target_status=ApplicationStatus.SITE_VISIT_SCHEDULED,
                            user=request.user,
                            reason="تأكيد وجدولة الزيارة الميدانية",
                            request=request
                        )
                    except Exception:
                        pass
                # Scenario 28: Schedule changed
                notify_site_visit_schedule_changed(visit, old_dates=f"{old_start} إلى {old_end}")
                messages.success(request, "تم تحديث مواعيد الزيارة الميدانية وإشعار المؤسسة والمحكمين بالتعديل.")

            else:
                if application.status == ApplicationStatus.PANEL_ASSIGNED:
                    try:
                        WorkflowEngine.execute_transition(
                            application=application,
                            target_status=ApplicationStatus.SITE_VISIT_SCHEDULED,
                            user=request.user,
                            reason="تأكيد وجدولة الزيارة الميدانية",
                            request=request
                        )
                    except Exception:
                        pass
                # Scenario 27: Published / Confirmed site visit plan
                notify_site_visit_plan_published(visit)
                messages.success(request, "تم اعتماد وتثبيت خطة الزيارة الميدانية وإشعار المؤسسة وفريق التقييم.")

            try:
                from apps.accounts.library_service import sync_system_assets_to_library
                sync_system_assets_to_library()
            except Exception:
                pass

            return redirect('site_visits:console', app_pk=application.pk)

        elif action == 'request_correction':
            if not (request.user.is_council or request.user.is_staff):
                messages.error(request, "غير مصرح لك بطلب تصحيحات إدارية.")
                return redirect('site_visits:console', app_pk=application.pk)

            correction_reason = request.POST.get('correction_reason', '').strip()
            reviewer_id = request.POST.get('reviewer_id')
            target_reviewer = User.objects.filter(pk=reviewer_id).first() if reviewer_id else None

            from apps.site_visits.services import notify_assignment_or_visit_requires_correction
            notify_assignment_or_visit_requires_correction(application, target_reviewer=target_reviewer, reason=correction_reason)
            messages.warning(request, "تم تسجيل طلب الاستدراك والتصحيح وإشعار المعنيين.")
            return redirect('site_visits:console', app_pk=application.pk)

        elif action in ['add_facility', 'add_interview', 'add_academic_audit']:
            if not can_log_visit_activities:
                return HttpResponseForbidden("غير مصرح لك: توثيق معاينات المرافق والمعامل ومحاضر المقابلات والتدقيق الأكاديمي خاص بأعضاء فريق المحكمين المكلفين فقط.")
            if not visit:
                messages.error(request, "لا يمكن توثيق أنشطة الزيارة الميدانية قبل جدولة واعتماد خطة الزيارة أولاً.")
                return redirect('site_visits:console', app_pk=application.pk)
            if action == 'add_facility':
                FacilityInspection.objects.create(
                    visit=visit,
                    category=request.POST.get('category'),
                    facility_name=request.POST.get('facility_name'),
                    inspector=request.user,
                    capacity_students=int(request.POST.get('capacity_students', 30)),
                    adequacy_rating=request.POST.get('adequacy_rating'),
                    safety_compliance='safety_compliance' in request.POST,
                    detailed_observations=request.POST.get('detailed_observations', ''),
                )
                messages.success(request, "تمت إضافة سجل معاينة المرفق بنجاح.")
                return redirect('site_visits:console', app_pk=application.pk)

            elif action == 'add_interview':
                StakeholderInterview.objects.create(
                    visit=visit,
                    target_group=request.POST.get('target_group'),
                    conducted_by=request.user,
                    attendees_count=int(request.POST.get('attendees_count', 10)),
                    interview_date=timezone.now(),
                    key_themes_discussed=request.POST.get('key_themes_discussed', ''),
                    feedback_summary=request.POST.get('feedback_summary', ''),
                    satisfaction_level=request.POST.get('satisfaction_level', 'عالٍ'),
                )
                messages.success(request, "تم توثيق محضر مقابلة أصحاب المصلحة بنجاح.")
                return redirect('site_visits:console', app_pk=application.pk)

            elif action == 'add_academic_audit':
                AcademicAuditRecord.objects.create(
                    visit=visit,
                    audit_type=request.POST.get('audit_type'),
                    course_or_subject=request.POST.get('course_or_subject'),
                    sampling_details=request.POST.get('sampling_details', ''),
                    auditor=request.user,
                    compliance_rating=request.POST.get('compliance_rating'),
                    findings_and_evidence=request.POST.get('findings_and_evidence', ''),
                )
                messages.success(request, "تم توثيق سجل التدقيق والفحص الأكاديمي بنجاح.")
                return redirect('site_visits:console', app_pk=application.pk)

    inspections = visit.facility_inspections.all() if visit else FacilityInspection.objects.none()
    interviews = visit.interviews.all() if visit else StakeholderInterview.objects.none()
    audits = visit.academic_audits.all() if visit else AcademicAuditRecord.objects.none()

    context = {
        'app': application,
        'visit': visit,
        'inspections': inspections,
        'interviews': interviews,
        'audits': audits,
        'is_panel_chair': is_panel_chair,
        'is_panel_member': is_panel_member,
        'can_manage_visit_schedule': can_manage_visit_schedule,
        'can_log_visit_activities': can_log_visit_activities,
        'facility_categories': FacilityInspection.FacilityCategory.choices,
        'adequacy_levels': FacilityInspection.AdequacyLevel.choices,
        'stakeholder_groups': StakeholderInterview.StakeholderGroup.choices,
        'audit_types': AcademicAuditRecord.AuditType.choices,
        'compliance_levels': AcademicAuditRecord.ComplianceLevel.choices,
    }
    return render(request, 'site_visits/console.html', context)
