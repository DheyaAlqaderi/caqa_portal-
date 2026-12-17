from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.views import (
    DEMO_PANEL_PASSCODE,
    is_demo_panel_unlocked,
    lock_demo_panel,
    unlock_demo_panel,
)


class LoginDemoPanelLockTests(TestCase):
    def setUp(self):
        lock_demo_panel()
        self.client = Client()
        self.login_url = reverse('accounts:login')
        self.logout_url = reverse('accounts:logout')

        self.demo_user = User.objects.create_user(
            username='demo_tester',
            email='demo_tester@caqa.gov.ye',
            password='password123',
            first_name='د. مختبر',
            last_name='تجريبي',
            role=User.Roles.BOARD_MEMBER,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.inactive_user = User.objects.create_user(
            username='inactive_tester',
            email='inactive@caqa.gov.ye',
            password='password123',
            first_name='حساب',
            last_name='معطل',
            role=User.Roles.COUNCIL_SECRETARY,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=False,
        )
        self.root_admin = User.objects.create_user(
            username='najeebADMIN',
            email='root@caqa.gov.ye',
            password='SecretRootPassword!99',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
            is_superuser=True,
            is_staff=True,
        )

    def tearDown(self):
        lock_demo_panel()

    def test_demo_panel_starts_locked_and_hides_accounts_from_html(self):
        self.assertFalse(is_demo_panel_unlocked())
        res = self.client.get(self.login_url)
        self.assertEqual(res.status_code, 200)
        self.assertIn('no-store', res.get('Cache-Control', '').lower())
        self.assertFalse(res.context['demo_panel_unlocked'])
        self.assertNotContains(res, 'demo_tester')
        self.assertContains(res, 'name="demo_passcode"')

    def test_wrong_passcode_keeps_panel_locked(self):
        res = self.client.post(
            self.login_url,
            {'action': 'unlock_demo_panel', 'demo_passcode': '999'},
        )
        self.assertEqual(res.status_code, 200)
        self.assertFalse(is_demo_panel_unlocked())
        self.assertFalse(res.context['demo_panel_unlocked'])
        self.assertIn('demo_unlock_error', res.context)
        self.assertNotContains(res, 'demo_tester')

    def test_correct_passcode_123_unlocks_once_and_persists_across_logout(self):
        res = self.client.post(
            self.login_url,
            {'action': 'unlock_demo_panel', 'demo_passcode': DEMO_PANEL_PASSCODE},
            follow=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(is_demo_panel_unlocked())
        self.assertTrue(res.context['demo_panel_unlocked'])
        self.assertContains(res, 'demo_tester')
        self.assertNotContains(res, 'najeebADMIN')

        # Log in and log out (which flushes the user session); panel must remain unlocked
        login_res = self.client.post(
            self.login_url,
            {'username': 'demo_tester', 'password': 'password123'},
        )
        self.assertEqual(login_res.status_code, 302)

        self.client.get(self.logout_url)
        after_logout = self.client.get(self.login_url)
        self.assertEqual(after_logout.status_code, 200)
        self.assertTrue(is_demo_panel_unlocked())
        self.assertTrue(after_logout.context['demo_panel_unlocked'])
        self.assertContains(after_logout, 'demo_tester')

    def test_manual_relock_hides_panel_again(self):
        unlock_demo_panel()
        res = self.client.post(
            self.login_url,
            {'action': 'lock_demo_panel'},
            follow=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertFalse(is_demo_panel_unlocked())
        self.assertFalse(res.context['demo_panel_unlocked'])
        self.assertNotContains(res, 'demo_tester')

    def test_inactive_account_shows_clear_arabic_message(self):
        res = self.client.post(
            self.login_url,
            {'username': 'inactive_tester', 'password': 'password123'},
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'هذا الحساب غير مفعّل حالياً')
