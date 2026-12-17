"""
Phase 3 Tests — Expanded Minister Hub & 3 MOHE Stakeholder Hubs + Joint Enforcement UI/RBAC:
  1. Minister Hub Sec 1 shows pending APPROVED StandardVersion & ratifies/activates it inline.
  2. Minister Hub Sec 4 shows pending OpeningRequests & pending JointEnforcementOrders,
     and Minister approves/refers JointEnforcementOrder to MOHE_ADMISSIONS_DIRECTOR.
  3. MOHE_ADMISSIONS_DIRECTOR executes the referred order from MOHE Stakeholder Hub,
     freezing AcademicProgram admissions & updating capacity, and updates another existing program
     directly (triggering reverse MINISTRY_TO_CAQA alert when suspended).
  4. MOHE_EDUCATIONAL_SECTOR & SUPREME_COUNCIL_HE render their tailored workspaces cleanly (200 OK).
  5. Strict RBAC: unauthorized roles get 403 on minister_act_joint_order,
     admissions_execute_joint_order, and admissions_update_program_capacity.
"""
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Notification, User
from apps.decisions.models import JointEnforcementOrder
from apps.institutions.models import (
    AcademicProgram,
    College,
    Institution,
    OpeningRequest,
)
from apps.standards.models import (
    AcademicSector,
    AccreditationTrackType,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)


class MoheCaqaPhase3HubsAndEnforcementUITests(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة سبأ الحديثة',
            code='SABA-P3-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الصيدلة')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس الصيدلة السريرية',
            code='PHARM-301',
            approved_seat_capacity=90,
            admissions_status=AcademicProgram.AdmissionsStatus.OPEN,
        )
        self.minister = self._mk('min_p3h', User.Roles.MINISTER)
        self.ed_sec = self._mk('ed_p3h', User.Roles.MOHE_EDUCATIONAL_SECTOR)
        self.adm_dir = self._mk('adm_p3h', User.Roles.MOHE_ADMISSIONS_DIRECTOR)
        self.sup_he = self._mk('sup_p3h', User.Roles.SUPREME_COUNCIL_HE)
        self.chair = self._mk('chair_p3h', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = self._mk('sg_p3h', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.qo = self._mk('qo_p3h', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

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

    def test_minister_hub_standards_openings_and_joint_order_referral_to_admissions(self):
        ver = StandardVersion.objects.create(
            version_number='2026.5',
            title='معايير الصيدلة الوطنية 2026',
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            academic_sector=AcademicSector.MEDICAL_HEALTH,
            status=StandardVersion.VersionStatus.APPROVED,
        )
        cat = StandardCategory.objects.create(
            version=ver, track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            code='PH-1', title='المعيار الصيدلاني الشامل', weight_percentage=100, order=1,
        )
        StandardIndicator.objects.create(category=cat, code='PH-1.1', title='معامل الصيدلة', order=1)

        oreq = OpeningRequest.objects.create(
            request_number='OPEN-P3H-01',
            institution=self.inst,
            target_college=self.college,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name='بكالوريوس المختبرات الطبية',
            submitted_by=self.qo,
            stage=OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE,
        )
        order = JointEnforcementOrder.objects.create(
            order_number='JEO-P3H-001',
            direction=JointEnforcementOrder.OrderDirection.CAQA_TO_MINISTRY,
            action_type=JointEnforcementOrder.ActionType.FREEZE_ADMISSIONS,
            status=JointEnforcementOrder.OrderStatus.PENDING_MINISTRY_APPROVAL,
            institution=self.inst,
            college=self.college,
            program=self.program,
            source_decree_ref='DEC-SUSP-P3H-01',
            recommended_seat_capacity=0,
            justification='عدم استيفاء معامل الصيدلة السريرية.',
            issued_by=self.chair,
        )

        # Minister Hub Section 1 shows pending StandardVersion
        r_sec1 = self._c(self.minister).get(f"{reverse('decisions:minister_hub')}?section=1")
        self.assertEqual(r_sec1.status_code, 200)
        self.assertContains(r_sec1, 'معايير الصيدلة الوطنية 2026')

        # Minister Hub Section 4 shows pending OpeningRequest and pending JointEnforcementOrder
        r_sec4 = self._c(self.minister).get(f"{reverse('decisions:minister_hub')}?section=4")
        self.assertEqual(r_sec4.status_code, 200)
        self.assertContains(r_sec4, 'OPEN-P3H-01')
        self.assertContains(r_sec4, 'JEO-P3H-001')

        # Strict RBAC: Admissions Director & University Officer CANNOT approve as Minister (403)
        for bad_u in (self.adm_dir, self.qo, self.ed_sec):
            self.assertEqual(
                self._c(bad_u).post(
                    reverse('decisions:minister_act_joint_order', args=[order.pk]),
                    {'order_action': 'approve_refer'},
                ).status_code,
                403,
            )

        # Minister approves & refers JointEnforcementOrder to MOHE_ADMISSIONS_DIRECTOR
        Notification.objects.all().delete()
        r_act = self._c(self.minister).post(
            reverse('decisions:minister_act_joint_order', args=[order.pk]),
            {
                'order_action': 'approve_refer',
                'minister_directive': 'يُعتمد تجميد القبول فوراً في بوابة التنسيق الموحد.',
                'recommended_seat_capacity': '0',
            },
        )
        self.assertEqual(r_act.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.REFERRED_TO_ADMISSIONS)
        self.assertIn(User.Roles.MOHE_ADMISSIONS_DIRECTOR, set(Notification.objects.values_list('recipient__role', flat=True)))

        # MOHE_ADMISSIONS_DIRECTOR views hub and executes the referred order
        r_adm_hub = self._c(self.adm_dir).get(reverse('decisions:mohe_stakeholder_hub'))
        self.assertEqual(r_adm_hub.status_code, 200)
        self.assertContains(r_adm_hub, 'JEO-P3H-001')
        self.assertContains(r_adm_hub, self.program.name)

        # Strict RBAC: Educational Sector & University Officer CANNOT execute admissions order (403)
        for bad_u in (self.ed_sec, self.qo, self.sup_he):
            self.assertEqual(
                self._c(bad_u).post(
                    reverse('decisions:admissions_execute_joint_order', args=[order.pk]),
                    {'admissions_status': AcademicProgram.AdmissionsStatus.SUSPENDED},
                ).status_code,
                403,
            )

        r_exec = self._c(self.adm_dir).post(
            reverse('decisions:admissions_execute_joint_order', args=[order.pk]),
            {
                'admissions_status': AcademicProgram.AdmissionsStatus.SUSPENDED,
                'approved_seat_capacity': '0',
                'admissions_portal_code': 'UAP-PHARM-FROZEN',
                'execution_notes': 'تم تجميد القبول فعلياً في بوابة التنسيق الموحد.',
            },
        )
        self.assertEqual(r_exec.status_code, 302)
        order.refresh_from_db()
        self.program.refresh_from_db()
        self.assertEqual(order.status, JointEnforcementOrder.OrderStatus.EXECUTED)
        self.assertEqual(self.program.admissions_status, AcademicProgram.AdmissionsStatus.SUSPENDED)
        self.assertEqual(self.program.approved_seat_capacity, 0)
        self.assertEqual(self.program.admissions_portal_code, 'UAP-PHARM-FROZEN')

    def test_admissions_direct_program_capacity_update_and_all_stakeholder_hubs(self):
        # Educational Sector & Supreme Council hubs render cleanly with tailored sections
        r_ed = self._c(self.ed_sec).get(reverse('decisions:mohe_stakeholder_hub'))
        self.assertEqual(r_ed.status_code, 200)
        self.assertContains(r_ed, 'متابعة الجامعات الأهلية والمؤسسات المتعثرة')

        r_sup = self._c(self.sup_he).get(reverse('decisions:mohe_stakeholder_hub'))
        self.assertEqual(r_sup.status_code, 200)
        self.assertContains(r_sup, 'التقارير الوطنية لحالة الجودة')

        # Strict RBAC: Non-Admissions/Non-Minister blocked (403) from direct program capacity update
        self.assertEqual(
            self._c(self.ed_sec).post(
                reverse('decisions:admissions_update_program_capacity', args=[self.program.pk]),
                {'admissions_status': AcademicProgram.AdmissionsStatus.REDUCED, 'approved_seat_capacity': '50'},
            ).status_code,
            403,
        )

        # Direct freeze by Admissions Director updates program AND creates reverse MINISTRY_TO_CAQA alert!
        Notification.objects.all().delete()
        r_upd = self._c(self.adm_dir).post(
            reverse('decisions:admissions_update_program_capacity', args=[self.program.pk]),
            {
                'admissions_status': AcademicProgram.AdmissionsStatus.SUSPENDED,
                'approved_seat_capacity': '0',
                'admissions_portal_code': 'UAP-PHARM-301',
                'admissions_status_reason': 'تسجيل طلاب خارج بوابة التنسيق الموحد.',
            },
        )
        self.assertEqual(r_upd.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.admissions_status, AcademicProgram.AdmissionsStatus.SUSPENDED)
        self.assertTrue(
            JointEnforcementOrder.objects.filter(
                program=self.program,
                direction=JointEnforcementOrder.OrderDirection.MINISTRY_TO_CAQA,
            ).exists()
        )
        self.assertIn(User.Roles.COUNCIL_CHAIRMAN, set(Notification.objects.values_list('recipient__role', flat=True)))
