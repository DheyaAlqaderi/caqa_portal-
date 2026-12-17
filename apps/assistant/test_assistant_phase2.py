"""
CAQA Smart Assistant — Phase 2 Tests
اختبارات محرك الفهم العربي، تصنيف النية، الاستعلام الحي المعزول بالصلاحيات، ونقاط الـ API
"""
import json
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.assistant.arabic_nlp import detect_intent, normalize_arabic
from apps.assistant.models import AssistantConversation, AssistantMessage
from apps.institutions.models import Institution
from apps.operations.models import FeeSchedule
from apps.standards.models import AccreditationTrackType


class SmartAssistantPhase2Tests(TestCase):
    def setUp(self):
        self.pwd = 'AssistPass!2026'
        self.inst_a = Institution.objects.create(name='جامعة أ الاختبارية', code='UNI-ASST-A', institution_type='PUBLIC')
        self.inst_b = Institution.objects.create(name='جامعة ب السرية', code='UNI-ASST-B', institution_type='PRIVATE')

        self.pres_a = User.objects.create_user(
            username='asst_pres_a',
            password=self.pwd,
            first_name='أ.د. رئيس',
            last_name='جامعة أ',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst_a,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pres_b = User.objects.create_user(
            username='asst_pres_b',
            password=self.pwd,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst_b,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.legal = User.objects.create_user(
            username='asst_legal',
            password=self.pwd,
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.judge = User.objects.create_user(
            username='asst_judge',
            password=self.pwd,
            role=User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        # Create 1 app for inst_a and 3 apps for inst_b to verify tenant isolation
        AccreditationApplication.objects.create(
            application_number='CAQA-ASST-A-01',
            institution=self.inst_a,
            applicant_user=self.pres_a,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.DRAFT,
        )
        for i in range(3):
            AccreditationApplication.objects.create(
                application_number=f'CAQA-ASST-B-0{i+1}',
                institution=self.inst_b,
                applicant_user=self.pres_b,
                track=AccreditationTrackType.INSTITUTIONAL,
                status=ApplicationStatus.DRAFT,
            )

        FeeSchedule.objects.create(
            service_name='رسوم التظلم المؤسسي الرسمية',
            fee_category=FeeSchedule.FeeCategory.GRIEVANCE_APPEAL,
            track=AccreditationTrackType.INSTITUTIONAL,
            regulatory_reference='اللائحة المالية للتظلمات',
            amount_yer=Decimal('250000.00'),
            is_active=True,
        )

    def test_arabic_normalization_and_typo_resilience(self):
        self.assertIn('تظلم', normalize_arabic('كيف اقدم تضلم؟'))
        self.assertEqual(normalize_arabic('تعيين مسول جوده'), normalize_arabic('تعيين مسؤول جودة'))
        self.assertIn('توقيع', normalize_arabic('رسم توقيه وختومات'))
        self.assertIn('افتتاح', normalize_arabic('مراحل افتتحاح كليه'))
        self.assertEqual(detect_intent('مرحبا'), 'GREETING')
        self.assertEqual(detect_intent('كم رسوم التظلم الحالية؟'), 'LIVE_FEES')
        self.assertEqual(detect_intent('ما هي مهامي المعلّقة حالياً؟'), 'LIVE_MY_TASKS')
        self.assertEqual(detect_intent('ما هي المرحلة التي تلي رفع التقييم الذاتي؟'), 'NEXT_STAGE')

    def test_api_requires_authentication(self):
        c = Client()
        res = c.post(reverse('assistant:api_ask'), data={'question': 'ما هو مجلس الاعتماد؟'})
        self.assertEqual(res.status_code, 302)
        res_boot = c.get(reverse('assistant:api_bootstrap'))
        self.assertEqual(res_boot.status_code, 302)

    def test_knowledge_matching_across_domains_and_typos(self):
        c = Client()
        c.force_login(self.pres_a)

        # 1. CAQA Yemen overview
        r1 = c.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هو مجلس الاعتماد الأكاديمي في اليمن وما اختصاصاته؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r1['ok'])
        self.assertIn('210', r1['answer'])

        # 2. Grievance cycle with colloquial typos ("تضلم") & refund question
        r2 = c.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'كيف اقدم تضلم وما مراحل التضلم ومتى يتم ارجاع الرسوم؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r2['ok'])
        self.assertIn('30 يوماً', r2['answer'])
        # RBAC link filtering: University President must NOT get Legal Director Hub or Secretariat Hub links!
        urls = [lk['url'] for lk in r2['suggested_links']]
        self.assertNotIn('/accreditation/legal-hub/?section=1', urls)
        self.assertNotIn('/accreditation/secretariat-hub/?section=6', urls)

        # 3. Logos, Signatures & Stamps with typos ("توقيه", "ختومات", "اشعاره")
        r3 = c.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'كيف ارسم توقيه وختومات واضيف لوقو الجامعة؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r3['ok'])
        link_urls = [lk['url'] for lk in r3['suggested_links']]
        self.assertIn('/accounts/profile/', link_urls)
        self.assertIn('/accounts/branding/logos/', link_urls)

        # 4. Opening cycle
        r4 = c.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي مراحل افتتاح كلية او برنامج جديد ومن يصدر الترخيص النهائي؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r4['ok'])
        self.assertIn('وزير التعليم العالي', r4['answer'])

        # 5. Next stage query
        r5 = c.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي المرحلة التي تلي توقيع اعضاء لجنة التظلم على COI؟'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r5['ok'])
        self.assertEqual(r5['detected_intent'], 'NEXT_STAGE')

    def test_live_queries_tenant_isolation_and_conversation_privacy(self):
        # 1. Live Fees query returns exact active FeeSchedule amount
        c_a = Client()
        c_a.force_login(self.pres_a)
        r_fee = c_a.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'كم رسوم التظلم الحالية؟'}),
            content_type='application/json',
        ).json()
        self.assertEqual(r_fee['detected_intent'], 'LIVE_FEES')
        self.assertIn('250,000', r_fee['answer'])

        # 2. Live My Tasks strictly scoped to Institution A (must NOT leak Institution B!)
        r_tasks = c_a.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي مهامي وطلباتي الحالية؟'}),
            content_type='application/json',
        ).json()
        self.assertEqual(r_tasks['detected_intent'], 'LIVE_MY_TASKS')
        self.assertIn(self.inst_a.name, r_tasks['answer'])
        self.assertIn('طلبات الاعتماد (مؤسسي/برامجي): **1**', r_tasks['answer'])
        self.assertNotIn(self.inst_b.name, r_tasks['answer'])

        # 3. Conversation & feedback privacy: User B cannot submit feedback on User A's message!
        msg_id = r_tasks['message_id']
        c_b = Client()
        c_b.force_login(self.pres_b)
        res_forbid = c_b.post(
            reverse('assistant:api_feedback', args=[msg_id]),
            data=json.dumps({'helpful': True}),
            content_type='application/json',
        )
        self.assertEqual(res_forbid.status_code, 404)

        # Owner CAN submit feedback
        res_ok = c_a.post(
            reverse('assistant:api_feedback', args=[msg_id]),
            data=json.dumps({'helpful': True}),
            content_type='application/json',
        )
        self.assertEqual(res_ok.status_code, 200)
        self.assertTrue(AssistantMessage.objects.get(pk=msg_id).was_helpful)

        # 4. Judge asking about tasks stays strictly isolated from evaluation cycle
        c_judge = Client()
        c_judge.force_login(self.judge)
        r_judge = c_judge.post(
            reverse('assistant:api_ask'),
            data=json.dumps({'question': 'ما هي مهامي الحالية؟'}),
            content_type='application/json',
        ).json()
        self.assertIn('معزول عن دورة التقييم', r_judge['answer'])

        # 5. Bootstrap restores user A's history and personalized quick prompts
        boot = c_a.get(reverse('assistant:api_bootstrap')).json()
        self.assertTrue(boot['ok'])
        self.assertGreaterEqual(len(boot['messages']), 4)
        self.assertGreaterEqual(len(boot['quick_prompts']), 3)
