"""
Sovereign Executive Hubs:
1. H.E. Minister of Higher Education & Scientific Research Hub (MINISTER — 5 Sections)
2. H.E. Prime Minister Sovereign Hub (PRIME_MINISTER — 4 Sections)
======================================================================================
متناسقة بالكامل مع البوابات الثماني ومنظومة اللوائح والتعاميم ونسب الالتزام (0009):
- فصل كامل للواجهتين بـ 403 Forbidden عن الأدوار غير السيادية.
- ربط تلقائي لإشعارات وتوثيق المعاملات السيادية مع سكرتارية الأمانة (القسم 7)،
  والأمين العام (القسم 2)، ورئيس المجلس (القسم 4).
- تفعيل اختياري ذكي لحساب المعيّن بقرار جمهوري (ربط حساب موجود أو إنشاء حساب فوري بدوره القيادي).
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.utils import timezone

from apps.accounts.models import User
from apps.institutions.models import Institution, College, AcademicProgram
from apps.surveillance.models import ContinuousImprovementPlan, AnnualMonitoringReport
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal
from .models import (
    CouncilMeeting,
    AccreditationDecision,
    AccreditationCertificate,
    BoardNomination,
    CouncilPolicy,
    PolicyAcknowledgment,
    OfficialCircular,
    SovereignTransaction,
)


def _is_minister_hub_operator(user):
    return bool(
        user and user.is_authenticated and (
            user.is_superuser or user.role in [User.Roles.MINISTER, User.Roles.ADMIN]
        )
    )


def _is_pm_hub_operator(user):
    return bool(
        user and user.is_authenticated and (
            user.is_superuser or user.role in [User.Roles.PRIME_MINISTER, User.Roles.ADMIN]
        )
    )


def _build_national_kpis():
    total_institutions = Institution.objects.count()
    public_universities = Institution.objects.filter(
        institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY
    ).count()
    private_universities = Institution.objects.filter(
        institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY
    ).count()
    community_colleges = Institution.objects.filter(
        institution_type__in=[
            Institution.InstitutionType.UNIVERSITY_COLLEGE,
            Institution.InstitutionType.HIGHER_INSTITUTE,
        ]
    ).count()
    total_colleges = College.objects.count()
    total_programs = AcademicProgram.objects.count()

    active_certs = AccreditationCertificate.objects.filter(
        status=AccreditationCertificate.CertificateStatus.ACTIVE, is_revoked=False
    )
    suspended_revoked_certs = AccreditationCertificate.objects.filter(
        Q(is_revoked=True) | Q(status__in=[
            AccreditationCertificate.CertificateStatus.SUSPENDED,
            AccreditationCertificate.CertificateStatus.REVOKED,
        ])
    ).count()

    return {
        'total_institutions': total_institutions,
        'public_universities': public_universities,
        'private_universities': private_universities,
        'community_colleges': community_colleges,
        'total_colleges': total_colleges,
        'total_programs': total_programs,
        'active_certs_count': active_certs.count(),
        'inst_accredited_count': active_certs.filter(decision__application__program__isnull=True).count(),
        'prog_accredited_count': active_certs.filter(decision__application__program__isnull=False).count(),
        'suspended_revoked_certs': suspended_revoked_certs,
        'total_meetings': CouncilMeeting.objects.count(),
        'total_decisions': AccreditationDecision.objects.count(),
        'full_accreditation_decisions': AccreditationDecision.objects.filter(
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION
        ).count(),
        'cip_total': ContinuousImprovementPlan.objects.count(),
        'cip_approved': ContinuousImprovementPlan.objects.filter(is_approved_by_council=True).count(),
        'amr_total': AnnualMonitoringReport.objects.count(),
        'grievances_total': RegistryGrievanceAppeal.objects.count(),
        'governorate_stats': list(
            Institution.objects.values('governorate').annotate(total=Count('id')).order_by('-total')[:8]
        ),
    }


# ==============================================================================
# 1. بوابة معالي وزير التعليم العالي والبحث العلمي (MINISTER — 5 أقسام)
# ==============================================================================

@login_required
def minister_hub_dashboard(request):
    """
    بوابة معالي وزير التعليم العالي والبحث العلمي (5 أقسام):
      1. المصادقة الوزارية على اللوائح والسياسات والنشر والنفاذ + نسب الالتزام.
      2. ترشيحات رئاسة وعضوية مجلس الإدارة (المرفوعة لدولة رئيس الوزراء).
      3. التعاميم والتوجيهات الوزارية الرسمية (OfficialCircular).
      4. الرقابة الاستراتيجية على التعليم العالي والاعتماد وخطط التحسين والتظلمات (قراءة).
      5. سجل القرارات الوزارية والمعاملات السيادية المؤرشفة.
    """
    if not _is_minister_hub_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة معالي وزير التعليم العالي والبحث العلمي (5 أقسام) مخصصة حصراً لمعالي الوزير."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 5:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # Section 1: Policies pending ratification & published effective compliance + Standards pending Ministerial activation!
    from apps.standards.models import StandardVersion
    from apps.institutions.models import OpeningRequest
    from apps.decisions.models import AccreditationExternalNotice, JointEnforcementOrder, NationalQualityStatusReport

    all_policies_qs = CouncilPolicy.objects.select_related(
        'proposed_by', 'legal_reviewed_by', 'ratified_by', 'published_by', 'supersedes_policy'
    ).prefetch_related('acknowledgments').order_by('-submission_date', '-updated_at')

    sec1_pending_policies = list(all_policies_qs.filter(
        status=CouncilPolicy.RatificationStatus.PENDING_RATIFICATION
    ))
    sec1_pending_standards = list(
        StandardVersion.objects.filter(
            status=StandardVersion.VersionStatus.APPROVED
        ).order_by('-updated_at')
    )
    sec1_active_standards = list(
        StandardVersion.objects.filter(
            status=StandardVersion.VersionStatus.ACTIVE
        ).order_by('track', 'academic_sector', '-effective_date')[:25]
    )
    sec1_effective_policies = []
    for p in all_policies_qs.filter(
        status__in=[CouncilPolicy.RatificationStatus.RATIFIED, CouncilPolicy.RatificationStatus.EFFECTIVE]
    )[:25]:
        sec1_effective_policies.append({
            'policy': p,
            'ack_count': p.acknowledgments.count(),
            'impl_count': p.acknowledgments.filter(
                implementation_status=PolicyAcknowledgment.ImplementationStatus.IMPLEMENTED
            ).count(),
        })

    # Section 2: Board Nominations (Minister creates/tracks & can document decree if needed)
    nominations_qs = BoardNomination.objects.select_related('appointed_user', 'pm_endorsed_by').order_by('-nomination_date', '-created_at')
    sec2_nominations = list(nominations_qs[:40])
    sec2_returned_count = nominations_qs.filter(
        status=BoardNomination.NominationStatus.RETURNED_FOR_COMPLETION
    ).count()
    candidate_users = User.objects.filter(
        is_active=True, approval_status=User.ApprovalStatus.APPROVED
    ).order_by('first_name', 'username')[:100]

    # Section 3: Ministerial Official Circulars
    sec3_circulars = []
    for c in OfficialCircular.objects.select_related('issued_by', 'linked_policy').prefetch_related('acknowledgments').order_by('-issue_date', '-created_at')[:30]:
        sec3_circulars.append({
            'circular': c,
            'ack_count': c.acknowledgments.count(),
        })

    # Section 4: Strategic Oversight KPIs, Incoming Accreditation Notices, Joint Enforcement Orders, Opening Licenses & Article 41 Reports
    kpis = _build_national_kpis()
    sec4_recent_decisions = AccreditationDecision.objects.select_related(
        'application__institution', 'application__program', 'meeting', 'certificate'
    ).order_by('-decision_date')[:15]
    sec4_recent_cips = ContinuousImprovementPlan.objects.select_related(
        'decision__application__institution'
    ).order_by('-submission_date')[:10]
    sec4_ministry_notices = AccreditationExternalNotice.objects.select_related(
        'decision__application__institution', 'decision__application__program', 'certificate', 'signed_by', 'acknowledged_by'
    ).filter(
        target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
        status__in=[
            AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
            AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
        ],
    ).order_by('-dispatched_at')[:30]
    sec4_pending_notices_count = AccreditationExternalNotice.objects.filter(
        target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
        status=AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
    ).count()
    sec4_joint_orders = list(
        JointEnforcementOrder.objects.select_related(
            'institution', 'college', 'program', 'decision', 'certificate'
        ).order_by('-created_at')[:30]
    )
    sec4_pending_joint_orders_count = JointEnforcementOrder.objects.filter(
        status=JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL
    ).count()
    sec4_pending_openings = list(
        OpeningRequest.objects.select_related('institution', 'target_college').filter(
            stage__in=[
                OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE,
                OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE,
            ]
        ).order_by('-updated_at')[:25]
    )
    sec4_quality_reports = list(
        NationalQualityStatusReport.objects.select_related('submitted_by', 'minister_reviewed_by').exclude(
            status=NationalQualityStatusReport.ReportStatus.DRAFT
        ).order_by('-created_at')[:15]
    )
    sec4_pending_reports_count = NationalQualityStatusReport.objects.filter(
        status=NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_MINISTER
    ).count()

    # Section 5: Sovereign Transactions & Ministerial Archive
    sec5_transactions = SovereignTransaction.objects.select_related('sender', 'recipient').order_by('-submission_date')[:40]
    sec5_all_policies = list(all_policies_qs[:30])

    sec1_badge = len(sec1_pending_policies) + len(sec1_pending_standards)
    sec4_badge = sec4_pending_notices_count + sec4_pending_joint_orders_count + len(sec4_pending_openings) + sec4_pending_reports_count

    sections_meta = [
        {'num': 1, 'title': '1. المصادقة على اللوائح والمعايير والنفاذ', 'icon': 'fa-file-signature', 'badge': sec1_badge, 'total': all_policies_qs.count() + len(sec1_pending_standards)},
        {'num': 2, 'title': '2. ترشيحات مجلس الإدارة (لرئاسة الوزراء)', 'icon': 'fa-user-tie', 'badge': sec2_returned_count, 'total': nominations_qs.count()},
        {'num': 3, 'title': '3. التعاميم والتوجيهات الوزارية الرسمية', 'icon': 'fa-bullhorn', 'badge': 0, 'total': len(sec3_circulars)},
        {'num': 4, 'title': '4. إخطارات الاعتماد والأوامر المشتركة والتراخيص', 'icon': 'fa-chart-pie', 'badge': sec4_badge, 'total': kpis['total_institutions']},
        {'num': 5, 'title': '5. سجل القرارات والمعاملات السيادية', 'icon': 'fa-landmark', 'badge': 0, 'total': SovereignTransaction.objects.count()},
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': sec1_badge + sec2_returned_count + sec4_badge,
        'sec1_pending_policies': sec1_pending_policies,
        'sec1_pending_standards': sec1_pending_standards,
        'sec1_active_standards': sec1_active_standards,
        'sec1_effective_policies': sec1_effective_policies,
        'sec2_nominations': sec2_nominations,
        'position_choices': BoardNomination.ProposedPosition.choices,
        'nomination_status_choices': BoardNomination.NominationStatus.choices,
        'candidate_users': candidate_users,
        'sec3_circulars': sec3_circulars,
        'circular_types': OfficialCircular.CircularType.choices,
        'audience_choices': CouncilPolicy.TargetAudience.choices,
        'kpis': kpis,
        'sec4_recent_decisions': sec4_recent_decisions,
        'sec4_recent_cips': sec4_recent_cips,
        'sec4_ministry_notices': sec4_ministry_notices,
        'sec4_joint_orders': sec4_joint_orders,
        'sec4_pending_openings': sec4_pending_openings,
        'sec4_quality_reports': sec4_quality_reports,
        'sec5_transactions': sec5_transactions,
        'sec5_all_policies': sec5_all_policies,
        'now_date': timezone.now().date(),
    }
    return render(request, 'dashboard/roles/minister_hub.html', context)


# ==============================================================================
# 2. بوابة دولة رئيس مجلس الوزراء (PRIME_MINISTER — 4 أقسام سيادية مستقلة)
# ==============================================================================

@login_required
def pm_hub_dashboard(request):
    """
    بوابة دولة رئيس مجلس الوزراء السيادية المستقلة (4 أقسام):
      1. مذكرات ترشيح مجلس إدارة الاعتماد الواردة من معالي الوزير (إصدار قرار جمهوري + تفعيل/ربط حساب المعيّن، أو إعادة للاستكمال).
      2. التشكيل السيادي الحالي لمجلس الإدارة والقرارات الجمهورية النافذة وفترات التعيين.
      3. اللوائح الوطنية المعتمدة والتوجيهات والتعاميم السيادية العليا.
      4. لوحة المؤشرات الوطنية العليا وسجل المعاملات السيادية.
    """
    if not _is_pm_hub_operator(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: البوابة السيادية لدولة رئيس مجلس الوزراء (4 أقسام) مخصصة حصراً لديوان رئاسة مجلس الوزراء."
        )

    try:
        active_section = int(request.GET.get('section', 1))
        if active_section < 1 or active_section > 4:
            active_section = 1
    except (ValueError, TypeError):
        active_section = 1

    # Section 1: Pending Board Nominations from Minister
    nominations_qs = BoardNomination.objects.select_related(
        'appointed_user', 'pm_endorsed_by', 'created_by'
    ).order_by('-nomination_date', '-created_at')

    sec1_pending_nominations = list(nominations_qs.filter(
        status__in=[
            BoardNomination.NominationStatus.SUBMITTED_TO_PM,
            BoardNomination.NominationStatus.UNDER_REVIEW,
        ]
    ))
    sec1_returned_nominations = list(nominations_qs.filter(
        status=BoardNomination.NominationStatus.RETURNED_FOR_COMPLETION
    )[:15])
    candidate_users = User.objects.filter(
        is_active=True, approval_status=User.ApprovalStatus.APPROVED
    ).order_by('first_name', 'username')[:100]

    # Section 2: Active Sovereign Board Roster (Decreed Appointments)
    sec2_decreed_nominations = []
    for n in nominations_qs.filter(status=BoardNomination.NominationStatus.DECREE_ISSUED):
        sec2_decreed_nominations.append({
            'nomination': n,
            'is_active_term': n.is_appointment_active(),
        })

    # Section 3: National Policies & Sovereign Circulars
    sec3_effective_policies = CouncilPolicy.objects.filter(
        status__in=[CouncilPolicy.RatificationStatus.RATIFIED, CouncilPolicy.RatificationStatus.EFFECTIVE]
    ).select_related('ratified_by').order_by('-effective_date', '-ratification_date')[:25]
    sec3_circulars = OfficialCircular.objects.select_related('issued_by').order_by('-issue_date', '-created_at')[:25]

    # Section 4: National Higher Education KPIs & Sovereign Transactions Log
    kpis = _build_national_kpis()
    sec4_transactions = SovereignTransaction.objects.select_related('sender', 'recipient').order_by('-submission_date')[:40]

    sections_meta = [
        {'num': 1, 'title': '1. مذكرات ترشيح مجلس الإدارة والقرارات الجمهورية', 'icon': 'fa-scroll', 'badge': len(sec1_pending_nominations), 'total': nominations_qs.count()},
        {'num': 2, 'title': '2. التشكيل السيادي لمجلس الإدارة وفترات التعيين', 'icon': 'fa-users-rectangle', 'badge': 0, 'total': len(sec2_decreed_nominations)},
        {'num': 3, 'title': '3. اللوائح الوطنية والتوجيهات السيادية العليا', 'icon': 'fa-scale-balanced', 'badge': 0, 'total': sec3_effective_policies.count()},
        {'num': 4, 'title': '4. المؤشرات الوطنية وسجل المعاملات السيادية', 'icon': 'fa-globe', 'badge': 0, 'total': SovereignTransaction.objects.count()},
    ]

    context = {
        'active_section': active_section,
        'sections_meta': sections_meta,
        'total_pending_all': len(sec1_pending_nominations),
        'sec1_pending_nominations': sec1_pending_nominations,
        'sec1_returned_nominations': sec1_returned_nominations,
        'candidate_users': candidate_users,
        'sec2_decreed_nominations': sec2_decreed_nominations,
        'sec3_effective_policies': sec3_effective_policies,
        'sec3_circulars': sec3_circulars,
        'circular_types': OfficialCircular.CircularType.choices,
        'audience_choices': CouncilPolicy.TargetAudience.choices,
        'kpis': kpis,
        'sec4_transactions': sec4_transactions,
        'now_date': timezone.now().date(),
    }
    return render(request, 'dashboard/roles/pm_hub.html', context)


# ==============================================================================
# 3. بوابة قطاعات وزارة التعليم العالي والمجلس الأعلى (MOHE Stakeholders Hub)
# ==============================================================================

MOHE_STAKEHOLDER_HUB_ROLES = (
    User.Roles.MOHE_EDUCATIONAL_SECTOR,
    User.Roles.SUPREME_COUNCIL_HE,
    User.Roles.MOHE_ADMISSIONS_DIRECTOR,
    User.Roles.MINISTER,
    User.Roles.ADMIN,
)


@login_required
def mohe_stakeholder_hub_dashboard(request):
    """
    Dedicated role-scoped workspace for Ministry of Higher Education & Supreme Council stakeholders:
      - MOHE_EDUCATIONAL_SECTOR: Preliminary screening queue, feasibility & private bank guarantee verification.
      - SUPREME_COUNCIL_HE: Colleges & postgraduate programs awaiting Supreme Council ratification (Law 13/2005 Art. 10).
      - MOHE_ADMISSIONS_DIRECTOR: Ministerial final licenses awaiting Unified Admissions Portal activation & seat capacities.
    Strict 403 Forbidden for non-Ministry roles.
    """
    user = request.user
    if not (user.is_superuser or user.role in MOHE_STAKEHOLDER_HUB_ROLES):
        return HttpResponseForbidden(
            "غير مصرح لك: بوابة قطاعات وزارة التعليم العالي والمجلس الأعلى مخصصة حصراً لمستهدفي الوزارة والمجلس الأعلى."
        )

    from apps.institutions.models import OpeningRequest
    from apps.decisions.models import AccreditationExternalNotice, JointEnforcementOrder, NationalQualityStatusReport
    from apps.surveillance.models import ImprovementSurveillanceCycle

    all_opening_qs = OpeningRequest.objects.select_related(
        'institution', 'target_college', 'submitted_by', 'licensed_by'
    ).order_by('-updated_at')

    pending_screening_qs = all_opening_qs.filter(
        stage=OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING
    )
    in_caqa_review_qs = all_opening_qs.filter(
        stage__in=[
            OpeningRequest.Stage.STAGE_3_FEES_PENDING,
            OpeningRequest.Stage.STAGE_3_DESK_REVIEW,
            OpeningRequest.Stage.STAGE_3_DEFICIENCY,
            OpeningRequest.Stage.STAGE_4_SITE_VISIT,
            OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO,
            OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
        ]
    )
    pending_final_license_qs = all_opening_qs.filter(
        stage=OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE
    )
    licensed_qs = all_opening_qs.filter(
        stage=OpeningRequest.Stage.STAGE_6_LICENSED
    )

    # Role-specific interoperability queues across Accreditation, Surveillance, Admissions & Policies!
    adm_status_filter = request.GET.get('adm_status', '').strip()
    prog_search = request.GET.get('prog_q', '').strip()
    programs_qs = AcademicProgram.objects.select_related('college__institution', 'linked_license').order_by(
        'college__institution__name', 'college__name', 'name'
    )
    if adm_status_filter and adm_status_filter in dict(AcademicProgram.AdmissionsStatus.choices):
        programs_qs = programs_qs.filter(admissions_status=adm_status_filter)
    if prog_search:
        programs_qs = programs_qs.filter(
            Q(name__icontains=prog_search)
            | Q(college__institution__name__icontains=prog_search)
            | Q(admissions_portal_code__icontains=prog_search)
        )

    joint_orders_qs = JointEnforcementOrder.objects.select_related(
        'institution', 'college', 'program', 'decision', 'certificate'
    ).order_by('-created_at')
    admissions_pending_orders = list(
        joint_orders_qs.filter(
            status__in=[
                JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS,
                JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL,
            ]
        )[:30]
    )
    admissions_executed_orders = list(
        joint_orders_qs.filter(
            status__in=[
                JointEnforcementOrder.OrderStatus.EXECUTED,
                JointEnforcementOrder.OrderStatus.LIFTED,
            ]
        )[:20]
    )
    ministry_ack_notices = list(
        AccreditationExternalNotice.objects.select_related(
            'decision__application__institution', 'decision__application__program', 'certificate'
        ).filter(
            target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
            status=AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
        ).order_by('-acknowledged_at')[:20]
    )

    # Educational Sector queue: Private universities in surveillance / sanctioned / extended improvement cycles
    ed_sector_risk_cycles = list(
        ImprovementSurveillanceCycle.objects.select_related(
            'decision__application__institution', 'decision__application__program'
        ).filter(
            Q(extension_count__gt=0)
            | Q(final_outcome__in=[
                ImprovementSurveillanceCycle.FinalOutcome.EXTEND_WITH_FINAL_WARNING,
                ImprovementSurveillanceCycle.FinalOutcome.SUSPEND_CERTIFICATE,
                ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE,
            ])
            | Q(decision__application__institution__institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY)
        ).order_by('-updated_at')[:25]
    )
    ed_sector_sanction_orders = list(
        joint_orders_qs.filter(
            action_type__in=[
                JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS,
                JointEnforcementOrder.ActionType.REDUCE_CAPACITY,
                JointEnforcementOrder.ActionType.REVOKE_LICENSE_CLOSURE,
            ]
        )[:25]
    )

    # Supreme Council queue: National Quality Status Reports (Article 41), Accredited Decisions & Effective Policies
    supreme_quality_reports = list(
        NationalQualityStatusReport.objects.select_related('submitted_by', 'minister_reviewed_by').exclude(
            status=NationalQualityStatusReport.ReportStatus.DRAFT
        ).order_by('-created_at')[:15]
    )
    supreme_recent_decisions = list(
        AccreditationDecision.objects.select_related(
            'application__institution', 'application__program', 'certificate'
        ).order_by('-decision_date')[:20]
    )
    supreme_effective_policies = list(
        CouncilPolicy.objects.filter(
            status__in=[CouncilPolicy.RatificationStatus.RATIFIED, CouncilPolicy.RatificationStatus.EFFECTIVE]
        ).order_by('-effective_date', '-ratification_date')[:20]
    )

    role_profiles = {
        User.Roles.MOHE_EDUCATIONAL_SECTOR: {
            'title': 'بوابة قطاع الشؤون التعليمية والإدارة العامة للتعليم الأهلي',
            'subtitle': 'الفحص المبدئي لطلبات الافتتاح والضمان البنكي (10%) + رقابة الجامعات الأهلية المتعثرة في دورات التحسين والجزاءات',
            'icon': 'fa-building-columns',
            'badge': 'قطاع الشؤون التعليمية / التعليم الأهلي',
            'primary_queue_title': 'طلبات الافتتاح الواردة للفحص المبدئي والرفع لمعالي الوزير',
            'primary_queue': list(pending_screening_qs[:40]),
        },
        User.Roles.SUPREME_COUNCIL_HE: {
            'title': 'بوابة المجلس الأعلى للتعليم العالي والجامعات',
            'subtitle': 'المصادقة السيادية على الكليات والدراسات العليا + التقارير الوطنية لحالة الجودة (المادة 41) والسياسات والاعتمادات',
            'icon': 'fa-landmark',
            'badge': 'المجلس الأعلى للتعليم العالي',
            'primary_queue_title': 'ملفات الكليات والدراسات العليا والجامعات الحكومية بانتظار المصادقة السيادية',
            'primary_queue': list(
                all_opening_qs.filter(
                    Q(stage=OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL)
                    | Q(entity_type__in=[OpeningRequest.EntityType.COLLEGE, OpeningRequest.EntityType.POSTGRAD_PROGRAM])
                )[:40]
            ),
        },
        User.Roles.MOHE_ADMISSIONS_DIRECTOR: {
            'title': 'بوابة الإدارة العامة للقبول والتسجيل والتنسيق الموحد',
            'subtitle': 'تنفيذ أوامر التجميد والتحديث المشتركة (المجلس ↔ الوزارة) وإدارة الطاقة الاستيعابية وحالة القبول لكل البرامج القائمة',
            'icon': 'fa-id-card-clip',
            'badge': 'القبول والتسجيل والتنسيق الموحد',
            'primary_queue_title': 'الكيانات الصادر لها ترخيص وزاري نهائي (الطاقة الاستيعابية والتنسيق الموحد)',
            'primary_queue': list(licensed_qs[:40]),
        },
    }

    profile = role_profiles.get(
        user.role,
        {
            'title': 'بوابة قطاعات وزارة التعليم العالي والمجلس الأعلى',
            'subtitle': 'إشراف موحد على دورة تراخيص الافتتاح والطاقة الاستيعابية والتنفيذ المشترك مع مجلس الاعتماد',
            'icon': 'fa-landmark-dome',
            'badge': user.get_role_display(),
            'primary_queue_title': 'أحدث طلبات الافتتاح والتراخيص في الوزارة',
            'primary_queue': list(all_opening_qs[:40]),
        },
    )

    kpis = _build_national_kpis()
    context = {
        'profile': profile,
        'kpis': kpis,
        'opening_stats': {
            'total': all_opening_qs.count(),
            'pending_screening': pending_screening_qs.count(),
            'in_caqa_review': in_caqa_review_qs.count(),
            'pending_final_license': pending_final_license_qs.count(),
            'licensed': licensed_qs.count(),
            'pending_joint_orders': len(admissions_pending_orders),
            'programs_blocked': AcademicProgram.objects.filter(
                admissions_status__in=[
                    AcademicProgram.AdmissionsStatus.SUSPENDED,
                    AcademicProgram.AdmissionsStatus.REVOKED,
                ]
            ).count(),
        },
        'recent_requests': list(all_opening_qs[:20]),
        'licensed_list': list(licensed_qs[:20]),
        'can_manage_admissions': bool(
            user.is_superuser or user.role in (User.Roles.MOHE_ADMISSIONS_DIRECTOR, User.Roles.MINISTER, User.Roles.ADMIN)
        ),
        'is_admissions_view': user.role in (User.Roles.MOHE_ADMISSIONS_DIRECTOR, User.Roles.MINISTER, User.Roles.ADMIN) or user.is_superuser,
        'is_ed_sector_view': user.role in (User.Roles.MOHE_EDUCATIONAL_SECTOR, User.Roles.MINISTER, User.Roles.ADMIN) or user.is_superuser,
        'is_supreme_council_view': user.role in (User.Roles.SUPREME_COUNCIL_HE, User.Roles.MINISTER, User.Roles.ADMIN) or user.is_superuser,
        'admissions_pending_orders': admissions_pending_orders,
        'admissions_executed_orders': admissions_executed_orders,
        'ministry_ack_notices': ministry_ack_notices,
        'managed_programs': list(programs_qs[:60]),
        'admissions_status_choices': AcademicProgram.AdmissionsStatus.choices,
        'adm_status_filter': adm_status_filter,
        'prog_search': prog_search,
        'ed_sector_risk_cycles': ed_sector_risk_cycles,
        'ed_sector_sanction_orders': ed_sector_sanction_orders,
        'supreme_quality_reports': supreme_quality_reports,
        'supreme_recent_decisions': supreme_recent_decisions,
        'supreme_effective_policies': supreme_effective_policies,
        'now_date': timezone.now().date(),
    }
    return render(request, 'dashboard/roles/mohe_stakeholder_hub.html', context)
