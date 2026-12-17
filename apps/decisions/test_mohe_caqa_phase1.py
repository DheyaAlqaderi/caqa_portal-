"""
Phase 1 Tests — MoHESR <-> CAQA Interoperability Models & Central Sync Engine:
  1. AcademicProgram admissions_status, approved_seat_capacity, admissions_portal_code,
     is_admissions_blocked, and has_valid_final_license.
  2. JointEnforcementOrder bidirectional lifecycle:
       - CAQA -> Ministry sanction order + notifications to Admissions, Ed Sector, Supreme Council
       - Execution by MOHE_ADMISSIONS_DIRECTOR updating AcademicProgram & OpeningRequest
       - Ministry -> CAQA reverse license sanction sync + notifications to CAQA leadership
  3. NationalQualityStatusReport (Article 41) & compute_national_quality_snapshot() accuracy.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    CouncilMeeting,
    JointEnforcementOrder,
    NationalQualityStatusReport,
)
from apps.decisions.mohe_caqa_sync import (
    compute_national_quality_snapshot,
    create_enforcement_order_from_caqa_sanction,
    execute_enforcement_order_admissions,
    sync_ministry_license_sanction_to_caqa,
)
from apps.institutions.models import (
    AcademicProgram,
    College,
    HigherEducationLicense,
    Institution,
    OpeningRequest,
)


class MoheCaqaPhase1ModelsAndSyncTests(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة عدن الحديثة',
            code='ADEN-MOD-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='عدن',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الطب والعلوم الصحية')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس الطب البشري',
            code='MED-101',
            approved_seat_capacity=120,
            admissions_status=AcademicProgram.AdmissionsStatus.OPEN,
            admissions_portal_code='OAS-ADEN-MED-01',
        )
        self.minister = self._mk('min_p1', User.Roles.MINISTER)
        self.ed_sec = self._mk('ed_p1', User.Roles.MOHE_EDUCATIONAL_SECTOR)
        self.adm_dir = self._mk('adm_p1', User.Roles.MOHE_ADMISSIONS_DIRECTOR)
        self.sup_he = self._mk('sup_p1', User.Roles.SUPREME_COUNCIL_HE)
        self.chair = self._mk('chair_p1', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = self._mk('sg_p1', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.dg_acc = self._mk('dgacc_p1', User.Roles.DG_ACCREDITATION)
        self.dg_qual = self._mk('dgqual_p1', User.Roles.DG_QUALITY)
        self.uni_pres = self._mk('pres_p1', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)

    def _mk(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_academic_program_admissions_and_license_properties(self):
        self.assertFalse(self.program.is_admissions_blocked)
        self.assertFalse(self.program.has_valid_final_license)

        init_lic = HigherEducationLicense.objects.create(
            license_number='LIC-INIT-P1-01',
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            entity_name=self.program.name,
            institution=self.inst,
            college=self.college,
            program=self.program,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        self.program.linked_license = init_lic
        self.program.save(update_fields=['linked_license'])
        # Initial license does NOT satisfy valid final license requirement!
        self.assertFalse(self.program.has_valid_final_license)

        final_lic = HigherEducationLicense.objects.create(
            license_number='LIC-FINAL-P1-01',
            license_type=HigherEducationLicense.LicenseType.FINAL,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            entity_name=self.program.name,
            institution=self.inst,
            college=self.college,
            program=self.program,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        self.program.linked_license = final_lic
        self.program.save(update_fields=['linked_license'])
        self.assertTrue(self.program.has_valid_final_license)

        self.program.admissions_status = AcademicProgram.AdmissionsStatus.SUSPENDED
        self.program.save(update_fields=['admissions_status'])
        self.assertTrue(self.program.is_admissions_blocked)

    def test_bidirectional_joint_enforcement_order_and_admissions_execution(self):
        app = AccreditationApplication.objects.create(
            application_number='CAQA-SYNC-P1-01',
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_pres,
            status=ApplicationStatus.CONDITIONAL_ACCREDITATION,
        )
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-SYNC-P1-01',
            meeting_date=date.today(),
            chairperson_user=self.chair,
        )
        decision = AccreditationDecision.objects.create(
            application=app,
            meeting=meeting,
            decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            accreditation_tier=AccreditationTier.BRONZE,
            decree_number='DEC-SYNC-P1-01',
            decision_date=date.today(),
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=365),
            legal_justifications='مبررات الاعتماد المشروط.',
        )
        cert = AccreditationCertificate.objects.create(
            decision=decision,
            national_registry_code='CAQA-REG-P1-01',
            issue_date=date.today(),
            status=AccreditationCertificate.CertificateStatus.SUSPENDED,
            is_revoked=True,
        )

        # 1) CAQA -> Ministry sanction order
        Notification.objects.all().delete()
        order = create_enforcement_order_from_caqa_sanction(
            decision=decision,
            certificate=cert,
            is_revoke=False,
            decree_ref='DEC-SUSP-P1-99',
            reason='عدم استكمال المستشفى التعليمي خلال المهلة المحددة.',
            actor=self.chair,
        )
        self.assertEqual(order.direction, JointEnforcementOrder.OrderDirection.CAQA_TO_MINISTRY)
        self.assertEqual(order.action_type, JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS)
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL)
        notified_roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertIn(User.Roles.MOHE_ADMISSIONS_DIRECTOR, notified_roles)
        self.assertIn(User.Roles.MOHE_EDUCATIONAL_SECTOR, notified_roles)
        self.assertIn(User.Roles.SUPREME_COUNCIL_HE, notified_roles)

        # 2) MOHE_ADMISSIONS_DIRECTOR executes order -> freezes program admissions & sets seat capacity to 0
        Notification.objects.all().delete()
        order, progs = execute_enforcement_order_admissions(
            order=order,
            actor=self.adm_dir,
            new_admissions_status=AcademicProgram.AdmissionsStatus.SUSPENDED,
            new_seat_capacity=0,
            portal_code='OAS-ADEN-MED-01-FROZEN',
            execution_notes='تم تجميد القبول في بوابة التنسيق الموحد تنفيذاً للأمر المشترك.',
        )
        self.assertEqual(len(progs), 1)
        self.program.refresh_from_db()
        self.assertEqual(self.program.admissions_status, AcademicProgram.AdmissionsStatus.SUSPENDED)
        self.assertEqual(self.program.approved_seat_capacity, 0)
        self.assertEqual(self.program.admissions_portal_code, 'OAS-ADEN-MED-01-FROZEN')
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.EXECUTED)
        exec_roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertTrue({User.Roles.MINISTER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.UNIVERSITY_PRESIDENT}.issubset(exec_roles))

        # 3) Ministry -> CAQA reverse license revocation sync
        oreq = OpeningRequest.objects.create(
            request_number='OPEN-SYNC-P1-01',
            institution=self.inst,
            target_college=self.college,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name=self.program.name,
            submitted_by=self.uni_pres,
            stage=OpeningRequest.Stage.STAGE_6_LICENSED,
            license_status=OpeningRequest.LicenseStatus.REVOKED,
            approved_seat_capacity=0,
            registered_program=self.program,
            ministerial_license_number='MIN-LIC-P1-01',
            license_status_reason='سحب الترخيص لمخالفة الطاقة الاستيعابية.',
        )
        Notification.objects.all().delete()
        rev_order, synced_progs = sync_ministry_license_sanction_to_caqa(
            opening_req=oreq,
            new_status=OpeningRequest.LicenseStatus.REVOKED,
            reason='سحب الترخيص لمخالفة الطاقة الاستيعابية.',
            actor=self.minister,
        )
        self.assertIsNotNone(rev_order)
        self.assertEqual(rev_order.direction, JointEnforcementOrder.OrderDirection.MINISTRY_TO_CAQA)
        self.assertEqual(rev_order.action_type, JointEnforcementOrder.ActionType.SUSPEND_ACCREDITATION_REVIEW)
        self.program.refresh_from_db()
        self.assertEqual(self.program.admissions_status, AcademicProgram.AdmissionsStatus.REVOKED)
        caqa_notified = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertTrue(
            {User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.DG_ACCREDITATION, User.Roles.DG_QUALITY}.issubset(caqa_notified)
        )

    def test_national_quality_snapshot_and_article41_report_model(self):
        snap = compute_national_quality_snapshot()
        self.assertEqual(snap['total_institutions'], 1)
        self.assertEqual(snap['total_programs'], 1)
        self.assertEqual(snap['programs_admissions_open'], 1)
        self.assertIn(AccreditationTier.GOLD, snap['tier_counts'])

        rep = NationalQualityStatusReport.objects.create(
            report_number=NationalQualityStatusReport.generate_report_number(),
            title='التقرير الوطني السنوي لحالة جودة التعليم العالي 2025/2026',
            academic_year='2025/2026',
            period_type=NationalQualityStatusReport.PeriodType.ANNUAL,
            executive_summary='ملخص حالة الجودة الوطنية.',
            metrics_snapshot=snap,
            prepared_by=self.chair,
        )
        self.assertTrue(rep.report_number.startswith('NQR-'))
        self.assertEqual(rep.metrics_snapshot['total_institutions'], 1)
