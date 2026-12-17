"""
CAQA Smart Assistant — Phase 4 Admin KB Management & Live Learning Loop Tests
اختبارات لوحة إدارة قاعدة المعرفة، عزل الصلاحيات، وحلقة التعلم الفوري للمساعد الذكي
"""
import json
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User
from apps.assistant.models import KnowledgeArticle


class SmartAssistantPhase4AdminTests(TestCase):
    def setUp(self):
        self.pwd = 'AdminKB!2026'
        self.admin = User.objects.create_user(
            username='asst_p4_admin',
            password=self.pwd,
            role=User.Roles.ADMIN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.it_dir = User.objects.create_user(
            username='asst_p4_it',
            password=self.pwd,
            role=User.Roles.IT_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.president = User.objects.create_user(
            username='asst_p4_pres',
            password=self.pwd,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def test_rbac_blocks_non_admin_from_kb_management(self):
        c_pres = Client()
        c_pres.force_login(self.president)
        self.assertEqual(c_pres.get(reverse('assistant:kb_manage')).status_code, 403)
        self.assertEqual(c_pres.post(reverse('assistant:kb_article_create'), {'title': 'x'}).status_code, 403)

        # IT Director & Admin both get 200 OK
        c_it = Client()
        c_it.force_login(self.it_dir)
        self.assertEqual(c_it.get(reverse('assistant:kb_manage')).status_code, 200)

        c_adm = Client()
        c_adm.force_login(self.admin)
        self.assertEqual(c_adm.get(reverse('assistant:kb_manage')).status_code, 200)
        self.assertEqual(c_adm.get(reverse('assistant:kb_manage') + '?tab=gaps').status_code, 200)
        self.assertEqual(c_adm.get(reverse('assistant:kb_manage') + '?tab=analytics').status_code, 200)

    def test_live_learning_loop_create_query_toggle_and_delete(self):
        c_adm = Client()
        c_adm.force_login(self.admin)

        # 1. Admin creates a brand-new custom KB article
        res = c_adm.post(
            reverse('assistant:kb_article_create'),
            {
                'title': 'ضوابط المنح الدراسية والتبادل الطلابي باليمن',
                'category': KnowledgeArticle.KnowledgeCategory.HIGHER_ED_YEMEN,
                'priority': '95',
                'summary': 'تخضع المنح الدراسية والتبادل الطلابي لإشراف إدارة البعثات بوزارة التعليم العالي.',
                'content': '1. التقديم عبر بوابة البعثات.\n2. مطابقة المعدل التراكمي والمفاضلة الوطنية.',
                'keywords': 'المنح الدراسية, البعثات, التبادل الطلابي, منحه دراسيه',
                'sample_questions': 'ما ضوابط المنح الدراسية والبعثات في اليمن؟',
                'link_label': 'السجل الوطني للوائح',
                'link_url': '/decisions/policies/registry/',
            },
        )
        self.assertEqual(res.status_code, 302)
        custom_art = KnowledgeArticle.objects.get(is_builtin=False)
        self.assertTrue(custom_art.is_active)

        # 2. Regular user immediately asks about it -> Assistant answers accurately with custom link!
        c_pres = Client()
        c_pres.force_login(self.president)
        ans = c_pres.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي ضوابط المنح الدراسية والبعثات في اليمن؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(ans['ok'])
        self.assertIn('إدارة البعثات', ans['answer'])
        self.assertIn('/decisions/policies/registry/', [lk['url'] for lk in ans['suggested_links']])

        # 3. Admin toggles custom article OFF -> Assistant no longer cites it
        c_adm.post(reverse('assistant:kb_article_toggle', args=[custom_art.pk]))
        custom_art.refresh_from_db()
        self.assertFalse(custom_art.is_active)

        ans_off = c_pres.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي ضوابط المنح الدراسية والبعثات في اليمن؟'}),
            content_type='application/json',
        ).json()
        self.assertNotIn('إدارة البعثات', ans_off['answer'])

        # 4. Built-in article deletion is safely blocked; custom article deletion succeeds
        builtin_art = KnowledgeArticle.objects.filter(is_builtin=True).first()
        c_adm.post(reverse('assistant:kb_article_delete', args=[builtin_art.pk]))
        self.assertTrue(KnowledgeArticle.objects.filter(pk=builtin_art.pk).exists())

        c_adm.post(reverse('assistant:kb_article_delete', args=[custom_art.pk]))
        self.assertFalse(KnowledgeArticle.objects.filter(pk=custom_art.pk).exists())
