"""
Phase 1 Intelligence Upgrade Verification Suite for CAQA Smart Assistant:
1. Conversational Context Memory & Multi-Turn Follow-Up Resolution (with Topic Switch Guard)
2. Smart Structured Comparison Tables (12 Curated + Dynamic Fallback)
3. Section-Level Pinpoint Answer Extraction (Stages & Single-Role Focus + Full Collapsible Details)
4. Rich XSS-Safe Markdown Renderer (Tables, Callouts, Collapsible Details)
"""
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.assistant.engine import ask_assistant, ensure_kb_seeded, generate_assistant_reply


class SmartAssistantPhase1IntelligenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username='phase1_intel_tester',
            password='TestPassword123!',
            role='UNIVERSITY_PRESIDENT',
            first_name='خالد',
            last_name='الصنعاني',
        )
        ensure_kb_seeded()

    # --------------------------------------------------------------------------
    # 1. Conversational Context Memory & Multi-Turn Follow-Ups
    # --------------------------------------------------------------------------

    def test_multiturn_followup_stage_resolution_and_pinpoint(self):
        # Turn 1: Establish active topic (Standards Bylaw Adoption — 7 stages)
        r1 = ask_assistant(self.user, 'عدد لي مراحل دورة اعتماد لائحة معايير جديدة في اليمن')
        self.assertTrue(r1['ok'])
        self.assertFalse(r1['context_used'])
        self.assertFalse(r1['pinpoint_mode'])
        conv_id = r1['conversation_id']

        # Turn 2: Follow-up referring to a specific stage without re-stating topic
        r2 = ask_assistant(self.user, 'اشرح لي المرحلة الرابعة بالتفصيل', conversation_id=conv_id)
        self.assertTrue(r2['context_used'])
        self.assertTrue(r2['pinpoint_mode'])
        self.assertIn('استكمالاً لسياق محادثتك', r2['answer'])
        self.assertIn('المرحلة/الخطوة رقم (4)', r2['answer'])
        self.assertIn('المراجعة الفنية والقانونية', r2['answer'])
        self.assertIn('[[DETAILS_START:', r2['answer'])

    def test_multiturn_aspect_pivot_improvement_types(self):
        # Turn 1: Improvement lifecycle
        r1 = ask_assistant(self.user, 'كيف تمر خطة التحسين وماذا يحصل بعدها في السجل الوطني؟')
        conv_id = r1['conversation_id']

        # Turn 2: Pronoun follow-up pivoting to types ("وما هي أنواعها؟")
        r2 = ask_assistant(self.user, 'وما هي أنواعها؟', conversation_id=conv_id)
        self.assertTrue(r2['context_used'])
        self.assertIn('أنواع خطط التحسين', r2['answer'])
        self.assertIn('الاعتماد المشروط', r2['answer'])

    def test_topic_switch_guard_does_not_leak_old_context(self):
        r1 = ask_assistant(self.user, 'عدد لي موظفي التعليم العالي في اليمن')
        conv_id = r1['conversation_id']

        # Turn 2: Completely new standalone domain question
        r2 = ask_assistant(self.user, 'ما هي أنواع خطط الزيارات الخارجية وما مكوناتها؟', conversation_id=conv_id)
        self.assertFalse(r2['context_used'])
        self.assertIn('أنواع خطط الزيارات الخارجية', r2['answer'])
        self.assertNotIn('استكمالاً لسياق محادثتك', r2['answer'])

    # --------------------------------------------------------------------------
    # 2. Smart Structured Comparison Tables (Curated + Dynamic)
    # --------------------------------------------------------------------------

    def test_curated_structured_comparison_tables(self):
        cases = [
            ('قارن بين الاعتماد المؤسسي والبرامجي', 'الاعتماد المؤسسي', 'الاعتماد البرامجي'),
            ('ما الفرق بين الترخيص الأولي والترخيص النهائي في اليمن؟', 'الترخيص الأولي', 'الترخيص النهائي'),
            ('قارن بين تعليق الشهادة وسحب الشهادة', 'تعليق الشهادة', 'سحب وإلغاء الشهادة'),
            ('ما الفرق بين رئيس فريق التقييم الخارجي وعضو فريق التقييم الخارجي؟', 'رئيس فريق التقييم الخارجي', 'عضو فريق التقييم الخارجي'),
            ('قارن بين القطاع الطبي والهندسي والإنساني في المعايير', 'WFME', 'ABET'),
            ('ما الفرق بين وزارة التعليم العالي ومجلس الاعتماد الأكاديمي؟', '139', '210'),
            ('قارن بين صلاحيات رئيس الجامعة وعميد الكلية ومسؤول الجودة', 'UNIVERSITY_PRESIDENT', 'COLLEGE_DEAN'),
        ]
        for q, col_a, col_b in cases:
            with self.subTest(question=q):
                res = generate_assistant_reply(self.user, q)
                self.assertEqual(res['detected_intent'], 'COMPARE')
                self.assertTrue(res['comparison_mode'])
                self.assertGreaterEqual(res['confidence'], 0.95)
                self.assertIn('| وجه المقارنة |', res['answer'])
                self.assertIn('|---|---|', res['answer'])
                self.assertIn(col_a, res['answer'])
                self.assertIn(col_b, res['answer'])

    def test_dynamic_fallback_comparison_synthesizer(self):
        res = generate_assistant_reply(
            self.user,
            'قارن بين دورة التظلمات والطعون ودورة اعتماد لائحة معايير جديدة',
        )
        self.assertEqual(res['detected_intent'], 'COMPARE')
        self.assertTrue(res['comparison_mode'])
        self.assertIn('| وجه المقارنة |', res['answer'])
        self.assertGreaterEqual(len(res['matched_articles']), 2)

    # --------------------------------------------------------------------------
    # 3. Section-Level Pinpoint Extraction
    # --------------------------------------------------------------------------

    def test_pinpoint_specific_stage_and_single_role(self):
        # Targeted stage inside a long cycle
        r_stage = generate_assistant_reply(self.user, 'اشرح لي المرحلة 4 في دورة اعتماد لائحة معايير جديدة')
        self.assertTrue(r_stage['pinpoint_mode'])
        self.assertIn('🎯', r_stage['answer'])
        self.assertIn('المرحلة/الخطوة رقم (4)', r_stage['answer'])
        self.assertIn('[[DETAILS_START:', r_stage['answer'])
        self.assertIn('[[DETAILS_END]]', r_stage['answer'])

        # Targeted single role inside the 9-directorate CAQA directory
        r_role = generate_assistant_reply(self.user, 'ما دور مدير عام الشؤون القانونية فقط في مجلس الاعتماد الأكاديمي؟')
        self.assertTrue(r_role['pinpoint_mode'])
        self.assertIn('🎯', r_role['answer'])
        self.assertIn('LEGAL_DIRECTOR', r_role['answer'])
        self.assertIn('[[DETAILS_START:', r_role['answer'])

        # Broad overview must NOT collapse into pinpoint mode
        r_broad = generate_assistant_reply(self.user, 'عدد لي موظفي مجلس الاعتماد الاكاديمي في اليمن')
        self.assertFalse(r_broad['pinpoint_mode'])
        self.assertNotIn('[[DETAILS_START:', r_broad['answer'])

    # --------------------------------------------------------------------------
    # 4. Rich Markdown Renderer UI Assets Check
    # --------------------------------------------------------------------------

    def test_ui_widget_supports_tables_callouts_and_collapsible_details(self):
        client = Client()
        client.force_login(self.user)
        resp = client.get('/assistant/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('caqa-ai-table', html)
        self.assertIn('caqa-ai-callout', html)
        self.assertIn('caqa-ai-details', html)
        self.assertIn('DETAILS_START', html)
