"""
Central Interoperability & Bidirectional Enforcement Sync Service
between the Ministry of Higher Education & Scientific Research (MoHESR / Supreme Council)
and the Council for Accreditation and Quality Assurance of Higher Education (CAQA Yemen).

Provides single-source-of-truth helpers for:
  1. Computing live National Higher Education Quality KPIs & Tier Distributions (Article 41 Report).
  2. Synchronizing OpeningRequest license & seat capacity changes directly onto AcademicProgram(s).
  3. Creating & dispatching JointEnforcementOrder records when:
       - CAQA suspends or revokes an accreditation certificate (Stage 6 Improvement Cycle) -> Ministry + Admissions + Ed Sector + Supreme Council
       - Minister acknowledges an accreditation notice -> Referral to MOHE_ADMISSIONS_DIRECTOR for Unified Admissions update
       - Minister suspends admissions or revokes an opening license -> Sync to AcademicProgram + Emergency CAQA Review Alert
  4. Executing JointEnforcementOrder directives on AcademicProgram (Admissions status / seat capacity / portal code).
"""
from django.db import transaction
from django.db.models import Avg, Q
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    JointEnforcementOrder,
    SovereignTransaction,
)
from apps.institutions.models import AcademicProgram, College, Institution, OpeningRequest


def _dedupe_users(users):
    seen = set()
    out = []
    for u in users:
        if u and getattr(u, 'pk', None) and u.pk not in seen:
            seen.add(u.pk)
            out.append(u)
    return out


def get_active_users_by_roles(roles):
    return list(
        User.objects.filter(
            role__in=roles,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def get_institution_leadership_users(institution):
    if not institution:
        return []
    return list(
        User.objects.filter(
            institution=institution,
            role__in=[
                User.Roles.UNIVERSITY_PRESIDENT,
                User.Roles.INSTITUTION_OFFICER,
                User.Roles.COLLEGE_DEAN,
                User.Roles.COLLEGE_QUALITY_OFFICER,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def compute_national_quality_snapshot():
    """
    Computes live national KPIs for Article (41) National Quality Status Reports
    and Sovereign Dashboards (Minister + Supreme Council + PM).
    """
    from apps.surveillance.models import ImprovementSurveillanceCycle
    from apps.standards.models import StandardVersion

    active_certs_qs = AccreditationCertificate.objects.filter(
        status=AccreditationCertificate.CertificateStatus.ACTIVE,
        is_revoked=False,
    )
    suspended_certs_count = AccreditationCertificate.objects.filter(
        status=AccreditationCertificate.CertificateStatus.SUSPENDED
    ).count()
    revoked_certs_count = AccreditationCertificate.objects.filter(
        Q(status=AccreditationCertificate.CertificateStatus.REVOKED) | Q(is_revoked=True)
    ).count()

    tier_counts = {}
    for tier_code in (
        AccreditationTier.GOLD,
        AccreditationTier.SILVER,
        AccreditationTier.BRONZE,
        AccreditationTier.GOOD,
    ):
        tier_counts[tier_code] = active_certs_qs.filter(
            decision__accreditation_tier=tier_code
        ).count()

    cycles_qs = ImprovementSurveillanceCycle.objects.prefetch_related('gap_items').all()
    cycles_list = list(cycles_qs)
    avg_closure = (
        sum(c.completion_percentage for c in cycles_list) / len(cycles_list)
        if cycles_list
        else 0.0
    )

    programs_qs = AcademicProgram.objects.all()
    programs_open = programs_qs.filter(admissions_status=AcademicProgram.AdmissionsStatus.OPEN).count()
    programs_reduced = programs_qs.filter(admissions_status=AcademicProgram.AdmissionsStatus.REDUCED).count()
    programs_suspended = programs_qs.filter(admissions_status=AcademicProgram.AdmissionsStatus.SUSPENDED).count()
    programs_revoked = programs_qs.filter(admissions_status=AcademicProgram.AdmissionsStatus.REVOKED).count()

    opening_qs = OpeningRequest.objects.all()
    pending_standards_count = StandardVersion.objects.filter(
        status=StandardVersion.VersionStatus.APPROVED
    ).count()

    return {
        'generated_at': timezone.now().isoformat(),
        'total_institutions': Institution.objects.count(),
        'public_universities': Institution.objects.filter(
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY
        ).count(),
        'private_universities': Institution.objects.filter(
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY
        ).count(),
        'total_colleges': College.objects.count(),
        'total_programs': programs_qs.count(),
        'programs_admissions_open': programs_open,
        'programs_admissions_reduced': programs_reduced,
        'programs_admissions_suspended': programs_suspended,
        'programs_admissions_revoked': programs_revoked,
        'active_certificates': active_certs_qs.count(),
        'institutional_certificates': active_certs_qs.filter(
            decision__application__program__isnull=True
        ).count(),
        'programmatic_certificates': active_certs_qs.filter(
            decision__application__program__isnull=False
        ).count(),
        'suspended_certificates': suspended_certs_count,
        'revoked_certificates': revoked_certs_count,
        'tier_counts': tier_counts,
        'improvement_cycles_total': cycles_qs.count(),
        'improvement_cycles_decided': cycles_qs.filter(
            current_stage=ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED
        ).count(),
        'improvement_avg_closure_pct': round(float(avg_closure), 1),
        'opening_licensed_total': opening_qs.filter(
            stage=OpeningRequest.Stage.STAGE_6_LICENSED
        ).count(),
        'opening_pending_minister': opening_qs.filter(
            stage__in=[
                OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE,
                OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE,
            ]
        ).count(),
        'standards_pending_minister_activation': pending_standards_count,
        'open_joint_enforcement_orders': JointEnforcementOrder.objects.exclude(
            status__in=[
                JointEnforcementOrder.OrderStatus.EXECUTED,
                JointEnforcementOrder.OrderStatus.LIFTED,
                JointEnforcementOrder.OrderStatus.REJECTED,
            ]
        ).count(),
    }


def _map_opening_license_status_to_program_admissions(opening_req):
    if opening_req.license_status == OpeningRequest.LicenseStatus.REVOKED:
        return AcademicProgram.AdmissionsStatus.REVOKED
    if opening_req.license_status == OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED:
        return AcademicProgram.AdmissionsStatus.SUSPENDED
    return AcademicProgram.AdmissionsStatus.OPEN


def sync_program_admissions_from_opening(opening_req, actor=None):
    """
    Synchronizes seat capacity, unified admissions portal code, and admissions status
    from an OpeningRequest directly onto its created AcademicProgram (or child programs
    of created_college / created_department).
    Returns list of updated AcademicProgram objects.
    """
    target_programs = []
    if opening_req.registered_program_id:
        target_programs = [opening_req.registered_program]
    elif opening_req.registered_department_id:
        target_programs = list(opening_req.registered_department.programs.all())
    elif opening_req.registered_college_id:
        target_programs = list(opening_req.registered_college.programs.all())

    if not target_programs:
        return []

    mapped_status = _map_opening_license_status_to_program_admissions(opening_req)
    now_ts = timezone.now()
    updated = []
    for prog in target_programs:
        if opening_req.approved_seat_capacity:
            prog.approved_seat_capacity = opening_req.approved_seat_capacity
        prog.admissions_status = mapped_status
        if opening_req.admissions_portal_code:
            prog.admissions_portal_code = opening_req.admissions_portal_code
        if opening_req.license_status_reason:
            prog.admissions_status_reason = opening_req.license_status_reason
        prog.admissions_updated_by = actor or opening_req.license_status_updated_by or opening_req.admissions_activated_by
        prog.admissions_updated_at = now_ts
        prog.save(
            update_fields=[
                'approved_seat_capacity',
                'admissions_status',
                'admissions_portal_code',
                'admissions_status_reason',
                'admissions_updated_by',
                'admissions_updated_at',
            ]
        )
        updated.append(prog)
    return updated


def create_enforcement_order_from_caqa_sanction(
    *,
    decision,
    certificate=None,
    cycle=None,
    external_notice=None,
    is_revoke=False,
    decree_ref='',
    reason='',
    actor=None,
    request=None,
):
    """
    CAQA -> Ministry Bidirectional Enforcement:
    Creates a formal JointEnforcementOrder upon Stage 6 certificate suspension or revocation,
    and notifies ALL relevant Ministry stakeholders:
      - MINISTER (to approve & issue ministerial freeze/closure directive)
      - MOHE_ADMISSIONS_DIRECTOR (to prepare Unified Admissions freeze)
      - MOHE_EDUCATIONAL_SECTOR (to follow up private/public institution compliance & bank guarantees)
      - SUPREME_COUNCIL_HE (for strategic sovereign oversight)
    """
    app = decision.application
    inst = app.institution
    prog = app.program
    col = app.college or (prog.college if prog else None)

    action_type = (
        JointEnforcementOrder.ActionType.REVOKE_LICENSE_CLOSURE
        if is_revoke
        else JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS
    )
    prefix = 'JEO-REV' if is_revoke else 'JEO-SUSP'

    with transaction.atomic():
        order = JointEnforcementOrder.objects.create(
            order_number=JointEnforcementOrder.generate_order_number(prefix=prefix),
            direction=JointEnforcementOrder.OrderDirection.CAQA_TO_MINISTRY,
            action_type=action_type,
            status=JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL,
            institution=inst,
            college=col,
            program=prog,
            decision=decision,
            certificate=certificate,
            surveillance_cycle=cycle,
            external_notice=external_notice,
            source_decree_ref=decree_ref or decision.decree_number,
            previous_seat_capacity=prog.approved_seat_capacity if prog else None,
            recommended_seat_capacity=0,
            justification=(
                reason
                or (
                    "قرار مجلس الاعتماد الأكاديمي بسحب وإلغاء شهادة الاعتماد نهائياً إثر الإخفاق في تنفيذ خطة التحسين."
                    if is_revoke
                    else "قرار مجلس الاعتماد الأكاديمي بتعليق وتجميد شهادة الاعتماد إثر عدم الالتزام بخطة التحسين وإغلاق الفجوات."
                )
            ),
            issued_by=actor,
        )

        record_audit_log(
            user=actor,
            action='JOINT_ENFORCEMENT_ORDER_CAQA_TO_MINISTRY',
            target_model='JointEnforcementOrder',
            target_id=order.pk,
            details=(
                f"إصدار أمر تنفيذ مشترك ({order.order_number}) من مجلس الاعتماد إلى وزارة التعليم العالي: "
                f"{order.get_action_type_display()} لـ ({inst.name})."
            ),
            request=request,
        )

        entity_label = f"{prog.name} — {inst.name}" if prog else inst.name
        action_ar = order.get_action_type_display()

        # Notify MOHE_ADMISSIONS_DIRECTOR, MOHE_EDUCATIONAL_SECTOR, and SUPREME_COUNCIL_HE
        # (MINISTER already receives the immediate Stage 6 notice + also sees this order in Minister Hub!)
        for role_code, url_path in [
            (User.Roles.MOHE_ADMISSIONS_DIRECTOR, "/decisions/mohe-hub/"),
            (User.Roles.MOHE_EDUCATIONAL_SECTOR, "/decisions/mohe-hub/"),
            (User.Roles.SUPREME_COUNCIL_HE, "/decisions/mohe-hub/"),
        ]:
            for u in get_active_users_by_roles([role_code]):
                send_notification(
                    user=u,
                    title=f"أمر تنسيق مشترك عاجل من مجلس الاعتماد ({order.order_number}): {action_ar}",
                    message=(
                        f"صدر قرار مجلس الاعتماد الأكاديمي رقم ({order.source_decree_ref}) لـ ({entity_label}) "
                        f"وتم قيد أمر التنفيذ المشترك رقم ({order.order_number}) بانتظار اعتماد وتوجيه معالي الوزير "
                        f"لتنفيذ [{action_ar}] في بوابة التنسيق والقبول الموحد."
                    ),
                    url=url_path,
                )

    return order


def create_admissions_sync_order_on_minister_ack(*, notice, actor=None, notes='', request=None):
    """
    When H.E. Minister acknowledges an AccreditationExternalNotice, automatically
    dispatches an executive referral (JointEnforcementOrder) to MOHE_ADMISSIONS_DIRECTOR
    to update the Unified Admissions Portal accredited lists and seat capacities!
    """
    decision = notice.decision
    app = decision.application
    inst = app.institution
    prog = app.program
    col = app.college or (prog.college if prog else None)

    cert = notice.certificate
    is_sanction = bool(
        cert and (
            cert.is_revoked
            or cert.status in (
                AccreditationCertificate.CertificateStatus.SUSPENDED,
                AccreditationCertificate.CertificateStatus.REVOKED,
            )
        )
    )
    action_type = (
        JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS
        if is_sanction
        else JointEnforcementOrder.ActionType.UPDATE_ACCREDITED_ADMISSIONS
    )

    with transaction.atomic():
        # If there is already a pending CAQA_TO_MINISTRY order for this notice, promote it instead of duplicating!
        existing = JointEnforcementOrder.objects.filter(
            external_notice=notice,
            status=JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL,
        ).first()
        now_ts = timezone.now()
        if existing:
            existing.status = JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS
            existing.minister_directive = notes or "معتمد من معالي الوزير؛ يُحال فوراً للإدارة العامة للقبول والتنسيق للتنفيذ."
            existing.minister_approved_by = actor
            existing.minister_approved_at = now_ts
            existing.save(
                update_fields=[
                    'status',
                    'minister_directive',
                    'minister_approved_by',
                    'minister_approved_at',
                    'updated_at',
                ]
            )
            order = existing
        else:
            order = JointEnforcementOrder.objects.create(
                order_number=JointEnforcementOrder.generate_order_number(prefix='JEO-ADM'),
                direction=JointEnforcementOrder.OrderDirection.CAQA_TO_MINISTRY,
                action_type=action_type,
                status=JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS,
                institution=inst,
                college=col,
                program=prog,
                decision=decision,
                certificate=cert,
                external_notice=notice,
                source_decree_ref=decision.decree_number,
                previous_seat_capacity=prog.approved_seat_capacity if prog else None,
                recommended_seat_capacity=(0 if is_sanction else (prog.approved_seat_capacity if prog else None)),
                justification=notice.memo_subject,
                minister_directive=notes or "توجيه معالي الوزير بالإدراج والتحديث الفوري في بوابة التنسيق والقبول الموحد.",
                issued_by=actor,
                minister_approved_by=actor,
                minister_approved_at=now_ts,
            )

        record_audit_log(
            user=actor,
            action='MINISTER_REFERRED_ADMISSIONS_SYNC_ORDER',
            target_model='JointEnforcementOrder',
            target_id=order.pk,
            details=(
                f"إحالة توجيه معالي الوزير رقم ({order.order_number}) للإدارة العامة للقبول والتنسيق "
                f"لتنفيذ ({order.get_action_type_display()}) لـ ({inst.name})."
            ),
            request=request,
        )

        entity_label = f"{prog.name} — {inst.name}" if prog else inst.name
        for adm_user in get_active_users_by_roles([User.Roles.MOHE_ADMISSIONS_DIRECTOR]):
            send_notification(
                user=adm_user,
                title=f"توجيه وزاري للتنفيذ في التنسيق والقبول ({order.order_number})",
                message=(
                    f"وجّه معالي وزير التعليم العالي بتنفيذ [{order.get_action_type_display()}] "
                    f"لـ ({entity_label}) بناءً على إخطار مجلس الاعتماد ({notice.notice_number}). "
                    f"يرجى تحديث حالة القبول والطاقة الاستيعابية من بوابة القبول والتنسيق."
                ),
                url="/decisions/mohe-hub/",
            )

    return order


def sync_ministry_license_sanction_to_caqa(*, opening_req, new_status, reason='', actor=None, request=None):
    """
    Ministry -> CAQA Reverse Enforcement:
    When H.E. Minister modifies an OpeningRequest final license status:
      1) Syncs AcademicProgram(s) admissions_status & approved_seat_capacity immediately.
      2) If suspended or revoked, creates a MINISTRY_TO_CAQA JointEnforcementOrder
         (`SUSPEND_ACCREDITATION_REVIEW`), flags any active AccreditationCertificates
         or in-progress AccreditationApplications, and alerts CAQA leadership
         (Chairman, SecGen, DG Accreditation, DG Quality).
    """
    from apps.accreditation.models import AccreditationApplication, ApplicationStatus

    updated_programs = sync_program_admissions_from_opening(opening_req, actor=actor)
    if new_status not in (
        OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED,
        OpeningRequest.LicenseStatus.REVOKED,
    ):
        return None, updated_programs

    is_revoke = (new_status == OpeningRequest.LicenseStatus.REVOKED)
    prog = opening_req.registered_program
    col = opening_req.registered_college or opening_req.target_college

    # Locate impacted active certificate or in-progress application if any
    impacted_app_qs = AccreditationApplication.objects.filter(institution=opening_req.institution)
    if prog:
        impacted_app_qs = impacted_app_qs.filter(program=prog)
    elif col:
        impacted_app_qs = impacted_app_qs.filter(college=col)

    active_app = impacted_app_qs.exclude(
        status__in=[ApplicationStatus.REJECTED, ApplicationStatus.DENIED]
    ).order_by('-created_at').first()

    active_cert = None
    if active_app:
        dec = AccreditationDecision.objects.filter(application=active_app).select_related('certificate').first()
        if dec and hasattr(dec, 'certificate'):
            active_cert = dec.certificate

    now_ts = timezone.now()
    with transaction.atomic():
        order = JointEnforcementOrder.objects.create(
            order_number=JointEnforcementOrder.generate_order_number(prefix='JEO-MOHE'),
            direction=JointEnforcementOrder.OrderDirection.MINISTRY_TO_CAQA,
            action_type=JointEnforcementOrder.ActionType.SUSPEND_ACCREDITATION_REVIEW,
            status=JointEnforcementOrder.OrderStatus.PENDING_CAQA_REVIEW,
            institution=opening_req.institution,
            college=col,
            program=prog,
            decision=active_cert.decision if active_cert else None,
            certificate=active_cert,
            opening_request=opening_req,
            source_decree_ref=opening_req.ministerial_license_number or opening_req.request_number,
            previous_seat_capacity=opening_req.approved_seat_capacity,
            recommended_seat_capacity=0,
            justification=(
                f"قرار معالي وزير التعليم العالي بتحديث حالة الترخيص إلى "
                f"[{opening_req.get_license_status_display()}] للكيان ({opening_req.proposed_name}). "
                f"السبب الوزاري: {reason}"
            ),
            minister_directive=reason,
            issued_by=actor,
            minister_approved_by=actor,
            minister_approved_at=now_ts,
        )

        record_audit_log(
            user=actor,
            action='JOINT_ENFORCEMENT_ORDER_MINISTRY_TO_CAQA',
            target_model='JointEnforcementOrder',
            target_id=order.pk,
            details=(
                f"إصدار تنبيه وتوجيه عكسي ({order.order_number}) من وزارة التعليم العالي إلى مجلس الاعتماد "
                f"إثر {'سحب ترخيص' if is_revoke else 'إيقاف قبول'} ({opening_req.proposed_name})."
            ),
            request=request,
        )

        # Notify CAQA Leadership & Directorates (Chairman, SecGen, DG Accreditation, DG Quality)
        caqa_recipients = get_active_users_by_roles([
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
            User.Roles.DG_ACCREDITATION,
            User.Roles.DG_QUALITY,
        ])
        for u in caqa_recipients:
            send_notification(
                user=u,
                title=f"تنبيه عاجل من وزارة التعليم العالي ({order.order_number}): مراجعة اعتماد «{opening_req.proposed_name}»",
                message=(
                    f"أصدر معالي وزير التعليم العالي قراراً بـ [{opening_req.get_license_status_display()}] "
                    f"لـ ({opening_req.proposed_name} — {opening_req.institution.name}). "
                    f"يرجى اتخاذ ما يلزم نحو مراجعة أو تعليق ملفات/شهادات الاعتماد المرتبطة."
                ),
                url="/decisions/chairman-hub/?section=4",
            )

    return order, updated_programs


def execute_enforcement_order_admissions(
    *,
    order,
    actor,
    new_admissions_status=None,
    new_seat_capacity=None,
    portal_code='',
    execution_notes='',
    request=None,
):
    """
    Executes a JointEnforcementOrder on target AcademicProgram(s) (by MOHE_ADMISSIONS_DIRECTOR
    or MINISTER), updates seat capacity / admissions status / portal code, marks the order EXECUTED
    (or LIFTED if LIFT_RESTRICTIONS), records AuditLog + SovereignTransaction, and notifies
    Minister, CAQA Chairman, SecGen, and University leadership.
    """
    if order.program_id:
        programs = [order.program]
    elif order.college_id:
        programs = list(order.college.programs.all())
    else:
        programs = list(AcademicProgram.objects.filter(college__institution=order.institution))

    if not new_admissions_status:
        action_to_status = {
            JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS: AcademicProgram.AdmissionsStatus.SUSPENDED,
            JointEnforcementOrder.ActionType.REDUCE_CAPACITY: AcademicProgram.AdmissionsStatus.REDUCED,
            JointEnforcementOrder.ActionType.REVOKE_LICENSE_CLOSURE: AcademicProgram.AdmissionsStatus.REVOKED,
            JointEnforcementOrder.ActionType.UPDATE_ACCREDITED_ADMISSIONS: AcademicProgram.AdmissionsStatus.OPEN,
            JointEnforcementOrder.ActionType.LIFT_RESTRICTIONS: AcademicProgram.AdmissionsStatus.OPEN,
        }
        new_admissions_status = action_to_status.get(
            order.action_type,
            AcademicProgram.AdmissionsStatus.OPEN,
        )

    now_ts = timezone.now()
    with transaction.atomic():
        for prog in programs:
            prog.admissions_status = new_admissions_status
            if new_seat_capacity is not None:
                prog.approved_seat_capacity = new_seat_capacity
            elif order.recommended_seat_capacity is not None and order.action_type in (
                JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS,
                JointEnforcementOrder.ActionType.REDUCE_CAPACITY,
                JointEnforcementOrder.ActionType.REVOKE_LICENSE_CLOSURE,
            ):
                prog.approved_seat_capacity = order.recommended_seat_capacity
            if portal_code:
                prog.admissions_portal_code = portal_code
            prog.admissions_status_reason = (
                execution_notes
                or order.minister_directive
                or order.justification
            )
            prog.admissions_updated_by = actor
            prog.admissions_updated_at = now_ts
            prog.save(
                update_fields=[
                    'admissions_status',
                    'approved_seat_capacity',
                    'admissions_portal_code',
                    'admissions_status_reason',
                    'admissions_updated_by',
                    'admissions_updated_at',
                ]
            )

        # Also keep linked OpeningRequest in sync if present
        if order.opening_request_id:
            oreq = order.opening_request
            if new_admissions_status == AcademicProgram.AdmissionsStatus.SUSPENDED:
                oreq.license_status = OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED
                oreq.admissions_activated = False
            elif new_admissions_status == AcademicProgram.AdmissionsStatus.REVOKED:
                oreq.license_status = OpeningRequest.LicenseStatus.REVOKED
                oreq.admissions_activated = False
            elif new_admissions_status in (
                AcademicProgram.AdmissionsStatus.OPEN,
                AcademicProgram.AdmissionsStatus.REDUCED,
            ):
                oreq.license_status = OpeningRequest.LicenseStatus.ACTIVE
                oreq.admissions_activated = True
            if new_seat_capacity is not None:
                oreq.approved_seat_capacity = new_seat_capacity
            if portal_code:
                oreq.admissions_portal_code = portal_code
            oreq.save(
                update_fields=[
                    'license_status',
                    'admissions_activated',
                    'approved_seat_capacity',
                    'admissions_portal_code',
                    'updated_at',
                ]
            )

        order.status = (
            JointEnforcementOrder.OrderStatus.LIFTED
            if order.action_type == JointEnforcementOrder.ActionType.LIFT_RESTRICTIONS
            else JointEnforcementOrder.OrderStatus.EXECUTED
        )
        if new_seat_capacity is not None:
            order.recommended_seat_capacity = new_seat_capacity
        order.execution_notes = execution_notes or f"تم التنفيذ الفعلي في بوابة القبول والتنسيق ({len(programs)} برنامج)."
        order.executed_by = actor
        order.executed_at = now_ts
        order.save()

        SovereignTransaction.objects.get_or_create(
            reference_number=f"SOV-EXEC-{order.order_number}",
            defaults={
                'transaction_type': SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                'sender': actor,
                'sending_authority': 'الإدارة العامة للقبول والتسجيل والتنسيق الموحد — وزارة التعليم العالي',
                'receiving_authority': f"مجلس الاعتماد الأكاديمي + جامعة {order.institution.name}",
                'subject': f"تنفيذ الأمر المشترك ({order.order_number}): {order.get_action_type_display()}",
                'description': order.execution_notes,
                'status': SovereignTransaction.TransactionStatus.APPROVED,
            },
        )

        record_audit_log(
            user=actor,
            action='JOINT_ENFORCEMENT_ORDER_EXECUTED',
            target_model='JointEnforcementOrder',
            target_id=order.pk,
            details=(
                f"تنفيذ أمر التنسيق المشترك ({order.order_number}) وتحديث ({len(programs)}) برنامج إلى حالة "
                f"({new_admissions_status})."
            ),
            request=request,
        )

        recipients = _dedupe_users(
            get_active_users_by_roles([
                User.Roles.MINISTER,
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_SECRETARY_GENERAL,
            ])
            + get_institution_leadership_users(order.institution)
        )
        for u in recipients:
            send_notification(
                user=u,
                title=f"تم تنفيذ الأمر المشترك ({order.order_number}) في القبول والتنسيق",
                message=(
                    f"نفّذت الإدارة العامة للقبول والتنسيق الأمر المشترك رقم ({order.order_number}) "
                    f"لـ ({order.institution.name}): {order.execution_notes}"
                ),
                url="/decisions/mohe-hub/",
            )

    return order, programs
