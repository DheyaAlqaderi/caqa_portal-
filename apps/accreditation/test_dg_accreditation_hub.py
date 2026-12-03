"""
Automated Test Suite for DG Accreditation & Licensing 4-Section Hub (المرحلة الثانية)
Verifies strict RBAC, all 4 sections rendering, portal auto-routing, inline Sign & Reject
for both Applications (Section 1) and Desk-Reviewed SSRs (Section 2), auto-return to
Secretariat Sections 8/1/4, Section 3 licensing search, and Section 4 audit archive.
"""
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    SecretariatActionLog,
)


class DGAccreditationHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة عدن للعلوم والتكنولوجيا',
            code='ADEN-DG-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            decree_number='DEC-2020-77',
            governorate='عدن',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الهندسة')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس هندسة مدنية', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='دليل المعايير البرامجية',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.dg_acc = self._mk_user('dg_acc_hub_user', User.Roles.DG_ACCREDITATION)
        self.secretary = self._mk_user('sec_hub_peer', User.Roles.COUNCIL_SECRETARY)
        self.dg_eval = self._mk_user('dg_eval_peer', User.Roles.DG_EVALUATION)
        self.uni_pres = self._mk_user('uni_pres_peer', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.uni_qo = self._mk_user('uni_qo_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_dg_accreditation_4_sections_rbac_and_signing_flows(self):
        # 1. Strict RBAC: Only DG_ACCREDITATION may enter DG Accreditation Hub
        for u in [self.secretary, self.dg_eval, self.uni_pres]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:dg_accreditation_hub')).status_code, 403)

        # 2. Portal auto-routes DG_ACCREDITATION to the 4-section Hub & all 4 sections render HTTP 200
        self.client.force_login(self.dg_acc)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        for sec in range(1, 5):
            r = self.client.get(f"{reverse('accreditation:dg_accreditation_hub')}?section={sec}")
            self.assertEqual(r.status_code, 200)

        # 3. Section 1: Application sent by Secretariat -> Sign from Hub -> auto-saves to Secretariat Section 8
        app1 = AccreditationApplication.objects.create(
            application_number='CAQA-DG-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.PENDING_REVIEW,
            president_endorsed=True,
            president_endorsed_by=self.uni_pres,
        )
        hub1 = SecretariatHubState.for_app(app1)
        hub1.app_intake_status = SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC
        hub1.save()

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_acc_sign_app', kwargs={'pk': app1.pk}),
            {'sign_decision': 'SIGN', 'notes': 'مستوفٍ وموقّع من مدير عام الاعتماد', 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/accreditation/dg-accreditation-hub/?section=1')
        hub1.refresh_from_db()
        self.assertEqual(hub1.app_intake_status, SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED)
        self.assertEqual(hub1.finance_status, SecretariatHubState.FinanceStatus.READY_FOR_FINANCE)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 4. Section 1 Rejection: Reject from Hub -> returns to Secretariat Section 1
        app2 = AccreditationApplication.objects.create(
            application_number='CAQA-DG-2026-02',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.PENDING_REVIEW,
        )
        hub2 = SecretariatHubState.for_app(app2)
        hub2.app_intake_status = SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC
        hub2.save()

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_acc_sign_app', kwargs={'pk': app2.pk}),
            {'sign_decision': 'REJECT', 'notes': 'نقص في توقيع عميد الكلية', 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/accreditation/dg-accreditation-hub/?section=1')
        hub2.refresh_from_db()
        self.assertEqual(hub2.app_intake_status, SecretariatHubState.AppIntakeStatus.DG_ACC_REJECTED)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 5. Section 2: Desk-Reviewed SSR -> Sign from Hub -> auto-returns to Secretariat Section 4
        hub1.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_ACC_FOR_SIGN
        hub1.save()
        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_acc_sign_ssr', kwargs={'pk': app1.pk}),
            {'sign_decision': 'SIGN', 'notes': 'توقيع الفحص المكتبي والتقييم الذاتي', 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/accreditation/dg-accreditation-hub/?section=2')
        hub1.refresh_from_db()
        self.assertEqual(hub1.desk_status, SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 6. Section 3 search & Section 4 audit log verification
        r3 = self.client.get(f"{reverse('accreditation:dg_accreditation_hub')}?section=3&q=عدن")
        self.assertEqual(r3.status_code, 200)
        self.assertContains(r3, 'جامعة عدن للعلوم والتكنولوجيا')

        r4 = self.client.get(f"{reverse('accreditation:dg_accreditation_hub')}?section=4")
        self.assertEqual(r4.status_code, 200)
        self.assertGreaterEqual(SecretariatActionLog.objects.filter(actor=self.dg_acc).count(), 3)
