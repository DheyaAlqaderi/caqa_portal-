"""
Automated Test Suite for DG Finance & Administration 4-Section Hub (المرحلة الرابعة)
Verifies strict RBAC, all 4 sections rendering, portal auto-routing (/portal/finance/),
inline Cost Determination (Section 1 -> Secretariat Section 8), Bank Payment Verification &
Financial Clearance (Section 2 -> FINANCIALLY_CLEARED + Secretariat Section 8 notification),
Section 3 Fee Schedule creation, and Section 4 Cleared Archive.
"""
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.operations.models import FeeSchedule, Invoice
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
)


class DGFinanceHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة حضرموت الأهلية',
            code='HADR-FIN-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='حضرموت',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية إدارة الأعمال')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس محاسبة', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير البرامج الإدارية',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.dg_fin = self._mk_user('dg_fin_hub_u', User.Roles.DG_FINANCE_ADMIN)
        self.secretary = self._mk_user('sec_fin_peer', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk_user('dg_acc_fin_peer', User.Roles.DG_ACCREDITATION)
        self.uni_pres = self._mk_user('uni_pres_fin_peer', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.uni_qo = self._mk_user('uni_qo_fin_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_dg_finance_4_sections_rbac_costing_and_clearance(self):
        # 1. Strict RBAC: Only DG_FINANCE_ADMIN may enter DG Finance Hub
        for u in [self.secretary, self.dg_acc, self.uni_pres]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:dg_finance_hub')).status_code, 403)

        # 2. Portal auto-routes DG_FINANCE_ADMIN (/portal/finance/) & all 4 sections render HTTP 200
        self.client.force_login(self.dg_fin)
        self.assertEqual(self.client.get(reverse('portal:finance_dashboard')).status_code, 200)
        for sec in range(1, 5):
            r = self.client.get(f"{reverse('accreditation:dg_finance_hub')}?section={sec}")
            self.assertEqual(r.status_code, 200)

        # 3. Section 1: Determine cost from Hub -> creates Invoice & returns to Secretariat Section 8
        app = AccreditationApplication.objects.create(
            application_number='CAQA-FIN-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.PENDING_FINANCE_ESTIMATION,
        )
        hub = SecretariatHubState.for_app(app)
        hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
        hub.finance_status = SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE
        hub.save()

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_finance_determine_cost', kwargs={'pk': app.pk}),
            {
                'cost_amount': '3200000',
                'cost_currency': 'YER',
                'cost_breakdown_notes': 'رسوم الاعتماد الكاملة',
                'from_hub': '1',
            },
        )
        self.assertRedirects(resp, '/accreditation/dg-finance-hub/?section=1')
        hub.refresh_from_db()
        app.refresh_from_db()
        self.assertEqual(app.cost_amount, Decimal('3200000.00'))
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 4. Section 2: University President pays -> DG Finance verifies from Hub -> FINANCIALLY_CLEARED
        inv = app.invoices.first()
        self.assertIsNotNone(inv)
        self.client.force_login(self.uni_pres)
        self.client.post(
            reverse('operations:invoice_detail', kwargs={'pk': inv.pk}),
            {'upload_proof': '1', 'payment_reference': 'CBY-2026-8841'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE)

        Notification.objects.all().delete()
        self.client.force_login(self.dg_fin)
        resp = self.client.post(
            reverse('operations:invoice_detail', kwargs={'pk': inv.pk}),
            {'confirm_payment': '1', 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/accreditation/dg-finance-hub/?section=2')
        inv.refresh_from_db()
        hub.refresh_from_db()
        self.assertEqual(inv.status, Invoice.PaymentStatus.PAID)
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED)
        self.assertIn(User.Roles.COUNCIL_SECRETARY, set(Notification.objects.values_list('recipient__role', flat=True)))

        # 5. Section 3: Add new FeeSchedule item
        resp = self.client.post(
            reverse('accreditation:dg_finance_create_fee_schedule'),
            {
                'service_name': 'رسوم الاعتماد البرامجي المحدثة 2026',
                'track': AccreditationTrackType.PROGRAMMATIC,
                'amount_yer': '3500000',
            },
        )
        self.assertRedirects(resp, '/accreditation/dg-finance-hub/?section=3')
        self.assertTrue(FeeSchedule.objects.filter(service_name='رسوم الاعتماد البرامجي المحدثة 2026').exists())

        # 6. Section 4: Cleared Archive displays the cleared application
        r4 = self.client.get(f"{reverse('accreditation:dg_finance_hub')}?section=4")
        self.assertEqual(r4.status_code, 200)
        self.assertContains(r4, 'CAQA-FIN-2026-01')
