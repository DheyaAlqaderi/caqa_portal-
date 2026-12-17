"""
Phase 3 Verification Suite for CAQA Smart Assistant:
1. Legal "What-If" Scenarios & Deep Sectoral Standards (WFME / ABET / Humanities) — 6 New Articles (52 Total)
2. Visual Mini Workflow Flow Diagrams ([[FLOW:...]]) Attached to Lifecycle Guides
3. Live Smart Autocomplete API (/assistant/api/suggest/) with Strict Multi-Tenant Code Isolation
4. UI Widget Renderer Assets for Flow Steppers & Autocomplete Dropdown
"""
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication
from apps.assistant.engine import ensure_kb_seeded, generate_assistant_reply
from apps.assistant.models import KnowledgeArticle
from apps.institutions.models import Institution


class SmartAssistantPhase3RichFeaturesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_kb_seeded()
        cls.inst_a = Institution.objects.create(name='جامعة التميز الأهلية', code='EXC-A', institution_type='PRIVATE')
        cls.inst_b = Institution.objects.create(name='جامعة النهضة الأهلية', code='NAH-B', institution_type='PRIVATE')
        cls.pres_a = User.objects.create_user(
            username='pres_a_p3', password='TestPassword123!',
            role='UNIVERSITY_PRESIDENT', institution=cls.inst_a,
        )
        cls.pres_b = User.objects.create_user(
            username='pres_b_p3', password='TestPassword123!',
            role='UNIVERSITY_PRESIDENT', institution=cls.inst_b,
        )
        cls.app_a = AccreditationApplication.objects.create(
            application_number='CAQA-INST-2026-7777',
            track='INSTITUTIONAL',
            institution=cls.inst_a,
            applicant_user=cls.pres_a,
            status='PENDING_REVIEW',
        )

    def test_builtin_kb_now_has_52_active_articles(self):
        self.assertGreaterEqual(KnowledgeArticle.objects.filter(is_active=True).count(), 52)

    def test_whatif_legal_and_sectoral_articles_accuracy(self):
        cases = [
            (
                'ماذا يحدث لو رفض المحكّم الخارجي توقيع إقرار النزاهة COI؟',
                'whatif-coi-refusal-and-panel-recusal',
                ['COI', 'مدير عام التقييم'],
            ),
            (
                'ماذا يحدث لو لم يكتمل النصاب القانوني في جلسة مجلس الإدارة أو تساوت الأصوات؟',
                'whatif-council-quorum-and-voting-deadlock',
                ['المادة', '210', '50% + 1'],
            ),
            (
                'ماذا يحدث لو تأخرت الجامعة عن رفع خطة التحسين بعد الاعتماد المشروط؟',
                'whatif-improvement-delay-or-noncompliance',
                ['إنذار نهائي', 'تعليق', '13/2005'],
            ),
            (
                'ماذا يحدث لو رصد الفحص المكتبي نواقص أو تجاوزت الجامعة مهلة التظلم القانونية؟',
                'whatif-desk-deficiency-and-appeal-deadlines',
                ['DESK_DEFICIENCY', 'FORMALLY_REJECTED'],
            ),
            (
                'ما هي شروط ومعايير اعتماد وافتتاح الكليات الطبية WFME في اليمن؟',
                'sectoral-nars-medical-wfme-yemen',
                ['WFME', 'مستشفى تعليمي'],
            ),
            (
                'ما هي معايير اعتماد البرامج الهندسية والتقنية ABET والقطاع الإنساني في اليمن؟',
                'sectoral-nars-engineering-abet-and-humanities-yemen',
                ['ABET', '160 ساعة', 'القطاع الإنساني'],
            ),
        ]
        for question, expected_slug, snippets in cases:
            with self.subTest(question=question):
                res = generate_assistant_reply(self.pres_a, question)
                matched = res.get('matched_articles') or []
                self.assertTrue(matched, f'No match for: {question}')
                self.assertEqual(matched[0].slug, expected_slug)
                for sn in snippets:
                    self.assertIn(sn, res['answer'])

    def test_workflow_articles_include_visual_flow_diagrams(self):
        for q in (
            'عدد لي مراحل دورة اعتماد لائحة معايير جديدة في اليمن',
            'اعطني خطوات الحصول على ترخيص أولي ثم ترخيص نهائي في التعليم العالي في اليمن',
            'ما هي مراحل التقييم الخارجي في اليمن',
            'اذكر لي الملفات والتقارير التي تصل إلى كل موظف في التعليم العالي اليمني',
        ):
            with self.subTest(question=q):
                res = generate_assistant_reply(self.pres_a, q)
                self.assertIn('[[FLOW:', res['answer'])
                self.assertIn('|', res['answer'])

    def test_autocomplete_api_auth_relevance_and_tenant_isolation(self):
        # 1. Unauthenticated blocked
        anon = Client()
        r_anon = anon.get('/assistant/api/suggest/?q=النصاب')
        self.assertIn(r_anon.status_code, (302, 401, 403))

        # 2. Authenticated KB & Comparison suggestions
        c_a = Client()
        c_a.force_login(self.pres_a)
        r_whatif = c_a.get('/assistant/api/suggest/?q=النصاب')
        self.assertEqual(r_whatif.status_code, 200)
        data_w = r_whatif.json()
        self.assertTrue(data_w['ok'])
        self.assertTrue(any('النصاب' in item['text'] for item in data_w['suggestions']))

        r_cmp = c_a.get('/assistant/api/suggest/?q=قارن')
        self.assertEqual(r_cmp.status_code, 200)
        self.assertTrue(any(item['badge'] == 'مقارنة' for item in r_cmp.json()['suggestions']))

        # 3. Live reference code suggested ONLY to owner university, NEVER leaked to University B
        r_own_ref = c_a.get('/assistant/api/suggest/?q=CAQA-INST-2026-7777')
        self.assertTrue(any('CAQA-INST-2026-7777' in item['text'] for item in r_own_ref.json()['suggestions']))

        c_b = Client()
        c_b.force_login(self.pres_b)
        r_other_ref = c_b.get('/assistant/api/suggest/?q=CAQA-INST-2026-7777')
        self.assertFalse(any('CAQA-INST-2026-7777' in item['text'] for item in r_other_ref.json()['suggestions']))

    def test_ui_widget_includes_flow_renderer_and_autocomplete_hook(self):
        c = Client()
        c.force_login(self.pres_a)
        resp = c.get('/assistant/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('caqa-ai-flow-node', html)
        self.assertIn('caqa-ai-suggest-box', html)
        self.assertIn('/assistant/api/suggest/', html)
