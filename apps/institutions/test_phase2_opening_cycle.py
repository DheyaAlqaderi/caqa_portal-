"""
End-to-End Test Suite for Phase 2: Independent 6-Stage Opening & Licensing Readiness Cycle.

Verifies:
  1. All 7 Readiness Standards & 36 Indicators seeded and tailored per Entity Type:
       - COLLEGE: 26 indicators (21 Core + 5 Sovereign College)
       - DEPARTMENT: 25 indicators (21 Core + 4 Department)
       - BACHELOR_PROGRAM: 23 indicators (20 Core + 3 Program)
       - POSTGRAD_PROGRAM: 26 indicators (20 Core + 3 Program + 3 Postgraduate)
  2. Complete 6-Stage Cycle:
       Stage 1 (University: 4 Core Docs + Indicator Responses & Evidence Upload/View -> Ministry)
       Stage 2 (Ministry: Preliminary Screening -> Reject OR Electronic Referral to CAQA Secretariat)
       Stage 3 (CAQA Secretariat: Fee Notice -> University Receipt -> Desk Review Deficiency & Pass)
       Stage 4 (Technical Committee Assignment -> Notifications -> Field Readiness Report -> Secretariat)
       Stage 5 (Secretariat Final Memo -> Council Board Technical Recommendation -> Minister)
       Stage 6 (H.E. Minister: Ministerial Opening License + Seat Capacity + Admission Portal + Auto-Registration)
  3. Strict RBAC (403 Forbidden for unauthorized actors at every stage).
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Notification, User
from apps.decisions.models import CouncilBallot, CouncilMeeting, SovereignTransaction
from apps.institutions.models import (
    AcademicProgram,
    College,
    Institution,
    OpeningIndicatorResponse,
    OpeningReadinessIndicator,
    OpeningReadinessStandard,
    OpeningRequest,
)
from apps.institutions.opening_seed import get_indicators_for_entity_type


class Phase2OpeningLicensingCycleE2ETest(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة الحكمة للعلوم التطبيقية',
            code='HIKMA-APP',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='تعز',
            official_email='info@hikma.edu',
            official_phone='777111222',
            president_name='أ.د. رئيس جامعة الحكمة',
        )
        self.college = College.objects.create(
            institution=self.inst,
            name='كلية الهندسة وتقنية المعلومات',
            ministry_license_number='LIC-HIKMA-ENG',
        )

        def _mk(username, role, institution=None):
            return User.objects.create_user(
                username=username,
                password='password123',
                email=f'{username}@caqa.test',
                first_name=username,
                role=role,
                approval_status=User.ApprovalStatus.APPROVED,
                institution=institution,
            )

        self.uni_qo = _mk('qo_o2', User.Roles.INSTITUTION_OFFICER, institution=self.inst)
        self.uni_dean = _mk('dean_o2', User.Roles.COLLEGE_DEAN, institution=self.inst)
        self.uni_dean.college = self.college
        self.uni_dean.save(update_fields=['college'])
        self.uni_pres = _mk('pres_o2', User.Roles.UNIVERSITY_PRESIDENT, institution=self.inst)
        self.mohe_edu = _mk('edu_o2', User.Roles.MOHE_EDUCATIONAL_SECTOR)
        self.supreme = _mk('sup_o2', User.Roles.SUPREME_COUNCIL_HE)
        self.admissions = _mk('adm_o2', User.Roles.MOHE_ADMISSIONS_DIRECTOR)
        self.minister = _mk('min_o2', User.Roles.MINISTER)
        self.board_member = _mk('bm_o2', User.Roles.BOARD_MEMBER)
        self.secgen = _mk('secgen_o2', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.council_sec = _mk('csec_o2', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = _mk('dgacc_o2', User.Roles.DG_ACCREDITATION)
        self.dg_eval = _mk('dgeval_o2', User.Roles.DG_EVALUATION)
        self.dg_fin = _mk('dgfin_o2', User.Roles.DG_FINANCE_ADMIN)
        self.chairman = _mk('chair_o2', User.Roles.COUNCIL_CHAIRMAN)
        self.expert = _mk('exp_o2', User.Roles.EXTERNAL_REVIEWER)
        self.other_expert = _mk('exp_other_o2', User.Roles.EXTERNAL_REVIEWER)

    def _login(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _pdf(self, name='doc.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 test doc', content_type='application/pdf')

    def test_1_tailored_7_standards_and_36_indicators_by_entity_level(self):
        col_inds = get_indicators_for_entity_type(OpeningRequest.EntityType.COLLEGE)
        dept_inds = get_indicators_for_entity_type(OpeningRequest.EntityType.DEPARTMENT)
        bach_inds = get_indicators_for_entity_type(OpeningRequest.EntityType.BACHELOR_PROGRAM)
        pg_inds = get_indicators_for_entity_type(OpeningRequest.EntityType.POSTGRAD_PROGRAM)

        self.assertEqual(OpeningReadinessStandard.objects.count(), 7)
        self.assertEqual(OpeningReadinessIndicator.objects.filter(academic_sector='GENERAL').count(), 36)
        self.assertEqual(OpeningReadinessIndicator.objects.count(), 49)  # 36 baseline + 13 disciplinary sector indicators
        self.assertEqual(col_inds.count(), 26)
        self.assertEqual(dept_inds.count(), 25)
        self.assertEqual(bach_inds.count(), 23)
        self.assertEqual(pg_inds.count(), 26)

        self.assertTrue(col_inds.filter(code='COL-5').exists())
        self.assertTrue(dept_inds.filter(code='DEPT-3').exists())
        self.assertTrue(bach_inds.filter(code='PROG-1').exists())
        self.assertFalse(bach_inds.filter(code='2.1').exists())  # Lightened for single program
        self.assertTrue(pg_inds.filter(code='PG-2').exists())

    def test_2_complete_6_stage_opening_cycle_and_auto_registration(self):
        uni_c = self._login(self.uni_qo)
        dean_c = self._login(self.uni_dean)
        pres_c = self._login(self.uni_pres)
        edu_c = self._login(self.mohe_edu)
        min_c = self._login(self.minister)
        sec_c = self._login(self.secgen)
        chair_c = self._login(self.chairman)
        exp_c = self._login(self.expert)

        # Dashboard renders for University
        self.assertEqual(uni_c.get(reverse('institutions:opening_dashboard')).status_code, 200)

        # ------------------------------------------------------------------
        # STAGE 1: University Creates Request (with Law 13/2005 Private Docs) -> Dean -> President -> Ministry
        # ------------------------------------------------------------------
        r_create = uni_c.post(reverse('institutions:opening_create'), {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(self.college.pk),
            'proposed_name': 'بكالوريوس الأمن السيبراني',
            'proposed_code': 'CYB-2026',
            'specialization_field': 'هندسة وتقنية معلومات',
            'degree_level': AcademicProgram.DegreeLevel.BACHELOR,
            'proposed_capacity': '80',
            'academic_year': '2026/2027',
            'declared_capital_amount': '100000000',
            'bank_guarantee_amount': '10000000',
            'bank_guarantee_number': 'BG-2026-10',
            'bank_guarantee_bank_name': 'بنك التضامن',
            'bank_guarantee_file': self._pdf('bank_guarantee.pdf'),
            'bylaws_statute_file': self._pdf('bylaws.pdf'),
            'premises_ownership_file': self._pdf('premises.pdf'),
            'university_council_decree_file': self._pdf('council_decree.pdf'),
            'feasibility_study_file': self._pdf('feasibility.pdf'),
            'curriculum_nars_file': self._pdf('nars.pdf'),
            'faculty_equipment_file': self._pdf('faculty.pdf'),
        })
        self.assertEqual(r_create.status_code, 302)
        req = OpeningRequest.objects.get(proposed_name='بكالوريوس الأمن السيبراني')
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_1_DRAFT)
        self.assertEqual(req.indicator_responses.count(), 23)
        self.assertTrue(req.is_private_institution)
        self.assertTrue(req.requires_dean_approval)

        # Core & Private document viewers work
        self.assertEqual(
            uni_c.get(reverse('institutions:opening_core_doc', kwargs={'pk': req.pk, 'doc_field': 'feasibility_study_file'})).status_code,
            200,
        )
        self.assertEqual(
            uni_c.get(reverse('institutions:opening_core_doc', kwargs={'pk': req.pk, 'doc_field': 'bank_guarantee_file'})).status_code,
            200,
        )

        # Stage 1a: Quality Officer submits -> routes to College Dean (STAGE_1_PENDING_DEAN)
        first_resp = req.indicator_responses.first()
        r_sub = uni_c.post(reverse('institutions:opening_save_submit', kwargs={'pk': req.pk}), {
            'submit_action': 'submit',
            f'resp_{first_resp.pk}': 'تم إرفاق قرار مجلس الجامعة رقم 14 لسنة 2026.',
            f'ev_title_{first_resp.pk}': 'قرار مجلس الجامعة المعتمد',
            f'ev_file_{first_resp.pk}': self._pdf('ind_ev_1.pdf'),
        })
        self.assertEqual(r_sub.status_code, 302)
        req.refresh_from_db()
        first_resp.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_1_PENDING_DEAN)
        self.assertTrue(bool(first_resp.evidence_file))

        # Strict RBAC: Quality Officer cannot sign as Dean, President cannot skip Dean
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_dean_endorse', kwargs={'pk': req.pk}), {'dean_decision': 'ENDORSE'}).status_code,
            403,
        )
        self.assertEqual(
            pres_c.post(reverse('institutions:opening_president_endorse', kwargs={'pk': req.pk}), {'president_decision': 'ENDORSE_AND_SUBMIT'}).status_code,
            403,
        )

        # Stage 1b: College Dean endorses -> routes to University President (STAGE_1_PENDING_PRESIDENT)
        self.assertEqual(
            dean_c.post(reverse('institutions:opening_dean_endorse', kwargs={'pk': req.pk}), {
                'dean_decision': 'ENDORSE',
                'dean_decree_ref': 'محضر-كلية-2026-08',
                'dean_notes': 'موافق على فتح البرنامج.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_1_PENDING_PRESIDENT)
        self.assertTrue(req.dean_endorsed)

        # Stage 1c: University President signs & officially dispatches to Ministry Educational Sector
        self.assertEqual(
            pres_c.post(reverse('institutions:opening_president_endorse', kwargs={'pk': req.pk}), {
                'president_decision': 'ENDORSE_AND_SUBMIT',
                'president_decree_ref': 'قرار-مجلس-جامعة-2026-14',
                'president_notes': 'معتمد للرفع لوزارة التعليم العالي.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING)
        self.assertTrue(req.president_endorsed)
        self.assertEqual(
            edu_c.get(reverse('institutions:opening_evidence_view', kwargs={'response_pk': first_resp.pk})).status_code,
            200,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.mohe_edu, title__icontains=req.request_number).exists())

        # ------------------------------------------------------------------
        # STAGE 2: Educational Sector Screening -> H.E. Minister Initial License -> University Preparation -> CAQA
        # ------------------------------------------------------------------
        # Strict RBAC: University cannot screen
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_ministry_screen', kwargs={'pk': req.pk}), {'ministry_decision': 'RECOMMEND_INITIAL_LICENSE'}).status_code,
            403,
        )
        # Private Institution Law 13/2005 Gate: Cannot recommend Initial License without bank_guarantee_verified
        edu_c.post(reverse('institutions:opening_ministry_screen', kwargs={'pk': req.pk}), {
            'ministry_decision': 'RECOMMEND_INITIAL_LICENSE',
            'market_saturation_checked': 'on',
            'national_plan_aligned': 'on',
            'legal_status_verified': 'on',
            'ministry_screening_notes': 'محاولة تمرير بدون تأكيد الضمان البنكي.',
        })
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING)

        # Educational Sector verifies 10% Bank Guarantee & recommends Initial License to Minister
        r_scr = edu_c.post(reverse('institutions:opening_ministry_screen', kwargs={'pk': req.pk}), {
            'ministry_decision': 'RECOMMEND_INITIAL_LICENSE',
            'market_saturation_checked': 'on',
            'national_plan_aligned': 'on',
            'legal_status_verified': 'on',
            'bank_guarantee_verified': 'on',
            'ministry_screening_notes': 'التخصص مطلوب بسوق العمل ومطابق للخطة الوطنية وتم التحقق من الضمان البنكي (10%).',
        })
        self.assertEqual(r_scr.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_2_PENDING_INITIAL_LICENSE)
        self.assertTrue(req.bank_guarantee_verified)

        # Strict RBAC: Educational Sector CANNOT issue Initial License Decree (strictly MINISTER only!)
        self.assertEqual(
            edu_c.post(reverse('institutions:opening_issue_initial_license', kwargs={'pk': req.pk}), {
                'initial_license_action': 'ISSUE_INITIAL_LICENSE',
                'initial_license_number': 'UNAUTH-INIT',
            }).status_code,
            403,
        )

        # Stage 2b: H.E. Minister issues formal Initial (Provisional) License Decree
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_initial_license', kwargs={'pk': req.pk}), {
                'initial_license_action': 'ISSUE_INITIAL_LICENSE',
                'initial_license_number': 'MOHE-INIT-2026-101',
                'initial_license_date': '2026-03-01',
                'initial_license_expiry_date': '2027-03-01',
                'initial_license_notes': 'يُمنح الترخيص الأولي لاستكمال المعامل والكادر.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_2_INITIAL_LICENSED_PREPARATION)
        self.assertEqual(req.initial_license_number, 'MOHE-INIT-2026-101')
        self.assertTrue(req.has_initial_license)
        self.assertIn('يُحظر قانوناً', req.initial_license_notes)

        # Stage 2c: University completes preparation & submits for General/Special Accreditation -> CAQA Stage 3
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_submit_preparation', kwargs={'pk': req.pk}), {
                'preparation_completion_notes': 'تم استكمال تجهيز معامل الأمن السيبراني وتعيين 5 دكاترة متفرغين.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_FEES_PENDING)
        self.assertTrue(Notification.objects.filter(recipient=self.council_sec, title__icontains='بعد الترخيص الأولي').exists())

        # ------------------------------------------------------------------
        # STAGE 3: Finance Fee Notice -> University Receipt -> Finance Clearance Gate -> Desk Review (Central Hub/DG Acc)
        # ------------------------------------------------------------------
        fin_c = self._login(self.dg_fin)
        csec_c = self._login(self.council_sec)
        dgacc_c = self._login(self.dg_acc)
        dgeval_c = self._login(self.dg_eval)

        # Strict RBAC: Non-finance (e.g. DG Accreditation / SecGen) CANNOT issue fee notice (403)
        self.assertEqual(
            dgacc_c.post(reverse('institutions:opening_issue_fee', kwargs={'pk': req.pk}), {'evaluation_fee_amount': '450000'}).status_code,
            403,
        )
        self.assertEqual(
            fin_c.post(reverse('institutions:opening_issue_fee', kwargs={'pk': req.pk}), {'evaluation_fee_amount': '450000'}).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertTrue(req.fee_invoice_number.startswith('INV-OPEN-'))

        # University uploads receipt -> routes to STAGE_3_FEE_VERIFICATION (NOT desk review yet!)
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_pay_fee', kwargs={'pk': req.pk}), {'fee_receipt_file': self._pdf('receipt.pdf')}).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_FEE_VERIFICATION)
        self.assertFalse(req.fee_verified)

        # Strict RBAC: Non-finance cannot verify payment; desk review blocked before clearance
        self.assertEqual(
            csec_c.post(reverse('institutions:opening_verify_fee', kwargs={'pk': req.pk}), {'finance_action': 'APPROVE_CLEARANCE'}).status_code,
            403,
        )
        self.assertEqual(
            csec_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {'desk_action': 'PASS_TO_SITE_VISIT'}).status_code,
            403,
        )

        # DG Finance verifies receipt & issues financial clearance -> STAGE_3_DESK_REVIEW
        self.assertEqual(
            fin_c.post(reverse('institutions:opening_verify_fee', kwargs={'pk': req.pk}), {
                'finance_action': 'APPROVE_CLEARANCE',
                'fee_verification_notes': 'تمت مطابقة سند التوريد البنكي واعتماد الإبراء المالي.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_DESK_REVIEW)
        self.assertTrue(req.fee_verified)

        # Strict RBAC: Finance & Evaluation CANNOT conduct Desk Review (403)
        self.assertEqual(
            fin_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {'desk_action': 'PASS_TO_SITE_VISIT'}).status_code,
            403,
        )
        self.assertEqual(
            dgeval_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {'desk_action': 'PASS_TO_SITE_VISIT'}).status_code,
            403,
        )

        # Deficiency first with per-indicator grading -> University resubmits -> Pass to Site Visit
        self.assertEqual(
            dgacc_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {
                'desk_action': 'DEFICIENCY',
                'desk_review_notes': 'استكمال توصيف مقرر التشفير التطبيقي.',
                f'desk_{first_resp.pk}': OpeningIndicatorResponse.DeskCheck.NEEDS_COMPLETION,
                f'dnote_{first_resp.pk}': 'مطلوب ختم قرار مجلس الجامعة.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        first_resp.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_DEFICIENCY)
        self.assertEqual(first_resp.desk_review_status, OpeningIndicatorResponse.DeskCheck.NEEDS_COMPLETION)
        self.assertEqual(first_resp.desk_notes, 'مطلوب ختم قرار مجلس الجامعة.')

        self.assertEqual(
            uni_c.post(reverse('institutions:opening_save_submit', kwargs={'pk': req.pk}), {'submit_action': 'submit'}).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_DESK_REVIEW)

        # Attempting to PASS while an indicator is still NEEDS_COMPLETION is blocked!
        dgacc_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {
            'desk_action': 'PASS_TO_SITE_VISIT',
            'desk_review_notes': 'محاولة تمرير مع وجود مؤشر ناقص.',
        })
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_3_DESK_REVIEW)

        # Mark indicator MET and pass to Stage 4
        self.assertEqual(
            dgacc_c.post(reverse('institutions:opening_desk_review', kwargs={'pk': req.pk}), {
                'desk_action': 'PASS_TO_SITE_VISIT',
                'desk_review_notes': 'مستوفٍ مكتبياً بالكامل.',
                f'desk_{first_resp.pk}': OpeningIndicatorResponse.DeskCheck.MET,
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_4_SITE_VISIT)

        # ------------------------------------------------------------------
        # STAGE 4: Assign Technical Committee (DG Evaluation) + COI Gate + Field Capacity + Report
        # ------------------------------------------------------------------
        # Strict RBAC: DG Finance & DG Accreditation CANNOT assign field committee (403)
        self.assertEqual(
            fin_c.post(reverse('institutions:opening_assign_committee', kwargs={'pk': req.pk}), {'visit_date': '2026-07-20', 'expert_ids': [self.expert.pk]}).status_code,
            403,
        )
        self.assertEqual(
            dgacc_c.post(reverse('institutions:opening_assign_committee', kwargs={'pk': req.pk}), {'visit_date': '2026-07-20', 'expert_ids': [self.expert.pk]}).status_code,
            403,
        )
        self.assertEqual(
            dgeval_c.post(reverse('institutions:opening_assign_committee', kwargs={'pk': req.pk}), {
                'visit_date': '2026-07-20',
                'expert_ids': [self.expert.pk],
                'visit_schedule_notes': 'فحص معامل الشبكات والأمن السيبراني ومقابلة 5 أعضاء هيئة تدريس.',
            }).status_code,
            302,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.expert, title__icontains='تكليف لجنة فنية').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.uni_pres, title__icontains='موعد وجدول زيارة').exists())

        # Unassigned expert blocked (403)
        other_c = self._login(self.other_expert)
        self.assertEqual(
            other_c.post(reverse('institutions:opening_field_report', kwargs={'pk': req.pk}), {'field_readiness_report': 'x', 'coi_declared': '1'}).status_code,
            403,
        )

        # COI Gate: Assigned expert CANNOT submit field report without signing COI!
        exp_c.post(reverse('institutions:opening_field_report', kwargs={'pk': req.pk}), {
            'field_readiness_report': 'تقرير بدون توقيع COI.',
        })
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_4_SITE_VISIT)

        # Assigned expert signs COI, calculates field seat capacity & submits Field Readiness Report
        self.assertEqual(
            exp_c.post(reverse('institutions:opening_field_report', kwargs={'pk': req.pk}), {
                'coi_declared': '1',
                'field_recommended_capacity': '75',
                'field_capacity_justification': 'معملان بسعة 25 طالباً + 5 دكاترة متفرغين.',
                'field_halls_labs_findings': 'تم التحقق من تجهيز معملين للأمن السيبراني و6 قاعات حديثة.',
                'field_faculty_interviews_findings': 'تمت مقابلة 5 دكاترة متفرغين بعقود رسمية.',
                'field_readiness_report': 'البرنامج مستوفٍ لكافة متطلبات الجاهزية الميدانية.',
                f'comm_{first_resp.pk}': OpeningIndicatorResponse.CommitteeCheck.VERIFIED_MET,
                f'cnote_{first_resp.pk}': 'تمت المطابقة الميدانية بنجاح.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO)
        self.assertEqual(req.field_recommended_capacity, 75)
        self.assertTrue(req.committee_coi_declared_by.filter(pk=self.expert.pk).exists())

        # ------------------------------------------------------------------
        # STAGE 5: Central Secretariat Hub -> Secretary General -> Council Board -> Conditional Fulfillment Gate
        # ------------------------------------------------------------------
        # Strict RBAC: SecGen cannot bypass Central Secretariat Hub memo (403)
        self.assertEqual(
            sec_c.post(reverse('institutions:opening_secretariat_memo', kwargs={'pk': req.pk}), {
                'secretariat_final_memo': 'محاولة تجاوز السكرتارية.',
            }).status_code,
            403,
        )
        # Central Secretariat Hub (COUNCIL_SECRETARY) prepares memo -> STAGE_5_SECGEN_REVIEW
        self.assertEqual(
            csec_c.post(reverse('institutions:opening_secretariat_memo', kwargs={'pk': req.pk}), {
                'secretariat_final_memo': 'مذكرة سكرتارية الأمانة المجمّعة: توصية بالجاهزية للافتتاح.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_5_SECGEN_REVIEW)

        # Secretary-General elevates to Council Board -> STAGE_5_BOARD_RECOMMENDATION
        self.assertEqual(
            sec_c.post(reverse('institutions:opening_secgen_elevate', kwargs={'pk': req.pk}), {
                'secgen_action': 'ELEVATE_TO_BOARD',
                'secgen_endorsement_notes': 'يُرفع لمجلس الإدارة للتوصية النهائية.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION)

        # Premature Minister licensing BEFORE Board Recommendation -> 403 Forbidden!
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': req.pk}), {'ministerial_license_number': 'EARLY'}).status_code,
            403,
        )

        # Collective Governance Gate: Chairman CANNOT issue Board Recommendation before Board Meeting & Secret Voting!
        self.assertEqual(
            chair_c.post(reverse('institutions:opening_board_decision', kwargs={'pk': req.pk}), {
                'board_recommendation': OpeningRequest.BoardRecommendation.CONDITIONAL_READINESS,
                'board_decree_ref': 'UNILATERAL-BLOCKED',
                'board_conditions_notes': 'محاولة قرار فردي بدون تصويت.',
            }).status_code,
            403,
        )

        # Chairman dockets OpeningRequest into formal Council Meeting + Secret Ballot
        self.assertEqual(
            chair_c.post(reverse('institutions:opening_docket_board', kwargs={'pk': req.pk}), {
                'meeting_date': '2026-07-25',
                'location': 'قاعة مجلس الاعتماد',
                'member_ids': [self.board_member.pk],
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertIsNotNone(req.docketed_meeting)
        self.assertIsNotNone(req.docketed_ballot)
        self.assertFalse(req.is_board_vote_completed)

        # Complete Board Meeting & Close Secret Ballot (simulating closed & tallied session)
        req.docketed_meeting.status = CouncilMeeting.MeetingStatus.COMPLETED
        req.docketed_meeting.save(update_fields=['status'])
        req.docketed_ballot.status = CouncilBallot.BallotStatus.CLOSED
        req.docketed_ballot.save(update_fields=['status'])
        req.refresh_from_db()
        self.assertTrue(req.is_board_vote_completed)

        # Now Council Chairman issues CONDITIONAL_READINESS -> triggers fulfillment & verification gate!
        self.assertEqual(
            chair_c.post(reverse('institutions:opening_board_decision', kwargs={'pk': req.pk}), {
                'board_recommendation': OpeningRequest.BoardRecommendation.CONDITIONAL_READINESS,
                'board_decree_ref': 'توصية-افتتاح-2026-101',
                'board_conditions_notes': 'استكمال ترخيص أنظمة السلامة في معمل الشبكات قبل بدء الدراسة.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_5_CONDITIONAL_FULFILLMENT)
        self.assertFalse(req.conditions_verified_met)

        # Minister STILL blocked (403) until conditional readiness conditions are fulfilled & verified!
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': req.pk}), {'ministerial_license_number': 'EARLY-COND'}).status_code,
            403,
        )

        # University uploads conditional fulfillment proof -> STAGE_5_CONDITIONAL_VERIFICATION
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_submit_conditions', kwargs={'pk': req.pk}), {
                'conditional_fulfillment_notes': 'تم تركيب طفايات الحريق وشهادة الدفاع المدني للمعمل.',
                'conditional_fulfillment_file': self._pdf('civil_defense.pdf'),
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_5_CONDITIONAL_VERIFICATION)

        # Strict Separation: COUNCIL_SECRETARY cannot perform technical condition verification (403); ONLY DG_ACCREDITATION!
        self.assertEqual(
            csec_c.post(reverse('institutions:opening_verify_conditions', kwargs={'pk': req.pk}), {
                'verify_action': 'CONDITIONS_MET',
                'conditions_verification_notes': 'محاولة غير مصرح بها.',
            }).status_code,
            403,
        )
        # DG Accreditation verifies fulfillment -> STAGE_6_MINISTRY_FINAL_LICENSE
        self.assertEqual(
            dgacc_c.post(reverse('institutions:opening_verify_conditions', kwargs={'pk': req.pk}), {
                'verify_action': 'CONDITIONS_MET',
                'conditions_verification_notes': 'تم التحقق من شهادة السلامة واستيفاء كافة الشروط.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE)
        self.assertTrue(req.conditions_verified_met)
        self.assertTrue(Notification.objects.filter(recipient=self.minister, title__icontains='استيفاء شروط').exists())

        # ------------------------------------------------------------------
        # STAGE 6: H.E. Minister Issues Ministerial Opening License + Seat Capacity + Auto-Registration
        # ------------------------------------------------------------------
        r_lic = min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': req.pk}), {
            'ministerial_license_number': 'MOHE-OPEN-2026-505',
            'ministerial_license_date': '2026-08-01',
            'approved_seat_capacity': '75',
            'ministerial_license_notes': 'يُدرج في بوابة التنسيق الموحد للعام الجامعي 2026/2027.',
            'auto_register_entity': '1',
        })
        self.assertEqual(r_lic.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.stage, OpeningRequest.Stage.STAGE_6_LICENSED)
        self.assertEqual(req.ministerial_license_number, 'MOHE-OPEN-2026-505')
        self.assertEqual(req.approved_seat_capacity, 75)
        self.assertTrue(req.admission_portal_notified)
        self.assertIsNotNone(req.registered_program)
        self.assertEqual(req.registered_program.electronic_license_ref, 'MOHE-OPEN-2026-505')
        self.assertTrue(SovereignTransaction.objects.filter(subject__icontains='MOHE-OPEN-2026-505').exists())

        # Terminal lock: Minister CANNOT re-issue license once STAGE_6_LICENSED (403 Forbidden)
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': req.pk}), {'ministerial_license_number': 'DUP'}).status_code,
            403,
        )

        # Stage 6C: Unified Admissions Portal Activation (STRICTLY MOHE_ADMISSIONS_DIRECTOR)
        adm_c = self._login(self.admissions)
        self.assertEqual(
            uni_c.post(reverse('institutions:opening_admissions_activate', kwargs={'pk': req.pk}), {'admissions_portal_code': 'FAKE'}).status_code,
            403,
        )
        self.assertEqual(
            adm_c.post(reverse('institutions:opening_admissions_activate', kwargs={'pk': req.pk}), {
                'admissions_portal_code': 'UAP-2026-CYB01',
                'admissions_notes': 'مدرج في التنسيق الموحد.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertTrue(req.admissions_activated)
        self.assertEqual(req.admissions_portal_code, 'UAP-2026-CYB01')

        # Post-License Governance: Minister updates seat capacity & suspends admissions
        self.assertEqual(
            min_c.post(reverse('institutions:opening_manage_license', kwargs={'pk': req.pk}), {
                'license_status': OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED,
                'approved_seat_capacity': '60',
                'license_status_reason': 'تخفيض السعة وتعليق القبول مؤقتاً لحين صيانة معمل الشبكات.',
            }).status_code,
            302,
        )
        req.refresh_from_db()
        self.assertEqual(req.license_status, OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED)
        self.assertEqual(req.approved_seat_capacity, 60)
        self.assertFalse(req.admissions_activated)

        # All detail & hub views render cleanly
        self.assertEqual(min_c.get(reverse('institutions:opening_detail', kwargs={'pk': req.pk})).status_code, 200)
        self.assertEqual(min_c.get('/decisions/minister-hub/?section=4').status_code, 200)
        self.assertEqual(sec_c.get('/accreditation/secgen-hub/?section=4').status_code, 200)
        self.assertEqual(chair_c.get('/decisions/chairman-hub/?section=6').status_code, 200)

    def test_3_supreme_council_gate_for_new_college_and_minister_return_option(self):
        sup_c = self._login(self.supreme)
        min_c = self._login(self.minister)
        chair_c = self._login(self.chairman)

        # New College requires Supreme Council of Higher Education ratification (Law 13/2005 Art. 10)
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-COL-2026',
            meeting_date='2026-08-01',
            chairperson_name='رئيس المجلس',
            meeting_agenda='كلية الصيدلة',
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        ballot = CouncilBallot.objects.create(
            meeting=meeting,
            title='تصويت كلية الصيدلة',
            voting_mode=CouncilBallot.VotingMode.SECRET,
            status=CouncilBallot.BallotStatus.CLOSED,
            opened_by=self.chairman,
        )
        col_req = OpeningRequest.objects.create(
            request_number='OPEN-2026-9901',
            institution=self.inst,
            entity_type=OpeningRequest.EntityType.COLLEGE,
            accreditation_scope=OpeningRequest.AccreditationScope.GENERAL_AND_SPECIAL,
            proposed_name='كلية الصيدلة والعلوم السريرية',
            proposed_capacity=120,
            stage=OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION,
            docketed_meeting=meeting,
            docketed_ballot=ballot,
        )
        self.assertTrue(col_req.requires_supreme_council_approval)

        # Chairman issues FULL_READINESS -> routes to STAGE_6_SUPREME_COUNCIL_APPROVAL (NOT straight to Minister!)
        self.assertEqual(
            chair_c.post(reverse('institutions:opening_board_decision', kwargs={'pk': col_req.pk}), {
                'board_recommendation': OpeningRequest.BoardRecommendation.FULL_READINESS,
                'board_decree_ref': 'توصية-كلية-2026-99',
                'board_conditions_notes': 'جاهزية تامة لكلية الصيدلة.',
            }).status_code,
            302,
        )
        col_req.refresh_from_db()
        self.assertEqual(col_req.stage, OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL)

        # Minister is BLOCKED (403) before Supreme Council ratifies!
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': col_req.pk}), {
                'minister_final_action': 'ISSUE_LICENSE',
                'ministerial_license_number': 'PREMATURE',
            }).status_code,
            403,
        )
        # Minister CANNOT impersonate Supreme Council (403)
        self.assertEqual(
            min_c.post(reverse('institutions:opening_supreme_council_ratify', kwargs={'pk': col_req.pk}), {'supreme_action': 'APPROVE'}).status_code,
            403,
        )

        # Supreme Council ratifies -> routes to Minister (STAGE_6_MINISTRY_FINAL_LICENSE)
        self.assertEqual(
            sup_c.post(reverse('institutions:opening_supreme_council_ratify', kwargs={'pk': col_req.pk}), {
                'supreme_action': 'APPROVE',
                'supreme_council_decree_ref': 'قرار-المجلس-الأعلى-2026-55',
                'supreme_council_notes': 'مصادقة سيادية وفق المادة 10 من قانون 13/2005.',
            }).status_code,
            302,
        )
        col_req.refresh_from_db()
        self.assertEqual(col_req.stage, OpeningRequest.Stage.STAGE_6_MINISTRY_FINAL_LICENSE)
        self.assertTrue(col_req.supreme_council_approved)

        # Minister tests RETURN_FOR_COMPLETION option -> sends back to Secretariat Memo
        self.assertEqual(
            min_c.post(reverse('institutions:opening_issue_license', kwargs={'pk': col_req.pk}), {
                'minister_final_action': 'RETURN_FOR_COMPLETION',
                'ministerial_license_notes': 'يرجى إرفاق اتفاقية المستشفى التعليمي.',
            }).status_code,
            302,
        )
        col_req.refresh_from_db()
        self.assertEqual(col_req.stage, OpeningRequest.Stage.STAGE_5_SECRETARIAT_MEMO)

    def test_4_opening_create_and_submit_security_and_hardening_gates(self):
        """
        Verifies all 9 security, college-isolation, host-college, duplicate, and Law 13/2005 gates
        hardened on opening_request_create & opening_save_indicators_and_submit.
        """
        other_college = College.objects.create(
            institution=self.inst,
            name='كلية الطب والعلوم الصحية',
            ministry_license_number='LIC-HIKMA-MED',
        )
        col_qo = User.objects.create_user(
            username='col_qo_eng',
            password='password123',
            email='col_qo_eng@caqa.test',
            first_name='مسؤول جودة الهندسة',
            role=User.Roles.COLLEGE_QUALITY_OFFICER,
            approval_status=User.ApprovalStatus.APPROVED,
            institution=self.inst,
            college=self.college,
        )
        col_qo_c = self._login(col_qo)
        uni_c = self._login(self.uni_qo)
        create_url = reverse('institutions:opening_create')

        # 1. Dangerous file upload (.exe) MUST BE BLOCKED on create
        bad_exe = SimpleUploadedFile('payload.exe', b'MZ...', content_type='application/octet-stream')
        uni_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(self.college.pk),
            'proposed_name': 'برنامج مرفوض أمنياً',
            'feasibility_study_file': bad_exe,
        })
        self.assertFalse(OpeningRequest.objects.filter(proposed_name='برنامج مرفوض أمنياً').exists())

        # 2. COLLEGE_QUALITY_OFFICER CANNOT request opening a brand-new COLLEGE (403)
        r_col_new = col_qo_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.COLLEGE,
            'proposed_name': 'كلية غير مصرح لمسؤول كلية بفتحها',
        })
        self.assertEqual(r_col_new.status_code, 403)

        # 3. COLLEGE_QUALITY_OFFICER CANNOT target another college in the same university (403)
        r_cross_col = col_qo_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.DEPARTMENT,
            'target_college_id': str(other_college.pk),
            'proposed_name': 'قسم بكلية أخرى',
        })
        self.assertEqual(r_cross_col.status_code, 403)

        # 4. Missing target_college_id for DEPARTMENT / PROGRAM MUST BE REJECTED (cannot bypass Dean!)
        uni_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.DEPARTMENT,
            'proposed_name': 'قسم بدون كلية حاضنة',
        })
        self.assertFalse(OpeningRequest.objects.filter(proposed_name='قسم بدون كلية حاضنة').exists())

        # 5. Private university cannot create with bank guarantee < 10%
        uni_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(self.college.pk),
            'proposed_name': 'برنامج ضمان ناقص',
            'declared_capital_amount': '100000000',
            'bank_guarantee_amount': '5000000',  # only 5%
        })
        self.assertFalse(OpeningRequest.objects.filter(proposed_name='برنامج ضمان ناقص').exists())

        # 6. Create valid draft for other_college (by University Quality Officer)
        uni_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(other_college.pk),
            'proposed_name': 'بكالوريوس التمريض السريري',
        })
        med_req = OpeningRequest.objects.get(proposed_name='بكالوريوس التمريض السريري')

        # 7. Duplicate active OpeningRequest with identical name MUST BE BLOCKED
        uni_c.post(create_url, {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(other_college.pk),
            'proposed_name': 'بكالوريوس التمريض السريري',
        })
        self.assertEqual(OpeningRequest.objects.filter(proposed_name='بكالوريوس التمريض السريري').count(), 1)

        # 8. College Quality Officer of Engineering CANNOT view or edit Medical College's request (403)
        self.assertEqual(col_qo_c.get(reverse('institutions:opening_detail', args=[med_req.pk])).status_code, 403)
        self.assertEqual(col_qo_c.post(reverse('institutions:opening_save_submit', args=[med_req.pk]), {'submit_action': 'save'}).status_code, 403)

        # 9. Official submit from DRAFT blocked when core docs OR private 10% bank guarantee missing
        submit_url = reverse('institutions:opening_save_submit', args=[med_req.pk])
        uni_c.post(submit_url, {'submit_action': 'submit'})
        med_req.refresh_from_db()
        self.assertEqual(med_req.stage, OpeningRequest.Stage.STAGE_1_DRAFT)

        # 10. Dangerous file upload (.html) in indicator evidence MUST BE BLOCKED
        first_resp = med_req.indicator_responses.first()
        bad_html = SimpleUploadedFile('xss.html', b'<script>alert(1)</script>', content_type='text/html')
        uni_c.post(submit_url, {
            'submit_action': 'save',
            f'ev_file_{first_resp.pk}': bad_html,
        })
        first_resp.refresh_from_db()
        self.assertFalse(bool(first_resp.evidence_file))

        # 11. Uploading core docs + >=10% bank guarantee directly inside draft form -> Official Submit SUCCEEDS!
        uni_c.post(submit_url, {
            'submit_action': 'submit',
            'declared_capital_amount': '50000000',
            'bank_guarantee_amount': '5000000',
            'bank_guarantee_number': 'BG-MED-2026',
            'bank_guarantee_bank_name': 'بنك الكريمي',
            'bank_guarantee_file': self._pdf('bg_med.pdf'),
            'university_council_decree_file': self._pdf('decree_med.pdf'),
            'feasibility_study_file': self._pdf('feas_med.pdf'),
        })
        med_req.refresh_from_db()
        self.assertEqual(med_req.stage, OpeningRequest.Stage.STAGE_1_PENDING_DEAN)

    def test_5_strict_secretariat_separation_meeting_room_display_and_same_number_initial_final(self):
        """
        Verifies all 4 forensic fixes:
          1. Strict Secretariat separation (COUNCIL_SECRETARY blocked from Desk Review & Committee Formation;
             MINISTER blocked from Stage 2A screening; ADMIN blocked from sovereign actions).
          2. OpeningRequest elevated from Secretary-General appears in Chairman Hub Sec 1, Meeting Create,
             Meeting Room (full dossier + tailored voting options + direct Board Recommendation form),
             Board Member Hub Sec 3, and Chairman Hub Sec 3.
          3. Initial License is NEVER overwritten even if Final License reuses the exact same number ('1000'),
             and both certificates are auto-saved in «مكتبتي» (UserDocument).
        """
        from apps.accounts.models import UserDocument
        from apps.institutions.models import HigherEducationLicense
        from apps.institutions.license_vault_views import sync_opening_request_license

        admin_user = User.objects.create_user(
            username='admin_non_super',
            password='password123',
            email='admin_ns@caqa.test',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        csec_c = self._login(self.council_sec)
        min_c = self._login(self.minister)
        admin_c = self._login(admin_user)
        chair_c = self._login(self.chairman)
        bm_c = self._login(self.board_member)

        # 1. Strict separation checks
        req = OpeningRequest.objects.create(
            request_number='OPEN-SEP-2026-0001',
            institution=self.inst,
            target_college=self.college,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name='بكالوريوس هندسة السحابة',
            proposed_capacity=70,
            field_recommended_capacity=65,
            field_readiness_report='تقرير ميداني مكتمل.',
            secretariat_final_memo='مذكرة سكرتارية الأمانة للتوصية.',
            secgen_endorsement_notes='توصية الأمين العام بالموافقة.',
            stage=OpeningRequest.Stage.STAGE_2_MINISTRY_SCREENING,
            submitted_by=self.uni_qo,
        )
        # Minister & Admin blocked from Stage 2A Educational Sector screening
        self.assertEqual(min_c.post(reverse('institutions:opening_ministry_screen', args=[req.pk]), {'ministry_decision': 'RECOMMEND_INITIAL_LICENSE'}).status_code, 403)
        self.assertEqual(admin_c.post(reverse('institutions:opening_ministry_screen', args=[req.pk]), {'ministry_decision': 'RECOMMEND_INITIAL_LICENSE'}).status_code, 403)

        # Secretariat blocked from Desk Review (DG Accreditation ONLY)
        req.stage = OpeningRequest.Stage.STAGE_3_DESK_REVIEW
        req.fee_verified = True
        req.save()
        self.assertEqual(csec_c.post(reverse('institutions:opening_desk_review', args=[req.pk]), {'desk_action': 'PASS_TO_SITE_VISIT'}).status_code, 403)

        # Secretariat blocked from Committee Formation (DG Evaluation ONLY)
        req.stage = OpeningRequest.Stage.STAGE_4_SITE_VISIT
        req.save()
        self.assertEqual(csec_c.post(reverse('institutions:opening_assign_committee', args=[req.pk]), {'visit_date': '2026-09-01', 'expert_ids': [self.expert.pk]}).status_code, 403)

        # 2. Meeting Room, Chairman Hub, and Board Member Hub full OpeningRequest integration
        req.stage = OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION
        req.secgen_endorsed_by = self.secgen
        req.save()

        # Visible in Chairman Hub Section 1 & Meeting Create page!
        r_ch1 = chair_c.get('/decisions/chairman-hub/?section=1')
        self.assertEqual(r_ch1.status_code, 200)
        self.assertContains(r_ch1, req.request_number)
        self.assertContains(r_ch1, req.proposed_name)

        r_mc_get = chair_c.get(reverse('decisions:phase3_meeting_create'))
        self.assertEqual(r_mc_get.status_code, 200)
        self.assertContains(r_mc_get, req.request_number)

        # Chairman creates meeting with this OpeningRequest via standard Phase 3 Meeting Create!
        r_mc_post = chair_c.post(reverse('decisions:phase3_meeting_create'), {
            'meeting_number': 'MEET-OP-DISP-2026',
            'meeting_date': '2026-09-10',
            'quorum_required': '2',
            'opening_ids': [str(req.pk)],
        })
        self.assertEqual(r_mc_post.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.docketed_meeting)
        self.assertIsNotNone(req.docketed_agenda_item)
        meeting = req.docketed_meeting

        # Chairman invites Board Member -> Board Member sees OpeningRequest in Study Library (Sec 3)!
        chair_c.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {'member_ids': [str(self.board_member.pk)]})
        r_bm3 = bm_c.get('/decisions/board-member-hub/?section=3')
        self.assertEqual(r_bm3.status_code, 200)
        self.assertContains(r_bm3, req.request_number)
        self.assertContains(r_bm3, req.proposed_name)

        # Board Member confirms attendance -> Chairman starts session -> ballot auto-linked to OpeningRequest!
        bm_c.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        chair_c.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        req.refresh_from_db()
        self.assertIsNotNone(req.docketed_ballot)

        # Meeting Room displays full OpeningRequest dossier & tailored opening voting choices!
        r_room = bm_c.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk]))
        self.assertEqual(r_room.status_code, 200)
        self.assertContains(r_room, req.request_number)
        self.assertContains(r_room, 'جاهزية كاملة — التوصية بالترخيص النهائي')
        self.assertContains(r_room, req.secretariat_final_memo)

        # Board Member votes -> Chairman ends session -> Chairman sees direct Recommendation form in Room & Hub Sec 3!
        bm_c.post(reverse('decisions:phase3_cast_vote', args=[req.docketed_ballot.pk]), {'vote_choice': 'FULL'})
        chair_c.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))

        r_room_closed = chair_c.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk]))
        self.assertContains(r_room_closed, 'إصدار التوصية الفنية لمجلس الإدارة لطلب الافتتاح')

        r_ch3 = chair_c.get('/decisions/chairman-hub/?section=3')
        self.assertEqual(r_ch3.status_code, 200)
        self.assertContains(r_ch3, req.request_number)

        # 3. Initial License ('1000') NEVER overwritten when Final License ALSO uses '1000' + saved in «مكتبتي»!
        req.initial_license_number = '1000'
        req.initial_licensed_by = self.minister
        req.save()
        init_lic = sync_opening_request_license(req, HigherEducationLicense.LicenseType.INITIAL, actor=self.minister)

        req.ministerial_license_number = '1000'
        req.approved_seat_capacity = 65
        req.licensed_by = self.minister
        req.stage = OpeningRequest.Stage.STAGE_6_LICENSED
        req.save()
        final_lic = sync_opening_request_license(req, HigherEducationLicense.LicenseType.FINAL, actor=self.minister)

        self.assertNotEqual(init_lic.pk, final_lic.pk)
        init_lic.refresh_from_db()
        self.assertEqual(init_lic.license_type, HigherEducationLicense.LicenseType.INITIAL)
        self.assertEqual(init_lic.status, HigherEducationLicense.LicenseStatus.SUPERSEDED_BY_FINAL)
        self.assertEqual(final_lic.license_type, HigherEducationLicense.LicenseType.FINAL)
        self.assertEqual(final_lic.status, HigherEducationLicense.LicenseStatus.ACTIVE)
        # Both Initial & Final certificates saved in «مكتبتي» (UserDocument) for University President!
        self.assertTrue(UserDocument.objects.filter(owner=self.uni_pres, system_source_url=reverse('institutions:license_certificate_print', args=[init_lic.pk])).exists())
        self.assertTrue(UserDocument.objects.filter(owner=self.uni_pres, system_source_url=reverse('institutions:license_certificate_print', args=[final_lic.pk])).exists())
