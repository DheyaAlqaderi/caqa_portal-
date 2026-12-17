"""
Phase 2 Deep Live System Introspection & Tenant-Isolation Verification Suite:
1. Real-Time Reference Code Workflow Tracker (CAQA-*, OPEN-*, GRV-*, IMP-*, CAQA-CERT-*)
2. Strict Multi-Tenant & RBAC Privacy Enforcement across Universities & Council/MOHE
3. Live University / College / Leadership / Licenses / National Registry Queries
4. Live Sectoral Standards & Indicators Breakdown (Medical / Engineering / Humanities / Cross-Sector)
5. Actionable Next-Step Personal Advisor for University & Sovereign Roles
"""
from datetime import date
from django.test import TestCase

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication
from apps.assistant.engine import ensure_kb_seeded, generate_assistant_reply
from apps.decisions.models import AccreditationCertificate, AccreditationDecision, CouncilMeeting
from apps.grievances.models import GrievanceAppeal
from apps.institutions.models import AcademicProgram, College, HigherEducationLicense, Institution, OpeningRequest
from apps.standards.models import StandardCategory, StandardIndicator, StandardVersion
from apps.surveillance.models import ImprovementSurveillanceCycle


class SmartAssistantPhase2DeepLiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_kb_seeded()
        cls.inst_a = Institution.objects.create(
            name='جامعة المستقبل اليمنية',
            code='FUT-YE',
            institution_type='PRIVATE',
            governorate='صنعاء',
            city='صنعاء',
            president_name='أ.د. عبدالله اليماني',
        )
        cls.inst_b = Institution.objects.create(
            name='جامعة سبأ الحديثة',
            code='SABA-MOD',
            institution_type='PRIVATE',
            governorate='عدن',
            city='عدن',
            president_name='أ.د. سالم العدني',
        )
        cls.pres_a = User.objects.create_user(
            username='pres_a_p2', password='TestPassword123!',
            role='UNIVERSITY_PRESIDENT', institution=cls.inst_a,
            first_name='عبدالله', last_name='اليماني',
        )
        cls.pres_b = User.objects.create_user(
            username='pres_b_p2', password='TestPassword123!',
            role='UNIVERSITY_PRESIDENT', institution=cls.inst_b,
            first_name='سالم', last_name='العدني',
        )
        cls.dean_a = User.objects.create_user(
            username='dean_eng_a', password='TestPassword123!',
            role='COLLEGE_DEAN', institution=cls.inst_a,
            first_name='محمد', last_name='الهندسي',
        )
        cls.qo_a = User.objects.create_user(
            username='qo_eng_a', password='TestPassword123!',
            role='COLLEGE_QUALITY_OFFICER', institution=cls.inst_a,
            first_name='سارة', last_name='الجودة',
        )
        cls.chairman = User.objects.create_user(
            username='chair_p2', password='TestPassword123!',
            role='COUNCIL_CHAIRMAN', first_name='أ.د. رئيس', last_name='المجلس',
        )
        cls.minister = User.objects.create_user(
            username='minister_p2', password='TestPassword123!',
            role='MINISTER', first_name='معالي', last_name='الوزير',
        )

        cls.college_eng = College.objects.create(
            institution=cls.inst_a,
            name='كلية الهندسة وتقنية المعلومات',
            dean_user=cls.dean_a,
            quality_officer_user=cls.qo_a,
        )
        cls.prog_cs = AcademicProgram.objects.create(
            college=cls.college_eng,
            name='بكالوريوس هندسة البرمجيات',
            code='SE-101',
            academic_sector='ENGINEERING_TECH',
            degree_level='BACHELOR',
        )
        cls.lic_a = HigherEducationLicense.objects.create(
            license_type='FINAL',
            license_number='MOHE-FIN-2026-77',
            institution=cls.inst_a,
            college=cls.college_eng,
            entity_type='COLLEGE',
            entity_name=cls.college_eng.name,
            issue_date=date(2026, 2, 15),
            status='ACTIVE',
        )

        # Workflow records for University A
        cls.app_a = AccreditationApplication.objects.create(
            application_number='CAQA-INST-2026-9901',
            track='INSTITUTIONAL',
            institution=cls.inst_a,
            applicant_user=cls.pres_a,
            status='DESK_UNDER_REVIEW',
            current_stage=3,
        )
        cls.open_a = OpeningRequest.objects.create(
            request_number='OPEN-2026-9901',
            institution=cls.inst_a,
            entity_type='COLLEGE',
            proposed_name='كلية الطب البشري',
            stage='STAGE_6_MINISTRY_FINAL_LICENSE',
            initial_license_number='INIT-2026-55',
            submitted_by=cls.pres_a,
        )

        # Published Certificate + Decision + Surveillance Cycle + Grievance
        cls.meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-2026-09',
            meeting_date=date(2026, 5, 1),
            location='مقر مجلس الاعتماد — صنعاء',
            chairperson_name='أ.د. رئيس المجلس',
            meeting_agenda='مناقشة قرار الاعتماد',
            status='CLOSED',
        )
        cls.decision_a = AccreditationDecision.objects.create(
            meeting=cls.meeting,
            application=cls.app_a,
            decision_type='FULL_ACCREDITATION',
            decree_number='DEC-2026-9901',
            decision_date=date(2026, 5, 1),
            validity_years=5,
            legal_justifications='استيفاء كافة المعايير الوطنية',
            votes_in_favor=8,
            votes_against=1,
        )
        cls.cert_a = AccreditationCertificate.objects.create(
            decision=cls.decision_a,
            national_registry_code='CAQA-CERT-2026-9901',
            issue_date=date(2026, 5, 5),
            status='ACTIVE',
            is_published_in_registry=True,
        )
        cls.surv_a = ImprovementSurveillanceCycle.objects.create(
            cycle_number='IMP-2026-9901',
            decision=cls.decision_a,
            current_stage='STAGE_3_DESK_REVIEW',
            plan_due_date=date(2026, 6, 1),
            requires_site_visit=True,
        )
        cls.grv_a = GrievanceAppeal.objects.create(
            grievance_number='GRV-2026-9901',
            institution=cls.inst_a,
            decision=cls.decision_a,
            submitted_by=cls.pres_a,
            status='SENT_TO_LEGAL',
            petition_summary='اعتراض على تقييم معيار المعامل',
        )

        # Active sectoral standards (Medical + Engineering)
        cls.sv_med = StandardVersion.objects.create(
            track='PROGRAMMATIC',
            academic_sector='MEDICAL_HEALTH',
            title='معايير اعتماد البرامج الطبية (WFME)',
            version_number='2.0',
            status='ACTIVE',
            passing_score_threshold=80,
            conditional_score_threshold=65,
        )
        cat_med = StandardCategory.objects.create(
            version=cls.sv_med, track='PROGRAMMATIC', code='MED-01',
            title='التدريب السريري والمستشفيات التعليمية', weight_percentage=25, order=1, is_active=True,
        )
        StandardIndicator.objects.create(
            category=cat_med, code='MED-01-1', title='توافر مستشفى تعليمي معتمد',
            is_core_standard=True, order=1,
        )
        cls.sv_eng = StandardVersion.objects.create(
            track='PROGRAMMATIC',
            academic_sector='ENGINEERING_TECH',
            title='معايير اعتماد البرامج الهندسية (ABET)',
            version_number='1.5',
            status='ACTIVE',
            passing_score_threshold=75,
            conditional_score_threshold=60,
        )
        cat_eng = StandardCategory.objects.create(
            version=cls.sv_eng, track='PROGRAMMATIC', code='ENG-01',
            title='المعامل والورش الهندسية', weight_percentage=20, order=1, is_active=True,
        )
        StandardIndicator.objects.create(
            category=cat_eng, code='ENG-01-1', title='تجهيز المختبرات التخصصية',
            is_core_standard=True, order=1,
        )

    # --------------------------------------------------------------------------
    # 1. Live Reference Code Tracking & Strict Multi-Tenant Privacy
    # --------------------------------------------------------------------------

    def test_track_all_workflow_reference_codes_for_authorized_owner_and_council(self):
        # Accreditation Application
        r_app = generate_assistant_reply(self.pres_a, 'أين وصل الطلب CAQA-INST-2026-9901 وما الخطوة التالية؟')
        self.assertEqual(r_app['detected_intent'], 'LIVE_TRACKER')
        self.assertIn('CAQA-INST-2026-9901', r_app['answer'])
        self.assertIn('جامعة المستقبل اليمنية', r_app['answer'])
        self.assertIn('مدير عام الاعتماد والتراخيص', r_app['answer'])
        self.assertTrue(any(lk['url'] == f'/accreditation/{self.app_a.pk}/' for lk in r_app['suggested_links']))

        # Opening Request
        r_open = generate_assistant_reply(self.pres_a, 'تتبع طلب الافتتاح OPEN-2026-9901')
        self.assertEqual(r_open['detected_intent'], 'LIVE_TRACKER')
        self.assertIn('كلية الطب البشري', r_open['answer'])
        self.assertIn('INIT-2026-55', r_open['answer'])
        self.assertIn('معالي وزير التعليم العالي', r_open['answer'])
        self.assertTrue(any(lk['url'] == f'/institutions/opening/{self.open_a.pk}/' for lk in r_open['suggested_links']))

        # Grievance Appeal
        r_grv = generate_assistant_reply(self.chairman, 'ما حالة التظلم GRV-2026-9901 الآن؟')
        self.assertEqual(r_grv['detected_intent'], 'LIVE_TRACKER')
        self.assertIn('GRV-2026-9901', r_grv['answer'])
        self.assertIn('مدير عام الشؤون القانونية', r_grv['answer'])
        self.assertTrue(any(lk['url'] == f'/grievances/{self.grv_a.pk}/' for lk in r_grv['suggested_links']))

        # Improvement Surveillance Cycle
        r_imp = generate_assistant_reply(self.pres_a, 'أين وصلت دورة التحسين IMP-2026-9901؟')
        self.assertEqual(r_imp['detected_intent'], 'LIVE_TRACKER')
        self.assertIn('IMP-2026-9901', r_imp['answer'])
        self.assertIn('لجنة المتابعة الفنية', r_imp['answer'])
        self.assertTrue(any(lk['url'] == f'/surveillance/cycle/{self.decision_a.pk}/' for lk in r_imp['suggested_links']))

    def test_cross_tenant_reference_tracking_is_strictly_blocked(self):
        # University B president MUST NOT see University A's private application, opening, or grievance
        for code in ('CAQA-INST-2026-9901', 'OPEN-2026-9901', 'GRV-2026-9901', 'IMP-2026-9901'):
            with self.subTest(code=code):
                r = generate_assistant_reply(self.pres_b, f'أين وصل {code}؟')
                self.assertEqual(r['detected_intent'], 'LIVE_TRACKER')
                self.assertIn('حماية خصوصية البيانات', r['answer'])
                self.assertNotIn('جامعة المستقبل اليمنية', r['answer'])
                self.assertNotIn('كلية الطب البشري', r['answer'])

        # Public published certificate IS verifiable by anyone (even University B!)
        r_cert = generate_assistant_reply(self.pres_b, 'تحقق من الشهادة CAQA-CERT-2026-9901')
        self.assertEqual(r_cert['detected_intent'], 'LIVE_TRACKER')
        self.assertIn('CAQA-CERT-2026-9901', r_cert['answer'])
        self.assertIn('جامعة المستقبل اليمنية', r_cert['answer'])
        self.assertIn('منشورة وموثّقة بالسجل الوطني', r_cert['answer'])

    # --------------------------------------------------------------------------
    # 2. Live Institution, College, Leadership & Licenses Lookup
    # --------------------------------------------------------------------------

    def test_live_institution_accreditation_and_tenant_privacy(self):
        # University B asks publicly: "هل جامعة المستقبل اليمنية معتمدة؟" -> sees ONLY public certificate, NOT private licenses/apps
        r_pub = generate_assistant_reply(self.pres_b, 'هل جامعة المستقبل اليمنية معتمدة؟')
        self.assertEqual(r_pub['detected_intent'], 'LIVE_ENTITY_LOOKUP')
        self.assertIn('معتمدة في السجل الوطني', r_pub['answer'])
        self.assertIn('CAQA-CERT-2026-9901', r_pub['answer'])
        self.assertNotIn('MOHE-FIN-2026-77', r_pub['answer'])
        self.assertNotIn('CAQA-INST-2026-9901', r_pub['answer'])

        # Own University A president asks about their university's licenses & colleges -> sees full private details!
        r_own = generate_assistant_reply(self.pres_a, 'ما هي تراخيص وكليات جامعتي؟')
        self.assertEqual(r_own['detected_intent'], 'LIVE_ENTITY_LOOKUP')
        self.assertIn('MOHE-FIN-2026-77', r_own['answer'])
        self.assertIn('كلية الهندسة وتقنية المعلومات', r_own['answer'])
        self.assertIn('محمد الهندسي', r_own['answer'])

    def test_live_college_leadership_and_programs_lookup_with_isolation(self):
        r_col = generate_assistant_reply(self.pres_a, 'من هو عميد كلية الهندسة وتقنية المعلومات ومسؤول جودتها؟')
        self.assertEqual(r_col['detected_intent'], 'LIVE_ENTITY_LOOKUP')
        self.assertIn('محمد الهندسي', r_col['answer'])
        self.assertIn('سارة الجودة', r_col['answer'])
        self.assertIn('بكالوريوس هندسة البرمجيات', r_col['answer'])
        self.assertIn('MOHE-FIN-2026-77', r_col['answer'])

        # University B cannot snoop on University A's internal college details
        r_other = generate_assistant_reply(self.pres_b, 'من هو عميد كلية الهندسة وتقنية المعلومات؟')
        self.assertNotIn('سارة الجودة', r_other['answer'])
        self.assertNotIn('MOHE-FIN-2026-77', r_other['answer'])

    # --------------------------------------------------------------------------
    # 3. Live Sectoral Standards & Indicators Breakdown
    # --------------------------------------------------------------------------

    def test_live_sectoral_standards_filtered_and_cross_sector(self):
        # Filtered to Medical sector
        r_med = generate_assistant_reply(self.chairman, 'كم عدد المعايير الطبية المفعّلة حالياً؟')
        self.assertEqual(r_med['detected_intent'], 'LIVE_STANDARDS')
        self.assertIn('معايير اعتماد البرامج الطبية (WFME)', r_med['answer'])
        self.assertIn('80%', r_med['answer'])

        # Cross-sector live table
        r_all = generate_assistant_reply(self.chairman, 'ما هي إصدارات المعايير القطاعية المفعّلة حالياً؟')
        self.assertEqual(r_all['detected_intent'], 'LIVE_STANDARDS')
        self.assertIn('| القطاع الأكاديمي |', r_all['answer'])
        self.assertIn('القطاع الطبي', r_all['answer'])
        self.assertIn('القطاع الهندسي', r_all['answer'])

    # --------------------------------------------------------------------------
    # 4. Actionable Next-Step Personal Advisor
    # --------------------------------------------------------------------------

    def test_actionable_next_step_advisor_for_university_and_minister(self):
        r_uni = generate_assistant_reply(self.pres_a, 'ماذا أفعل الآن؟ وما هي طلباتي الحالية؟')
        self.assertEqual(r_uni['detected_intent'], 'LIVE_MY_TASKS')
        self.assertIn('CAQA-INST-2026-9901', r_uni['answer'])
        self.assertIn('OPEN-2026-9901', r_uni['answer'])

        r_min = generate_assistant_reply(self.minister, 'ما هي مهامي المعلّقة حالياً؟')
        self.assertEqual(r_min['detected_intent'], 'LIVE_MY_TASKS')
        self.assertIn('قرار الترخيص النهائي الوزاري', r_min['answer'])
        self.assertIn('**1**', r_min['answer'])
