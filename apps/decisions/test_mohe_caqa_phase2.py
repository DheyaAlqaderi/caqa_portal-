"""
Phase 2 Tests — Bidirectional Enforcement Wiring, Exclusive Ministerial Standards Activation,
and Program Admissions/Final-License Eligibility Gates:
  1. Stage 6 Certificate Suspension/Revocation automatically generates JointEnforcementOrder
     (CAQA -> Ministry) and notifies MOHE_ADMISSIONS_DIRECTOR, MOHE_EDUCATIONAL_SECTOR, & SUPREME_COUNCIL_HE.
  2. Minister Acknowledging an Accreditation External Notice automatically creates/refers
     an admissions sync order (REFERRED_TO_ADMISSIONS) to MOHE_ADMISSIONS_DIRECTOR.
  3. Minister suspending/revoking an OpeningRequest final license automatically updates
     AcademicProgram.admissions_status, generates reverse MINISTRY_TO_CAQA JointEnforcementOrder,
     and alerts CAQA Leadership (Chairman, SecGen, DG Accreditation, DG Quality).
  4. Standards Activation Gate: COUNCIL_CHAIRMAN gets 403 on `activate`; ONLY MINISTER / ADMIN can activate!
  5. Accreditation Eligibility Gate: application_create blocks programs whose admissions_status is
     SUSPENDED or REVOKED, or whose linked/vault license is INITIAL/non-ACTIVE!
"""
from datetime import date, timedelta

from django.test import Client, TestCase
from django.urls import reverse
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
    AccreditationExternalNotice,
    CouncilBallot,
    CouncilMeeting,
    JointEnforcementOrder,
)
from apps.institutions.models import (
    AcademicProgram,
    College,
    HigherEducationLicense,
    Institution,
    OpeningRequest,
)
from apps.standards.models import (
    AcademicSector,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)
from apps.surveillance.models import ImprovementSurveillanceCycle


class MoheCaqaPhase2WiringAndGatesTests(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة تعز الأهلية',
            code='TAIZ-P2-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='تعز',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الهندسة وتقنية المعلومات')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس هندسة البرمجيات',
            code='SE-201',
            academic_sector=AcademicSector.ENGINEERING_TECH,
            approved_seat_capacity=100,
            admissions_status=AcademicProgram.AdmissionsStatus.OPEN,
        )
        self.minister = self._mk('min_p2', User.Roles.MINISTER)
        self.ed_sec = self._mk('ed_p2', User.Roles.MOHE_EDUCATIONAL_SECTOR)
        self.adm_dir = self._mk('adm_p2', User.Roles.MOHE_ADMISSIONS_DIRECTOR)
        self.sup_he = self._mk('sup_p2', User.Roles.SUPREME_COUNCIL_HE)
        self.chair = self._mk('chair_p2', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = self._mk('sg_p2', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.dg_acc = self._mk('dgacc_p2', User.Roles.DG_ACCREDITATION)
        self.dg_qual = self._mk('dgqual_p2', User.Roles.DG_QUALITY)
        self.qo = self._mk('qo_p2', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_stage6_suspension_and_minister_ack_auto_create_joint_orders(self):
        app = AccreditationApplication.objects.create(
            application_number='CAQA-P2-SYNC-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.qo,
            status=ApplicationStatus.CONDITIONAL_ACCREDITATION,
        )
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-P2-SYNC-01',
            meeting_date=date.today(),
            chairperson_user=self.chair,
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        ballot = CouncilBallot.objects.create(
            meeting=meeting,
            application=app,
            title='تصويت تعليق',
            status=CouncilBallot.BallotStatus.CLOSED,
            votes_approve_count=3,
            majority_achieved=True,
            final_result='APPROVED',
        )
        decision = AccreditationDecision.objects.create(
            application=app,
            meeting=meeting,
            decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            decree_number='DEC-P2-SYNC-01',
            decision_date=date.today(),
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=365),
            legal_justifications='مبررات.',
        )
        cert = AccreditationCertificate.objects.create(
            decision=decision,
            national_registry_code='CAQA-REG-P2-01',
            issue_date=date.today(),
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
        )
        cycle = ImprovementSurveillanceCycle.objects.create(
            cycle_number='IMP-P2-001',
            decision=decision,
            plan_due_date=date.today() + timedelta(days=30),
            current_stage=ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING,
            docketed_meeting=meeting,
            docketed_ballot=ballot,
        )

        # 1) Stage 6 Suspension -> Auto-creates JointEnforcementOrder + notifies Admissions/EdSector/SupremeCouncil
        Notification.objects.all().delete()
        r = self._c(self.chair).post(
            reverse('surveillance:cycle_final_decision', args=[cycle.pk]),
            {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.SUSPEND_CERTIFICATE,
                'final_decree_number': 'DEC-SUSP-P2-77',
                'final_decision_notes': 'عدم إغلاق فجوة المعامل.',
            },
        )
        self.assertEqual(r.status_code, 302)
        order = JointEnforcementOrder.objects.get(surveillance_cycle=cycle)
        self.assertEqual(order.direction, JointEnforcementOrder.OrderDirection.CAQA_TO_MINISTRY)
        self.assertEqual(order.action_type, JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS)
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL)
        roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertTrue(
            {User.Roles.MINISTER, User.Roles.MOHE_ADMISSIONS_DIRECTOR, User.Roles.MOHE_EDUCATIONAL_SECTOR, User.Roles.SUPREME_COUNCIL_HE}.issubset(roles)
        )

        # 2) Minister acknowledges external notice -> Auto-promotes order to REFERRED_TO_ADMISSIONS & notifies Admissions Director
        notice = AccreditationExternalNotice.objects.get(decision=decision)
        Notification.objects.all().delete()
        r_ack = self._c(self.minister).post(
            reverse('decisions:minister_acknowledge_notice', args=[notice.pk]),
            {'ministry_acknowledgment_notes': 'يُعتمد ويُحال لإدارة القبول لتجميد القبول فوراً.'},
        )
        self.assertEqual(r_ack.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS)
        self.assertEqual(order.minister_approved_by_id, self.minister.pk)
        ack_roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertIn(User.Roles.MOHE_ADMISSIONS_DIRECTOR, ack_roles)

    def test_ministry_license_suspension_syncs_program_and_alerts_caqa(self):
        oreq = OpeningRequest.objects.create(
            request_number='OPEN-P2-REV-01',
            institution=self.inst,
            target_college=self.college,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name=self.program.name,
            submitted_by=self.qo,
            stage=OpeningRequest.Stage.STAGE_6_LICENSED,
            license_status=OpeningRequest.LicenseStatus.ACTIVE,
            approved_seat_capacity=100,
            registered_program=self.program,
            ministerial_license_number='MIN-LIC-P2-99',
        )
        Notification.objects.all().delete()
        r = self._c(self.minister).post(
            reverse('institutions:opening_manage_license', args=[oreq.pk]),
            {
                'license_status': OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED,
                'approved_seat_capacity': '0',
                'license_status_reason': 'تجاوز الطاقة الاستيعابية المقررة دون موافقة.',
            },
        )
        self.assertEqual(r.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.admissions_status, AcademicProgram.AdmissionsStatus.SUSPENDED)
        self.assertTrue(self.program.is_admissions_blocked)

        rev_order = JointEnforcementOrder.objects.get(
            opening_request=oreq,
            direction=JointEnforcementOrder.OrderDirection.MINISTRY_TO_CAQA,
        )
        self.assertEqual(rev_order.action_type, JointEnforcementOrder.ActionType.SUSPEND_ACCREDITATION_REVIEW)
        roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertTrue(
            {User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.DG_ACCREDITATION, User.Roles.DG_QUALITY}.issubset(roles)
        )

    def test_standards_activation_is_exclusive_to_minister_not_chairman(self):
        ver = StandardVersion.objects.create(
            version_number='2026.9',
            title='معايير البرامج الهندسية الوطنية 2026',
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            status=StandardVersion.VersionStatus.APPROVED,
        )
        cat = StandardCategory.objects.create(
            version=ver,
            track=AccreditationTrackType.PROGRAMMATIC,
            code='ENG-1',
            title='المعيار الشامل',
            weight_percentage=100,
            order=1,
        )
        StandardIndicator.objects.create(category=cat, code='ENG-1.1', title='مؤشر 1', order=1)

        # Council Chairman CANNOT bypass Ministerial Ratification (403 Forbidden!)
        r_chair = self._c(self.chair).post(
            reverse('standards:version_transition', args=[ver.pk]),
            {'action': 'activate', 'adoption_decree': 'قرار-غير-مصرح'},
        )
        self.assertEqual(r_chair.status_code, 403)
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.APPROVED)

        # H.E. Minister CAN ratify & activate!
        r_min = self._c(self.minister).post(
            reverse('standards:version_transition', args=[ver.pk]),
            {'action': 'activate', 'adoption_decree': 'قرار وزاري رقم 55 لسنة 2026', 'from_hub': 'minister'},
        )
        self.assertEqual(r_min.status_code, 302)
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.ACTIVE)
        self.assertEqual(ver.adoption_decree, 'قرار وزاري رقم 55 لسنة 2026')

    def test_accreditation_application_blocks_suspended_or_initial_licensed_program(self):
        # Case 1: Program with SUSPENDED admissions cannot apply for programmatic accreditation
        self.program.admissions_status = AcademicProgram.AdmissionsStatus.SUSPENDED
        self.program.save(update_fields=['admissions_status'])
        r_blk = self._c(self.qo).post(
            reverse('accreditation:application_create'),
            {
                'track': AccreditationTrackType.PROGRAMMATIC,
                'program': str(self.program.pk),
                'academic_year': '2025/2026',
                'save_draft': '1',
            },
        )
        self.assertEqual(r_blk.status_code, 302)
        self.assertEqual(AccreditationApplication.objects.filter(program=self.program).count(), 0)

        # Case 2: Re-open admissions, attach an INITIAL license only -> STILL BLOCKED!
        self.program.admissions_status = AcademicProgram.AdmissionsStatus.OPEN
        init_lic = HigherEducationLicense.objects.create(
            license_number='LIC-INIT-P2-01',
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            entity_name=self.program.name,
            institution=self.inst,
            college=self.college,
            program=self.program,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        self.program.linked_license = init_lic
        self.program.save(update_fields=['admissions_status', 'linked_license'])
        r_init = self._c(self.qo).post(
            reverse('accreditation:application_create'),
            {
                'track': AccreditationTrackType.PROGRAMMATIC,
                'program': str(self.program.pk),
                'academic_year': '2025/2026',
                'save_draft': '1',
            },
        )
        self.assertEqual(r_init.status_code, 302)
        self.assertEqual(AccreditationApplication.objects.filter(program=self.program).count(), 0)

        # Case 3: Upgrade to ACTIVE FINAL license -> ALLOWED and auto-links license!
        final_lic = HigherEducationLicense.objects.create(
            license_number='LIC-FINAL-P2-01',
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
        r_ok = self._c(self.qo).post(
            reverse('accreditation:application_create'),
            {
                'track': AccreditationTrackType.PROGRAMMATIC,
                'program': str(self.program.pk),
                'academic_year': '2025/2026',
                'save_draft': '1',
            },
        )
        self.assertEqual(r_ok.status_code, 302)
        created_app = AccreditationApplication.objects.get(program=self.program)
        self.assertEqual(created_app.linked_license_id, final_lic.pk)
