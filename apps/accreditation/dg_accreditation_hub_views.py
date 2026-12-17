"""
DG Accreditation & Licensing Hub Views (بوابة مدير عام الاعتماد والتراخيص — 4 أقسام)
===================================================================================
متناسقة بالكامل مع بوابة سكرتارية الأمانة العامة الموحدة (القسمان 1 و4):
  1. القسم الأول: طلبات الاعتماد الواردة من السكرتارية للتوقيع (توقيع -> عودة تلقائية للقسم 8 بالسكرتارية | رفض -> عودة تلقائية للقسم 1).
  2. القسم الثاني: تقارير الفحص المكتبي والتقييم الذاتي الواردة للتوقيع (توقيع -> عودة تلقائية للقسم 4 بالسكرتارية | رفض -> عودة تلقائية للقسم 4).
  3. القسم الثالث: سجل التراخيص والأهلية والمؤسسات والبرامج الأكاديمية.
  4. القسم الرابع: سجل توقيعاتي وقراراتي (الأرشيف والرقابة).
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpResponseForbidden

from apps.accounts.models import User
from apps.institutions.models import Institution, AcademicProgram
from .models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    SecretariatActionLog,
)
from .secretariat_hub_views import _sync_legacy_applications_into_hub


def _is_dg_accreditation_operator(user):
    """Strictly ONLY DG_ACCREDITATION (or system superuser)."""
    return bool(
        user and user.is_authenticated and (
            user.role == User.Roles.DG_ACCREDITATION or user.is_superuser
        )
    )


@login_required
def dg_accreditation_hub_dashboard(request):
    """
    غرفة عمليات وبوابة مدير عام الاعتماد والتراخيص (4 أقسام).
    محصورة حصراً بدور DG_ACCREDITATION (أو مدير النظام).
    """
    if not _is_dg_accreditation_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة مدير عام الاعتماد والتراخيص (4 أقسام) مخصصة حصراً لمدير عام الاعتماد والتراخيص."
        )

    _sync_legacy_applications_into_hub()

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    base_hub_qs = SecretariatHubState.objects.select_related(
        'application__institution',
        'application__college',
        'application__program__college',
        'application__dean_endorsed_by',
        'application__president_endorsed_by',
        'dg_acc_app_signed_by',
        'dg_acc_ssr_signed_by',
    ).prefetch_related(
        'application__evidences',
        'application__invoices',
        'application__desk_reviews',
    )

    # 1. القسم الأول: طلبات الاعتماد الواردة للتوقيع (من القسم 1 بسكرتارية الأمانة)
    sec1_pending_apps = base_hub_qs.filter(
        app_intake_status=SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC
    ).order_by('-app_sent_to_dg_acc_at', '-updated_at')
    sec1_recent_signed = base_hub_qs.filter(
        app_intake_status__in=[
            SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED,
            SecretariatHubState.AppIntakeStatus.DG_ACC_REJECTED,
            SecretariatHubState.AppIntakeStatus.REJECTION_SENT_TO_UNI,
        ]
    ).order_by('-dg_acc_app_signed_at', '-updated_at')[:20]

    # 2. القسم الثاني: تقارير الفحص المكتبي والتقييم الذاتي الواردة للتوقيع (من القسم 4 بسكرتارية الأمانة)
    sec2_pending_ssrs = base_hub_qs.filter(
        desk_status=SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_ACC_FOR_SIGN
    ).order_by('-updated_at')
    sec2_recent_signed = base_hub_qs.filter(
        desk_status__in=[
            SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR,
            SecretariatHubState.DeskReviewFlowStatus.DG_ACC_REJECTED_SSR,
            SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL,
            SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC,
            SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI,
            SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR,
            SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL,
            SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR,
        ]
    ).order_by('-dg_acc_ssr_signed_at', '-updated_at')[:20]

    # 3. القسم الثالث: سجل التراخيص والأهلية والمؤسسات والبرامج
    search_q = request.GET.get('q', '').strip()
    inst_type_filter = request.GET.get('inst_type', '').strip()
    institutions_qs = Institution.objects.annotate(
        colleges_count=Count('colleges', distinct=True),
        programs_count=Count('colleges__programs', distinct=True),
        apps_count=Count('accreditation_applications', distinct=True),
    ).order_by('name')
    if search_q:
        institutions_qs = institutions_qs.filter(
            Q(name__icontains=search_q) | Q(code__icontains=search_q) | Q(decree_number__icontains=search_q)
        )
    if inst_type_filter:
        institutions_qs = institutions_qs.filter(institution_type=inst_type_filter)

    programs_qs = AcademicProgram.objects.select_related('college__institution').order_by('college__institution__name', 'name')
    if search_q:
        programs_qs = programs_qs.filter(
            Q(name__icontains=search_q) | Q(college__name__icontains=search_q) | Q(college__institution__name__icontains=search_q)
        )

    accredited_apps = AccreditationApplication.objects.filter(
        status__in=[
            ApplicationStatus.FULL_ACCREDITATION,
            ApplicationStatus.CONDITIONAL_ACCREDITATION,
        ]
    ).select_related('institution', 'college', 'program').order_by('-updated_at')[:30]

    from apps.decisions.models import AccreditationCertificate
    from apps.institutions.models import OpeningRequest, HigherEducationLicense

    pending_registry_certs = AccreditationCertificate.objects.select_related(
        'decision__application__institution', 'decision__application__program'
    ).filter(is_published_in_registry=False).order_by('-issue_date', '-pk')

    sec3_opening_pending = OpeningRequest.objects.filter(
        stage__in=[
            OpeningRequest.Stage.STAGE_3_DESK_REVIEW,
            OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION,
        ]
    ).select_related('institution', 'target_college').order_by('-updated_at')
    sec3_opening_recent = OpeningRequest.objects.exclude(
        stage=OpeningRequest.Stage.STAGE_1_DRAFT
    ).select_related('institution', 'target_college').order_by('-updated_at')[:20]
    sec3_licenses = HigherEducationLicense.objects.select_related(
        'institution', 'college', 'program'
    ).order_by('-created_at')[:25]
    unverified_legacy_licenses_count = HigherEducationLicense.objects.filter(
        is_verified_electronic=False
    ).count()

    # 4. القسم الرابع: سجل توقيعاتي وقراراتي (الأرشيف والرقابة)
    my_signed_hubs = base_hub_qs.filter(
        Q(dg_acc_app_signed_at__isnull=False) | Q(dg_acc_ssr_signed_at__isnull=False)
    ).order_by('-updated_at')[:50]
    my_action_logs = SecretariatActionLog.objects.filter(
        action_code__in=[
            'DG_ACC_SIGNED_APP_TO_SEC8',
            'DG_ACC_REJECTED_APP_RETURN_SEC1',
            'DG_ACC_SIGNED_SSR_RETURN_SEC4',
            'DG_ACC_REJECTED_SSR_RETURN_SEC4',
        ]
    ).select_related('actor', 'application__institution').order_by('-created_at')[:40]

    sec1_badge = sec1_pending_apps.count()
    sec2_badge = sec2_pending_ssrs.count()
    sec3_badge = pending_registry_certs.count() + sec3_opening_pending.count()

    sections_meta = [
        {
            'num': 1,
            'title': '1. طلبات الاعتماد الواردة للتوقيع',
            'icon': 'fa-file-signature',
            'badge': sec1_badge,
            'total': sec1_badge + sec1_recent_signed.count(),
        },
        {
            'num': 2,
            'title': '2. تقارير الفحص المكتبي والتقييم الذاتي',
            'icon': 'fa-clipboard-check',
            'badge': sec2_badge,
            'total': sec2_badge + sec2_recent_signed.count(),
        },
        {
            'num': 3,
            'title': '3. التراخيص وطلبات الافتتاح والسجل الوطني',
            'icon': 'fa-building-columns',
            'badge': sec3_badge,
            'total': institutions_qs.count() + sec3_licenses.count(),
        },
        {
            'num': 4,
            'title': '4. سجل التوقيعات والقرارات الصادرة',
            'icon': 'fa-clock-rotate-left',
            'badge': 0,
            'total': my_action_logs.count(),
        },
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_badge + sec3_badge,
        'sec1_pending_apps': sec1_pending_apps,
        'sec1_recent_signed': sec1_recent_signed,
        'sec2_pending_ssrs': sec2_pending_ssrs,
        'pending_registry_certs': pending_registry_certs,
        'sec3_opening_pending': sec3_opening_pending,
        'sec3_opening_recent': sec3_opening_recent,
        'sec3_licenses': sec3_licenses,
        'unverified_legacy_licenses_count': unverified_legacy_licenses_count,
        'sec2_recent_signed': sec2_recent_signed,
        'institutions_list': institutions_qs[:60],
        'programs_list': programs_qs[:60],
        'accredited_apps': accredited_apps,
        'search_q': search_q,
        'inst_type_filter': inst_type_filter,
        'institution_types': Institution.InstitutionType.choices,
        'my_signed_hubs': my_signed_hubs,
        'my_action_logs': my_action_logs,
    }
    return render(request, 'dashboard/roles/dg_accreditation_hub.html', context)
