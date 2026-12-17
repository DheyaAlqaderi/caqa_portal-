"""
Legal Director & Appeals Hub Views (بوابة مدير الشؤون القانونية والطعون — 3 أقسام)
===================================================================================
متناسقة بالكامل مع القسمين (6) و(7) في بوابة سكرتارية الأمانة العامة الموحدة:
  1. القسم الأول: الفحص القانوني الشكلي لطلبات التظلم (واردة من القسم 6 بالسكرتارية -> فحص الميعاد 30 يوماً والصفة -> قبول أو رفض شكلي وعودة الإشعار للسكرتارية).
  2. القسم الثاني: المراجعة القانونية للوائح والسياسات والترشيحات (واردة من القسم 7 بالسكرتارية -> إبداء الرأي والمراجعة القانونية وإعادتها للقسم 7).
  3. القسم الثالث: أرشيف المذكرات والآراء والفحوصات القانونية.
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User, record_audit_log, send_notification
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal, GrievanceLegalReview
from apps.grievances.services import transition_grievance_status, conduct_legal_admissibility_review
from apps.decisions.models import CouncilPolicy, BoardNomination
from .models import SecretariatActionLog
from .phase2_views import get_council_secretary_users
from .secretariat_hub_views import _log_sec_action


def _is_legal_director_operator(user):
    """Strictly ONLY LEGAL_DIRECTOR (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.LEGAL_DIRECTOR or user.is_superuser
        )
    )


@login_required
def legal_director_hub_dashboard(request):
    """
    غرفة عمليات وبوابة مدير الشؤون القانونية والطعون (3 أقسام).
    محصورة حصراً بدور LEGAL_DIRECTOR (أو مدير النظام).
    """
    if not _is_legal_director_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير الشؤون القانونية والطعون (3 أقسام) مخصصة حصراً لمدير الشؤون القانونية والطعون."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # 1. القسم الأول: طلبات التظلم الواردة من سكرتارية الأمانة بانتظار الفحص القانوني الشكلي والتوقيع
    sec1_pending_grievances = RegistryGrievanceAppeal.objects.filter(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_LEGAL,
            RegistryGrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
            RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
        ]
    ).select_related('institution', 'decision__application', 'submitted_by').order_by('-submission_date')

    # 1ب. تقارير لجان التظلم بانتظار توقيع مدير عام الشؤون القانونية قبل الرفع لرئيس المجلس
    sec1_pending_committee_reports = RegistryGrievanceAppeal.objects.filter(
        status=RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL,
    ).select_related('institution', 'decision__application', 'committee__chairperson').order_by('-updated_at')

    # 1ج. قرارات المجلس النهائية في التظلمات بانتظار التوقيع القانوني والإرسال الرسمي للجامعة
    sec1_pending_final_rulings = RegistryGrievanceAppeal.objects.filter(
        status=RegistryGrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN,
    ).select_related('institution', 'decision__application', 'resolved_by', 'docketed_meeting').order_by('-updated_at')

    sec1_reviewed_grievances = RegistryGrievanceAppeal.objects.exclude(
        status__in=[
            RegistryGrievanceAppeal.AppealStatus.DRAFT,
            RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
            RegistryGrievanceAppeal.AppealStatus.SENT_TO_LEGAL,
            RegistryGrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
            RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL,
            RegistryGrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN,
        ]
    ).select_related('institution', 'decision', 'legal_review').order_by('-updated_at')[:25]

    # 2. القسم الثاني: اللوائح والسياسات والترشيحات وإصدارات المعايير قيد المراجعة القانونية
    from apps.standards.models import StandardVersion
    from apps.decisions.models import AccreditationCertificate
    from apps.institutions.models import HigherEducationLicense, OpeningRequest

    sec2_policies = CouncilPolicy.objects.prefetch_related('secretariat_dispatches').order_by('-updated_at')[:30]
    sec2_nominations = BoardNomination.objects.prefetch_related('secretariat_dispatches').order_by('-updated_at')[:30]
    sec2_standards_under_review = StandardVersion.objects.filter(
        status=StandardVersion.VersionStatus.UNDER_REVIEW
    ).order_by('-updated_at')

    # 3. القسم الثالث: أرشيف المذكرات والفحوصات والآراء القانونية
    legal_reviews_archive = GrievanceLegalReview.objects.select_related(
        'grievance__institution', 'reviewed_by'
    ).order_by('-reviewed_at')[:40]
    legal_action_logs = SecretariatActionLog.objects.filter(
        Q(action_code__startswith='LEGAL_') |
        Q(actor__role=User.Roles.LEGAL_DIRECTOR) |
        Q(target_role=User.Roles.LEGAL_DIRECTOR)
    ).select_related('actor', 'application__institution').order_by('-created_at')[:40]

    # 4. القسم الرابع: الرقابة القانونية على تعليق/سحب الشهادات والتراخيص والضمان البنكي (قانون 13/2005)
    sec4_sanctioned_certs = AccreditationCertificate.objects.filter(
        status__in=[
            AccreditationCertificate.CertificateStatus.SUSPENDED,
            AccreditationCertificate.CertificateStatus.REVOKED,
        ]
    ).select_related('decision__application__institution', 'decision__application__program').order_by('-revocation_date', '-issue_date', '-pk')[:25]

    sec4_sanctioned_licenses = HigherEducationLicense.objects.filter(
        status__in=[
            HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
            HigherEducationLicense.LicenseStatus.REVOKED,
        ]
    ).select_related('institution', 'college', 'program').order_by('-issue_date', '-pk')[:25]

    sec4_bank_guarantee_requests = OpeningRequest.objects.exclude(
        stage=OpeningRequest.Stage.STAGE_1_DRAFT
    ).filter(
        Q(bank_guarantee_amount__isnull=False) | Q(institution__institution_type='PRIVATE')
    ).select_related('institution', 'target_college').order_by('-updated_at')[:25]

    sec1_badge = (
        sec1_pending_grievances.count()
        + sec1_pending_committee_reports.count()
        + sec1_pending_final_rulings.count()
    )
    sec2_badge = sec2_standards_under_review.count()
    sec2_total = sec2_policies.count() + sec2_nominations.count() + sec2_badge
    sec4_badge = sec4_sanctioned_certs.count() + sec4_sanctioned_licenses.count()

    sections_meta = [
        {
            'num': 1,
            'title': '1. التظلمات (الفحص، تقارير اللجان، والقرارات النهائية)',
            'icon': 'fa-scale-balanced',
            'badge': sec1_badge,
            'total': sec1_badge + sec1_reviewed_grievances.count(),
        },
        {
            'num': 2,
            'title': '2. اللوائح والترشيحات وإصدارات المعايير',
            'icon': 'fa-book-atlas',
            'badge': sec2_badge,
            'total': sec2_total,
        },
        {
            'num': 3,
            'title': '3. أرشيف المذكرات والآراء القانونية',
            'icon': 'fa-folder-open',
            'badge': 0,
            'total': legal_reviews_archive.count() + legal_action_logs.count(),
        },
        {
            'num': 4,
            'title': '4. تعليق/سحب الشهادات والضمان البنكي',
            'icon': 'fa-gavel',
            'badge': sec4_badge,
            'total': sec4_badge + sec4_bank_guarantee_requests.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge + sec4_badge,
        'sec1_pending_grievances': sec1_pending_grievances,
        'sec1_pending_committee_reports': sec1_pending_committee_reports,
        'sec1_pending_final_rulings': sec1_pending_final_rulings,
        'sec1_reviewed_grievances': sec1_reviewed_grievances,
        'admissibility_choices': GrievanceLegalReview.Recommendation.choices,
        'sec2_policies': sec2_policies,
        'sec2_nominations': sec2_nominations,
        'sec2_standards_under_review': sec2_standards_under_review,
        'legal_reviews_archive': legal_reviews_archive,
        'legal_action_logs': legal_action_logs,
        'sec4_sanctioned_certs': sec4_sanctioned_certs,
        'sec4_sanctioned_licenses': sec4_sanctioned_licenses,
        'sec4_bank_guarantee_requests': sec4_bank_guarantee_requests,
    }
    return render(request, 'dashboard/roles/legal_director_hub.html', context)


@login_required
def legal_hub_review_grievance(request, grievance_pk):
    """
    القسم 1: إجراء الفحص القانوني الشكلي لعريضة التظلم مباشرة من بوابة مدير الشؤون القانونية
    وإشعار سكرتارية الأمانة العامة (القسم 6) بنتيجة القبول أو الرفض الشكلي.
    """
    if not _is_legal_director_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: الفحص القانوني الشكلي للتظلمات مخصص حصراً لمدير الشؤون القانونية والطعون.")

    grievance = get_object_or_404(
        RegistryGrievanceAppeal.objects.select_related('institution', 'decision__application'),
        pk=grievance_pk,
    )

    if request.method == 'POST':
        standing_verified = request.POST.get('standing_verified') == '1'
        deadline_verified = request.POST.get('deadline_verified') == '1'
        documents_complete = request.POST.get('documents_complete') == '1'
        recommendation = request.POST.get('admissibility_recommendation', '').strip()
        legal_notes = request.POST.get('legal_notes', '').strip()

        if recommendation not in dict(GrievanceLegalReview.Recommendation.choices):
            messages.error(request, "يرجى اختيار توصية الفحص القانوني الشكلي.")
            return redirect('/accreditation/legal-hub/?section=1')

        try:
            with transaction.atomic():
                if grievance.status in (
                    RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
                    RegistryGrievanceAppeal.AppealStatus.SENT_TO_LEGAL,
                ):
                    transition_grievance_status(
                        grievance=grievance,
                        new_status=RegistryGrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW,
                        actor=request.user,
                        notes="بدء الفحص القانوني الشكلي والتوقيع من بوابة مدير عام الشؤون القانونية",
                    )

                review = conduct_legal_admissibility_review(
                    grievance=grievance,
                    legal_director=request.user,
                    standing_verified=standing_verified,
                    deadline_verified=deadline_verified,
                    documents_complete=documents_complete,
                    admissibility_recommendation=recommendation,
                    legal_notes=legal_notes or "تم استيفاء الفحص القانوني الشكلي وفق اللائحة.",
                )

                _log_sec_action(
                    section_number=6,
                    action_code='LEGAL_GRIEVANCE_FORMAL_REVIEW',
                    title=f"نتيجة الفحص القانوني الشكلي للتظلم ({grievance.grievance_number}): {review.get_admissibility_recommendation_display()}",
                    actor=request.user,
                    application=grievance.decision.application if grievance.decision_id else None,
                    target_role=User.Roles.COUNCIL_SECRETARY,
                    notes=legal_notes,
                )
                for sec in get_council_secretary_users():
                    send_notification(
                        user=sec,
                        title=f"نتيجة الفحص القانوني للتظلم ({grievance.grievance_number}): {review.get_admissibility_recommendation_display()}",
                        message=(
                            f"أصدر مدير الشؤون القانونية رأيه الشكلي في التظلم رقم ({grievance.grievance_number}) "
                            f"المقدم من ({grievance.institution.name}): [{review.get_admissibility_recommendation_display()}]. "
                            f"{legal_notes}"
                        ),
                        url="/accreditation/secretariat-hub/?section=6",
                    )
            messages.success(request, f"تم اعتماد نتيجة الفحص القانوني الشكلي للتظلم ({grievance.grievance_number}) وإشعار سكرتارية الأمانة العامة.")
        except (ValueError, PermissionError) as e:
            messages.error(request, str(e))

    return redirect('/accreditation/legal-hub/?section=1')


@login_required
def legal_hub_policy_opinion(request, policy_pk):
    """القسم 2: إصدار الرأي والمراجعة القانونية على لائحة أو سياسة وإعادتها للقسم 7 بالسكرتارية."""
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_legal_director_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: المراجعة القانونية للوائح والسياسات مخصصة حصراً لمدير الشؤون القانونية.")

    policy = get_object_or_404(CouncilPolicy, pk=policy_pk)
    if policy.status in [
        CouncilPolicy.RatificationStatus.RATIFIED,
        CouncilPolicy.RatificationStatus.EFFECTIVE,
        CouncilPolicy.RatificationStatus.SUPERSEDED,
    ]:
        return HttpResponseForbidden("اللائحة مصادق عليها أو نافذة رسمياً ولا يمكن تعديل الرأي القانوني عليها.")

    verdict = request.POST.get('legal_verdict', 'COMPLIANT').strip()
    if verdict not in {'COMPLIANT', 'NEEDS_AMENDMENT'}:
        verdict = 'NEEDS_AMENDMENT'
    notes = request.POST.get('legal_notes', '').strip()
    verdict_label = 'مستوفية ومطابقة قانونياً' if verdict == 'COMPLIANT' else 'تحتاج تعديلات صياغية/قانونية'

    with transaction.atomic():
        policy.legal_review_status = verdict
        policy.legal_opinion_notes = notes or verdict_label
        policy.legal_reviewed_by = request.user
        policy.legal_reviewed_at = timezone.now()
        if policy.status in [
            CouncilPolicy.RatificationStatus.DRAFT,
            CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW,
            CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION,
            CouncilPolicy.RatificationStatus.RETURNED_WITH_REMARKS,
        ]:
            policy.status = (
                CouncilPolicy.RatificationStatus.LEGAL_CLEARED
                if verdict == 'COMPLIANT'
                else CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION
            )
        policy.save(update_fields=[
            'legal_review_status', 'legal_opinion_notes', 'legal_reviewed_by',
            'legal_reviewed_at', 'status', 'updated_at',
        ])

        _log_sec_action(
            section_number=7,
            action_code='LEGAL_POLICY_OPINION',
            title=f"رأي الشؤون القانونية في اللائحة ({policy.title}): {verdict_label}",
            actor=request.user,
            target_role=User.Roles.COUNCIL_SECRETARY,
            notes=notes,
        )
        record_audit_log(
            user=request.user,
            action='LEGAL_POLICY_REVIEWED',
            target_model='CouncilPolicy',
            target_id=policy.pk,
            details=f"المراجعة القانونية للائحة ({policy.title}): {verdict_label}. {notes}",
            request=request,
        )
        for sec in get_council_secretary_users():
            send_notification(
                user=sec,
                title=f"الرأي القانوني حول اللائحة/السياسة: {policy.title}",
                message=f"أفاد مدير الشؤون القانونية بشأن ({policy.title}): [{verdict_label}]. {notes}",
                url="/accreditation/secretariat-hub/?section=7",
            )
        if verdict != 'COMPLIANT' and policy.proposed_by_id and policy.proposed_by_id != request.user.pk:
            send_notification(
                user=policy.proposed_by,
                title=f"ملاحظات الشؤون القانونية للتعديل على مسودة اللائحة: {policy.title}",
                message=f"أفاد مدير الشؤون القانونية بملاحظات صياغية مطلوبة على ({policy.title}): {notes or verdict_label}",
                url="/decisions/policies/registry/?tab=drafts",
            )
    messages.success(request, f"تم توثيق الرأي القانوني للائحة ({policy.title}) وإشعار سكرتارية الأمانة العامة (القسم 7).")
    return redirect('/accreditation/legal-hub/?section=2')


@login_required
def legal_hub_nomination_opinion(request, nomination_pk):
    """القسم 2: إصدار الرأي والمراجعة القانونية على ملف ترشيح عضوية المجلس وإعادته للقسم 7 بالسكرتارية."""
    from django.http import HttpResponseNotAllowed
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    if not _is_legal_director_operator(request.user):
        return HttpResponseForbidden("غير مصرح لك: المراجعة القانونية لملفات الترشيح مخصصة حصراً لمدير الشؤون القانونية.")

    nomination = get_object_or_404(BoardNomination, pk=nomination_pk)
    verdict = request.POST.get('legal_verdict', 'COMPLIANT').strip()
    if verdict not in {'COMPLIANT', 'NEEDS_AMENDMENT'}:
        verdict = 'NEEDS_AMENDMENT'
    notes = request.POST.get('legal_notes', '').strip()
    verdict_label = 'مستوفي الشروط القانونية للترشيح' if verdict == 'COMPLIANT' else 'ملاحظات/نواقص قانونية مطلوبة'

    with transaction.atomic():
        _log_sec_action(
            section_number=7,
            action_code='LEGAL_NOMINATION_OPINION',
            title=f"رأي الشؤون القانونية في ترشيح ({nomination.nominee_name}): {verdict_label}",
            actor=request.user,
            target_role=User.Roles.COUNCIL_SECRETARY,
            notes=notes,
        )
        record_audit_log(
            user=request.user,
            action='LEGAL_NOMINATION_REVIEWED',
            target_model='BoardNomination',
            target_id=nomination.pk,
            details=f"المراجعة القانونية لملف ترشيح ({nomination.nominee_name}): {verdict_label}. {notes}",
            request=request,
        )
        for sec in get_council_secretary_users():
            send_notification(
                user=sec,
                title=f"الرأي القانوني حول ترشيح: {nomination.nominee_name}",
                message=f"أفاد مدير الشؤون القانونية بشأن ترشيح ({nomination.nominee_name}): [{verdict_label}]. {notes}",
                url="/accreditation/secretariat-hub/?section=7",
            )
    messages.success(request, f"تم توثيق الرأي القانوني لترشيح ({nomination.nominee_name}) وإشعار سكرتارية الأمانة العامة (القسم 7).")
    return redirect('/accreditation/legal-hub/?section=2')
