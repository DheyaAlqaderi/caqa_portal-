"""
Deep Accuracy & Comprehension Test Suite for CAQA Smart Assistant.
Tests all 16 user verbatim real-world questions (including typos & colloquial grammar),
system architecture questions, Arabic paraphrases, unseen fuzzy typos, and compound questions.
"""
from django.test import TestCase

from apps.accounts.models import User
from apps.assistant.arabic_nlp import normalize_arabic, recover_fuzzy_tokens, tokenize_arabic
from apps.assistant.engine import ensure_kb_seeded, generate_assistant_reply


class SmartAssistantDeepAccuracyTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username='deep_qa_tester',
            password='TestPassword123!',
            role='INSTITUTION_OFFICER',
            first_name='أحمد',
            last_name='اليماني',
        )
        ensure_kb_seeded()

    def _assert_question_matches(self, question: str, expected_slug: str, expected_snippets=None, min_conf: float = 0.70):
        res = generate_assistant_reply(self.user, question)
        matched = res.get('matched_articles') or []
        actual_slug = matched[0].slug if matched else None
        self.assertEqual(
            actual_slug,
            expected_slug,
            msg=(
                f"\nQuestion: {question}\n"
                f"Expected primary slug: {expected_slug}\n"
                f"Actual primary slug:   {actual_slug}\n"
                f"Top matched:           {[a.slug for a in matched]}\n"
                f"Detected intent:       {res.get('detected_intent')}\n"
                f"Confidence:            {res.get('confidence')}\n"
            ),
        )
        self.assertGreaterEqual(
            res.get('confidence', 0.0),
            min_conf,
            msg=f"Low confidence ({res.get('confidence')}) for: {question}",
        )
        answer = res.get('answer', '')
        for snippet in (expected_snippets or []):
            self.assertIn(
                snippet,
                answer,
                msg=f"Missing snippet '{snippet}' in answer for: {question}",
            )
        return res

    # ==========================================================================
    # 1. All 16 Verbatim User Questions (EXACT spelling & typos!)
    # ==========================================================================

    def test_q01_mohe_employees_list(self):
        self._assert_question_matches(
            'عدد لي موظفي موسسه التعليم الاعالي في اليمن',
            'mohe-yemen-employees-structure',
            ['139', 'الشؤون التعليمية', 'البعثات'],
        )

    def test_q02_mohe_employees_with_roles(self):
        self._assert_question_matches(
            'واذكر لي موظفي التعليم العالي مع وصف دور كل موظف',
            'mohe-yemen-employees-structure',
            ['وزير التعليم العالي', 'وكيل قطاع الشؤون التعليمية'],
        )

    def test_q03_mohe_files_reports_routing(self):
        self._assert_question_matches(
            'اذكر لي الملفات واو التقارير التي تصل الى كل موظف في التعليم العالي اليمني واذا يرسل والى من يرسل',
            'mohe-yemen-files-reports-routing',
            ['الترخيص الأولي', 'الترخيص النهائي'],
        )

    def test_q04_standards_bylaw_adoption_stages(self):
        self._assert_question_matches(
            'عدد لي مراحل دوره اعتماد لئحه معايير جديده في اليمن',
            'standards-bylaw-adoption-stages-yemen',
            ['المرحلة 1', 'المرحلة 7', 'وزير التعليم العالي'],
        )

    def test_q05_bylaws_types_and_issuers(self):
        res = self._assert_question_matches(
            'ماهي انواع اللؤاىح التي تصدر ومن من',
            'bylaws-regulations-types-and-issuers-yemen',
            ['بقرار جمهوري', 'مجلس الوزراء', 'وزير التعليم العالي'],
        )
        self.assertEqual(res['detected_intent'], 'TYPES_CLASSIFICATION')

    def test_q06_caqa_employees_list(self):
        self._assert_question_matches(
            'عدد لي موظفي مجلس الاعتماد الاكاديمي في اليمن',
            'caqa-yemen-employees-structure',
            ['رئيس مجلس الاعتماد', 'أمين عام المجلس', 'الإدارات التخصصية الـ 9'],
        )

    def test_q07_caqa_employees_with_roles(self):
        self._assert_question_matches(
            'اذكر لي موظفي مجلس الاعتماد الاكاديمي مع وصف عمل كل واحد منهم في اليمن',
            'caqa-yemen-employees-structure',
            ['مدير عام الاعتماد', 'مدير عام التقييم', 'سكرتارية'],
        )

    def test_q08_initial_then_final_license_steps(self):
        self._assert_question_matches(
            'اعطني خطوات الحصول على ترخيص اولي ثم ترخيص نهائي في التعليم العالي في اليمن',
            'initial-to-final-license-steps-yemen',
            ['الترخيص الأولي', 'الترخيص النهائي', 'مجلس الاعتماد'],
        )

    def test_q09_improvement_plan_lifecycle_and_aftermath(self):
        self._assert_question_matches(
            'اشح لي كيف تمر خطه التحسين ومن الذي يصطره والى من ينفذ ثم بعدها ماهو الذي يحصل بعد التحسين في مجلس الاعتماد العالي والديل الوطني',
            'improvement-plan-lifecycle-and-aftermath',
            ['السجل الوطني', 'اعتماد كامل', 'تعليق'],
        )

    def test_q10_who_appoints_external_team_and_stages(self):
        self._assert_question_matches(
            'كيف يتم من يعين الفريق الخارجي وماهي مراحل التقييم الخارجي في اليمن',
            'external-team-appointment-and-evaluation-stages',
            ['مدير عام التقييم', 'إقرار النزاهة'],
        )

    def test_q11_external_chair_delegates_team(self):
        self._assert_question_matches(
            'كيف يكلف رئيس فريق التقييم الخارجي فريقه',
            'external-chair-delegating-team-tasks',
            ['team-tasks', 'إقرار النزاهة'],
        )

    def test_q12_external_evaluation_stages_yemen(self):
        self._assert_question_matches(
            'ماهي مراحل التقييم الخارجي في اليمن',
            'external-team-appointment-and-evaluation-stages',
            ['المرحلة 1', 'المرحلة 7'],
        )

    def test_q13_external_member_receives_executes_submits(self):
        self._assert_question_matches(
            'ماهو الذي يستلمه المكلف في فريق القييم الخارجي وكيف ينفذه ويرسله الى رئيس الفريق التقييم الخارجي',
            'external-member-receives-executes-submits',
            ['التقييم الذاتي', 'رئيس الفريق'],
        )

    def test_q14_improvement_plans_types_and_timing(self):
        res = self._assert_question_matches(
            'ماهي انواع خطط التحسين ومتى تنذ كل خطه تحسين',
            'improvement-plans-types-and-timing',
            ['الاعتماد المشروط', 'الاعتماد الكامل'],
        )
        self.assertEqual(res['detected_intent'], 'TYPES_CLASSIFICATION')

    def test_q15_external_visit_plans_types_components(self):
        self._assert_question_matches(
            'ماهي انواع خطط الزيارات الخارجيه ومتي ومن ينفذها وماهي مكونها',
            'external-visit-plans-types-and-components',
            ['الزيارة الأولية', 'الشاملة', 'المكونات'],
        )

    def test_q16_after_receiving_visit_plan_execution_delivery(self):
        self._assert_question_matches(
            'بعد استلام خطه الزياره الخارجيه كيف تنفذ وتسلم',
            'external-visit-plan-execution-and-delivery',
            ['معاينة المرافق', 'اللقاء الختامي', 'التقرير النهائي'],
        )

    # ==========================================================================
    # 2. System Architecture & Components Questions
    # ==========================================================================

    def test_system_architecture_and_components(self):
        for q in [
            'اشرح لي عمل ومكونات النظام',
            'ما هي وحدات وأقسام نظام بوابة مجلس الاعتماد الأكاديمي؟',
            'كيف يعمل النظام وما هي تطبيقاته ومميزاته؟',
        ]:
            self._assert_question_matches(
                q,
                'system-architecture-and-components',
                ['26', 'apps.accreditation', 'apps.grievances'],
            )

    # ==========================================================================
    # 3. Paraphrased, Colloquial & Unseen-Typo Stress Tests
    # ==========================================================================

    def test_paraphrases_and_colloquial_queries(self):
        cases = [
            ('من هم موظفو وزارة التعليم العالي باليمن وما مهام كل قطاع؟', 'mohe-yemen-employees-structure'),
            ('وش هي الملفات والتقارير اللي تجي لوزير التعليم العالي والوكيل ولمين تروح؟', 'mohe-yemen-files-reports-routing'),
            ('من هم العاملون والكادر الوظيفي في مجلس الاعتماد الأكاديمي؟', 'caqa-yemen-employees-structure'),
            ('كيف يتم إقرار وإصدار معايير أكاديمية جديدة في اليمن؟', 'standards-bylaw-adoption-stages-yemen'),
            ('أنواع اللوائح والقرارات في التعليم العالي والجهة التي تصدر كل لائحة', 'bylaws-regulations-types-and-issuers-yemen'),
            ('كيف تحصل جامعة أهلية على ترخيص أولي ثم نهائي لفتح كلية جديدة؟', 'initial-to-final-license-steps-yemen'),
            ('ما مصير شهادة الاعتماد في السجل الوطني بعد تنفيذ خطة التحسين؟', 'improvement-plan-lifecycle-and-aftermath'),
            ('الفرق بين خطة التحسين للاعتماد المشروط وخطة التحسين المستمر للاعتماد الكامل', 'improvement-plans-types-and-timing'),
            ('من يختار المحكّمين الخارجيين وما هي خطوات المراجعة الخارجية؟', 'external-team-appointment-and-evaluation-stages'),
            ('كيف يوزع رئيس اللجنة الخارجية المعايير والمؤشرات على أعضاء فريقه؟', 'external-chair-delegating-team-tasks'),
            ('ماذا يفعل عضو فريق المراجعة الخارجية بعد تكليفه وكيف يرفع تقريره للرئيس؟', 'external-member-receives-executes-submits'),
            ('كم نوع لخطط الزيارات الميدانية الخارجية وما عناصر خطة الزيارة؟', 'external-visit-plans-types-and-components'),
            ('ماذا يفعل الفريق الميداني بعد استلام خطة الزيارة حتى تسليم التقرير النهائي؟', 'external-visit-plan-execution-and-delivery'),
            ('ما الفرق بين اختصاصات وزارة التعليم العالي ومجلس الاعتماد الأكاديمي في اليمن؟', 'mohe-caqa-comparison-roles'),
        ]
        for question, expected_slug in cases:
            with self.subTest(question=question):
                self._assert_question_matches(question, expected_slug)

    def test_unseen_fuzzy_typo_recovery(self):
        # Unseen typos not explicitly listed in _TOKEN_REPLACEMENTS
        vocab = {'اعتماد', 'اكاديمي', 'ترخيص', 'مراجعة', 'تحسين', 'معايير', 'زيارة'}
        recovered = recover_fuzzy_tokens(['اعمتاد', 'ترخصي', 'زيراره'], vocab)
        self.assertIn('اعتماد', recovered)
        self.assertIn('ترخيص', recovered)

        # Full end-to-end query with unseen typos
        self._assert_question_matches(
            'اعطني خطوات الترخصي الاولي والنهاىي في التعلم العالي',
            'initial-to-final-license-steps-yemen',
        )

    def test_compound_question_includes_complementary_detail(self):
        res = generate_assistant_reply(
            self.user,
            'عدد لي موظفي التعليم العالي في اليمن واذكر الملفات والتقارير التي تصل لكل موظف وإلى من يرسلها',
        )
        matched_slugs = [a.slug for a in (res.get('matched_articles') or [])]
        self.assertIn('mohe-yemen-employees-structure', matched_slugs)
        self.assertIn('mohe-yemen-files-reports-routing', matched_slugs)
