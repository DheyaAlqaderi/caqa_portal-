from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import has_permission, seed_default_permissions
from apps.institutions.models import Institution


class Stage1MinistryRolesAndRBACTests(TestCase):
    def setUp(self):
        seed_default_permissions()
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة سبأ الأهلية',
            code='SABA-PRIV',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
            official_email='info@saba.edu.ye',
            official_phone='777000111',
            president_name='أ.د. رئيس الجامعة',
        )
        self.edu_sector = User.objects.create_user(
            username='mohe_edu_test',
            email='edu@mohesr.gov.ye',
            password='password123',
            role=User.Roles.MOHE_EDUCATIONAL_SECTOR,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.supreme_council = User.objects.create_user(
            username='supreme_test',
            email='supreme@mohesr.gov.ye',
            password='password123',
            role=User.Roles.SUPREME_COUNCIL_HE,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.admissions_dir = User.objects.create_user(
            username='admissions_test',
            email='admissions@mohesr.gov.ye',
            password='password123',
            role=User.Roles.MOHE_ADMISSIONS_DIRECTOR,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.minister = User.objects.create_user(
            username='minister_test',
            email='minister@mohesr.gov.ye',
            password='password123',
            role=User.Roles.MINISTER,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.uni_officer = User.objects.create_user(
            username='uni_officer_test',
            email='qo@saba.edu.ye',
            password='password123',
            role=User.Roles.INSTITUTION_OFFICER,
            institution=self.inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_login_page_displays_all_three_ministry_demo_accounts(self):
        resp = self.client.get(reverse('accounts:login'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('mohe_edu_sector', html)
        self.assertIn('supreme_council_he', html)
        self.assertIn('mohe_admissions', html)

    def test_dashboard_dispatches_ministry_stakeholders_to_mohe_hub(self):
        for u in (self.edu_sector, self.supreme_council, self.admissions_dir):
            self.client.force_login(u)
            resp = self.client.get(reverse('core_dashboard'))
            self.assertRedirects(resp, reverse('decisions:mohe_stakeholder_hub'))
            hub_resp = self.client.get(reverse('decisions:mohe_stakeholder_hub'))
            self.assertEqual(hub_resp.status_code, 200)
            open_resp = self.client.get(reverse('institutions:opening_dashboard'))
            self.assertEqual(open_resp.status_code, 200)

    def test_mohe_hub_blocks_non_ministry_users_with_403(self):
        self.client.force_login(self.uni_officer)
        resp = self.client.get(reverse('decisions:mohe_stakeholder_hub'))
        self.assertEqual(resp.status_code, 403)

    def test_strict_governance_locked_permissions_separation(self):
        # Educational Sector: only preliminary screening, NOT initial/final license or supreme ratification
        self.assertTrue(has_permission(self.edu_sector, 'can_screen_opening_request'))
        self.assertFalse(has_permission(self.edu_sector, 'can_issue_initial_opening_license'))
        self.assertFalse(has_permission(self.edu_sector, 'can_issue_final_opening_license'))
        self.assertFalse(has_permission(self.edu_sector, 'can_ratify_supreme_council_opening'))
        self.assertFalse(has_permission(self.edu_sector, 'can_activate_unified_admissions'))

        # Supreme Council: only Supreme Council ratification
        self.assertTrue(has_permission(self.supreme_council, 'can_ratify_supreme_council_opening'))
        self.assertFalse(has_permission(self.supreme_council, 'can_issue_final_opening_license'))
        self.assertFalse(has_permission(self.supreme_council, 'can_screen_opening_request'))

        # Admissions Director: only unified admissions activation
        self.assertTrue(has_permission(self.admissions_dir, 'can_activate_unified_admissions'))
        self.assertFalse(has_permission(self.admissions_dir, 'can_issue_final_opening_license'))
        self.assertFalse(has_permission(self.admissions_dir, 'can_ratify_supreme_council_opening'))

        # Minister: initial & final license, NOT supreme council ratification or unified admissions
        self.assertTrue(has_permission(self.minister, 'can_issue_initial_opening_license'))
        self.assertTrue(has_permission(self.minister, 'can_issue_final_opening_license'))
        self.assertFalse(has_permission(self.minister, 'can_ratify_supreme_council_opening'))
        self.assertFalse(has_permission(self.minister, 'can_activate_unified_admissions'))

        # University Officer: can view licenses vault, CANNOT execute any Ministry gate
        self.assertTrue(has_permission(self.uni_officer, 'can_view_opening_licenses_vault'))
        self.assertFalse(has_permission(self.uni_officer, 'can_screen_opening_request'))
        self.assertFalse(has_permission(self.uni_officer, 'can_issue_final_opening_license'))
