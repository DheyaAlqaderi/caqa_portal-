"""
CAQA Smart Assistant — Phase 3 UI & Integration Tests
اختبارات زر أيقونة الروبوت بجانب الإشعارات، نافذة المحادثة العائمة، وصفحة المحادثة الكاملة
"""
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User
from apps.assistant.models import AssistantConversation, AssistantMessage
from apps.institutions.models import Institution


class SmartAssistantPhase3UITests(TestCase):
    def setUp(self):
        self.pwd = 'Phase3UI!2026'
        self.inst = Institution.objects.create(name='جامعة ذمار الاختبارية', code='DHAM-UI-P3', institution_type='PUBLIC')
        self.user_a = User.objects.create_user(
            username='asst_ui_a',
            password=self.pwd,
            first_name='أ.د. رئيس',
            last_name='جامعة',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.user_b = User.objects.create_user(
            username='asst_ui_b',
            password=self.pwd,
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def test_robot_button_and_drawer_rendered_on_authenticated_pages_only(self):
        # Unauthenticated page (login or public registry) must NOT include private assistant drawer
        c_anon = Client()
        pub_res = c_anon.get('/registry/')
        self.assertEqual(pub_res.status_code, 200)
        self.assertNotContains(pub_res, 'id="caqaAssistantDrawer"')

        # Authenticated page renders Robot button next to Notifications + Drawer
        c_a = Client()
        c_a.force_login(self.user_a)
        res = c_a.get(reverse('accounts:notifications_list'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'class="caqa-robot-nav-btn"')
        self.assertContains(res, 'id="caqaAssistantDrawer"')
        self.assertContains(res, 'كيف يمكنني مساعدتك اليوم؟')

    def test_full_page_chat_view_and_conversation_isolation(self):
        # Anonymous redirects to login
        c_anon = Client()
        self.assertEqual(c_anon.get(reverse('assistant:chat_page')).status_code, 302)

        # Create private conversation for user A
        conv_a = AssistantConversation.objects.create(user=self.user_a, title='محادثة خاصة أ')
        AssistantMessage.objects.create(
            conversation=conv_a,
            sender=AssistantMessage.SenderType.USER,
            content='سؤال سري خاص بالمستخدم أ',
        )

        # User A opens full chat page -> 200 OK
        c_a = Client()
        c_a.force_login(self.user_a)
        res_a = c_a.get(reverse('assistant:chat_page'))
        self.assertEqual(res_a.status_code, 200)
        self.assertContains(res_a, 'محادثة خاصة أ')
        self.assertContains(res_a, 'id="fullAiForm"')

        # User B attempting to load user A's conversation_id via bootstrap must NOT see user A's messages
        c_b = Client()
        c_b.force_login(self.user_b)
        boot_b = c_b.get(f"{reverse('assistant:api_bootstrap')}?conversation_id={conv_a.pk}").json()
        self.assertTrue(boot_b['ok'])
        self.assertNotEqual(boot_b['conversation_id'], conv_a.pk)
        all_b_text = ' '.join(m['content'] for m in boot_b['messages'])
        self.assertNotIn('سؤال سري خاص بالمستخدم أ', all_b_text)
