"""
Phase 5 Master End-to-End Verification Suite:
Complete Unbroken Lifecycle Across ALL Cycles:
  Evaluation Cycle (Application -> Self-Study & Evidences -> Desk Review -> External Review & 12-Section Final Report ->
                    SecGen Dossier Compilation -> Council Meeting -> Interactive Analytical Comparison ->
                    5-Tier Secret Voting [Gold/Silver/Bronze/Good/Denied] -> Session Results Report ->
                    Final Accreditation Decision [Conditional Bronze] -> Bronze Certificate HTML/SVG/PDF/QR ->
                    AUTOMATIC Immediate National Registry Execution)
  -->
  6-Stage Continuous Improvement & Surveillance Cycle (
                    Stage 1 Auto-Activated on Council Decision ->
                    Stage 2A University Action Plan + Secretariat Approval ->
                    Stage 2B Periodic Progress Report & New Evidences ->
                    Stage 3 Secretariat Desk Review [Track A Return -> Track B Site Visit] ->
                    Stage 4 Surveillance Field Audit Visit + COI ->
                    Stage 5 Comparative Closure Report [100% Closed] ->
                    Stage 6 Mandatory Board Meeting & Secret Voting ->
                    UPGRADE_TO_FULL + Upgrade Tier to GOLD ->
                    AUTOMATIC Live Update of Certificate & Public National Registry + QR!)
"""
from datetime import date, timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
    DeskReviewEvaluation,
    EvidenceDocument,
    FinalExternalEvaluationReport,
    IndicatorEvaluationScore,
    SelfStudyIndicatorResponse,
    SelfStudyReport,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    CouncilBallot,
    CouncilEvaluationDossier,
    CouncilMeeting,
)
from apps.institutions.models import Institution
from apps.operations.models import FeeSchedule, Invoice
from apps.standards.models import (
    RubricEvaluationLevel,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)
from apps.surveillance.models import (
    ImprovementSurveillanceCycle,
    SurveillanceGapItem,
    SurveillanceVisit,
)


class FullEvaluationToImprovementNationalRegistryE2ETest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.inst = Institution.objects.create(
            name='جامعة اليمن للعلوم والتكنولوجيا (اختبار شامل)',
            code='UNI-E2E-MASTER',
            governorate='صنعاء',
        )
        cls.uni_pres = User.objects.create_user(
            username='pres_e2e', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
            institution=cls.inst, first_name='أ.د. رئيس', last_name='الجامعة',
        )
        cls.qo = User.objects.create_user(
            username='qo_e2e', password='TestPassword123!', role='INSTITUTION_OFFICER',
            institution=cls.inst, first_name='مدير', last_name='الجودة',
        )
        cls.sec = User.objects.create_user(
            username='sec_e2e', password='TestPassword123!', role='COUNCIL_SECRETARY',
            first_name='سكرتارية', last_name='الأمانة',
        )
        cls.dg_acc = User.objects.create_user(
            username='dg_acc_e2e', password='TestPassword123!', role='DG_ACCREDITATION',
            first_name='مدير عام', last_name='الاعتماد',
        )
        cls.dg_eval = User.objects.create_user(
            username='dg_eval_e2e', password='TestPassword123!', role='DG_EVALUATION',
            first_name='مدير عام', last_name='التقييم',
        )
        cls.dg_fin = User.objects.create_user(
            username='dg_fin_e2e', password='TestPassword123!', role='DG_FINANCE_ADMIN',
            first_name='مدير عام', last_name='المالية',
        )
        cls.secgen = User.objects.create_user(
            username='secgen_e2e', password='TestPassword123!', role='COUNCIL_SECRETARY_GENERAL',
            first_name='أمين عام', last_name='المجلس',
        )
        cls.chairman = User.objects.create_user(
            username='chair_e2e', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
            first_name='رئيس', last_name='المجلس',
        )
        cls.bm1 = User.objects.create_user(
            username='bm1_e2e', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='أول',
        )
        cls.bm2 = User.objects.create_user(
            username='bm2_e2e', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='ثاني',
        )
        cls.bm3 = User.objects.create_user(
            username='bm3_e2e', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='ثالث',
        )
        cls.bm4 = User.objects.create_user(
            username='bm4_e2e', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='رابع',
        )
        cls.reviewer = User.objects.create_user(
            username='rev_e2e', password='TestPassword123!', role='EXTERNAL_REVIEWER',
            first_name='د. محكم', last_name='خارجي',
        )
        cls.auditor = User.objects.create_user(
            username='aud_e2e', password='TestPassword123!', role='SURVEILLANCE_AUDITOR',
            first_name='د. مدقق', last_name='متابعة',
        )

        # Standards & Indicators
        cls.std_ver = StandardVersion.objects.create(
            version_number='V-E2E-2026',
            title='الدليل الوطني المعتمد للاعتماد المؤسسي 2026',
            track=AccreditationTrackType.INSTITUTIONAL,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        cls.cat = StandardCategory.objects.create(
            version=cls.std_ver,
            track=AccreditationTrackType.INSTITUTIONAL,
            code='E2E-STD-01',
            title='الحوكمة وضمان الجودة والمصادر',
            order=1,
        )
        cls.ind1 = StandardIndicator.objects.create(
            category=cls.cat, code='E2E-IND-1.1',
            title='الخطة الاستراتيجية والحوكمة', explanation='وجود خطة استراتيجية محدثة.', order=1,
        )
        cls.ind2 = StandardIndicator.objects.create(
            category=cls.cat, code='E2E-IND-1.2',
            title='المعامل والمختبرات البحثية', explanation='تجهيز المعامل والمختبرات.', order=2,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_unbroken_evaluation_tiered_voting_registry_and_6stage_improvement_cycle(self):
        # ======================================================================
        # PART A: EVALUATION CYCLE — APPLICATION, SELF-STUDY, EVIDENCES, DESK & EXTERNAL REVIEW
        # ======================================================================
        app = AccreditationApplication.objects.create(
            institution=self.inst,
            applicant_user=self.qo,
            track=AccreditationTrackType.INSTITUTIONAL,
            standard_version=self.std_ver,
            application_number='CAQA-E2E-2026-9001',
            status=ApplicationStatus.SELF_EVALUATION_IN_PROGRESS,
            president_endorsed=True,
            president_endorsed_by=self.uni_pres,
            president_endorsed_at=timezone.now(),
            finance_cost_determined=True,
            finance_estimated_by=self.dg_fin,
            cost_amount=1500000,
        )
        fee_sched = FeeSchedule.objects.create(
            service_name='رسوم الاعتماد المؤسسي الشامل',
            fee_category=FeeSchedule.FeeCategory.ACCREDITATION,
            track=AccreditationTrackType.INSTITUTIONAL,
            regulatory_reference='اللائحة المالية الوزارية 2026',
            amount_yer=1500000,
        )
        Invoice.objects.create(
            application=app,
            fee_schedule=fee_sched,
            invoice_number='INV-E2E-9001',
            total_amount=1500000,
            status=Invoice.PaymentStatus.PAID,
            payment_reference='REC-E2E-9001',
            verified_by=self.dg_fin,
            paid_at=timezone.now(),
        )

        # Self-Study Report & Evidences submitted officially by University Quality Officer
        ssr = SelfStudyReport.objects.create(
            application=app,
            executive_summary='دراسة تقييم ذاتي متكاملة لجامعة اليمن.',
            internal_committee_names='لجنة الجودة المركزية',
            strengths_overview='حوكمة قوية وتخطيط استراتيجي فعال.',
            weaknesses_and_challenges='تطوير معمل المحاكاة البحثي.',
        )
        SelfStudyIndicatorResponse.objects.create(
            report=ssr, indicator=self.ind1,
            compliance_level=SelfStudyIndicatorResponse.ComplianceLevel.MET,
            justification='مستوفى بالكامل مع وثائق معتمدة.',
        )
        SelfStudyIndicatorResponse.objects.create(
            report=ssr, indicator=self.ind2,
            compliance_level=SelfStudyIndicatorResponse.ComplianceLevel.PARTIALLY_MET,
            justification='جاري استكمال أجهزة المعمل.',
        )
        EvidenceDocument.objects.create(
            application=app, indicator=self.ind1,
            code='EV-E2E-1', title='الخطة الاستراتيجية المعتمدة 2026',
        )
        r_ssr = self._c(self.qo).post(reverse('accreditation:self_study_edit', args=[app.pk]), {
            'executive_summary': 'دراسة تقييم ذاتي متكاملة ومسلّمة رسمياً.',
            'internal_committee_names': 'لجنة الجودة المركزية بالجامعة',
            'submit_ssr_officially': '1',
        })
        self.assertEqual(r_ssr.status_code, 302)
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.SELF_EVALUATION_SUBMITTED)

        # Desk Review by Secretariat -> ACCEPTED
        r_desk = self._c(self.sec).post(reverse('accreditation:desk_review_process', args=[app.pk]), {
            'decision': DeskReviewEvaluation.DeskDecision.ACCEPTED,
            'completeness_percentage': 92,
            'formal_criteria_met': 'on',
            'technical_remarks': 'الملف مستوفى مكتبياً وجاهز للتقييم الخارجي.',
        })
        self.assertEqual(r_desk.status_code, 302)

        # External Evaluation Scores + 12-Section Final External Evaluation Report
        IndicatorEvaluationScore.objects.create(
            application=app, indicator=self.ind1, evaluator=self.reviewer,
            score_level=RubricEvaluationLevel.FULLY_MET,
            strengths='قيادة أكاديمية متميزة',
        )
        IndicatorEvaluationScore.objects.create(
            application=app, indicator=self.ind2, evaluator=self.reviewer,
            score_level=RubricEvaluationLevel.PARTIALLY_MET,
            weaknesses='نقص جزئي في تجهيزات معمل البحث',
        )
        FinalExternalEvaluationReport.objects.create(
            application=app,
            cover_title='التقرير النهائي للتقييم الخارجي — جامعة اليمن',
            executive_summary='استيفاء قوي لمعايير الحوكمة مع توصية باستكمال تجهيز معمل البحث.',
            team_composition_and_expertise='فريق مراجعة خارجية مستقل',
            evaluation_methodology='مراجعة مكتبية وزيارة ميدانية',
            standards_evaluation_results='نتائج قوية مع فجوة مخبرية محددة',
            evidence_analysis='الشواهد موثقة ومطابقة للواقع',
            key_strengths='الخطة الاستراتيجية والكادر الأكاديمي',
            deficiencies_and_gaps='استكمال تجهيز معمل المحاكاة البحثي',
            actionable_recommendations='تجهيز معمل البحث العلمي خلال 6 أشهر',
            technical_opinion='يوصي الفريق بمنح الاعتماد المشروط مع خطة تحسين.',
            final_recommendation=FinalExternalEvaluationReport.RecommendationType.CONDITIONAL_ACCREDITATION,
            is_signed_by_chair=True,
            workflow_stage=FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG,
        )

        # ======================================================================
        # PART B: PHASE 3 COUNCIL DOSSIER, ANALYTICAL COMPARISON & 5-TIER VOTING
        # ======================================================================
        # DG Eval & DG Acc send reports to Secretary General -> SecGen compiles Dossier -> Chairman
        self.assertEqual(
            self._c(self.dg_eval).post(reverse('decisions:phase3_dg_eval_send_secgen', args=[app.pk])).status_code,
            302,
        )
        self.assertEqual(
            self._c(self.dg_acc).post(reverse('decisions:phase3_dg_acc_send_secgen', args=[app.pk])).status_code,
            302,
        )
        self.assertEqual(
            self._c(self.secgen).post(reverse('decisions:phase3_secgen_compile_dossier', args=[app.pk]), {
                'secgen_executive_memo': 'ملف التقييم الجامع مكتمل وجاهز للعرض والتصويت في جلسة المجلس.',
            }).status_code,
            302,
        )
        dossier = CouncilEvaluationDossier.objects.get(application=app)
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN)

        # Chairman creates Council Meeting, invites 4 Board Members, they accept, Chairman starts session
        c_chair = self._c(self.chairman)
        c_chair.post(reverse('decisions:phase3_meeting_create'), {
            'meeting_number': 'MEET-E2E-MASTER-01',
            'meeting_date': str(date.today()),
            'quorum_required': '4',
            'dossier_ids': [str(dossier.pk)],
        })
        meeting = CouncilMeeting.objects.get(meeting_number='MEET-E2E-MASTER-01')
        c_chair.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {
            'member_ids': [str(u.pk) for u in (self.bm1, self.bm2, self.bm3, self.bm4)],
        })
        for bm in (self.bm1, self.bm2, self.bm3, self.bm4):
            self._c(bm).post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))

        # Attending Board Member runs Interactive Analytical Comparison inside the Session!
        agenda_item = meeting.agenda_items.first()
        r_cmp = self._c(self.bm1).post(
            reverse('decisions:phase3_analytical_comparison', args=[meeting.pk]),
            {
                'file_keys': [
                    f'ssr:{agenda_item.pk}',
                    f'external_final:{agenda_item.pk}',
                    f'evidences:{agenda_item.pk}',
                    f'financial_clearance:{agenda_item.pk}',
                ],
            },
        )
        self.assertEqual(r_cmp.status_code, 200)
        self.assertTrue(r_cmp.context['comparison_ready'])
        self.assertEqual(len(r_cmp.context['selected_files']), 4)
        self.assertContains(r_cmp, 'E2E-IND-1.1')
        self.assertContains(r_cmp, 'E2E-IND-1.2')

        # 5-Tier Secret Voting: 2 BRONZE (40%), 1 SILVER (20%), 1 GOOD (20%), 1 DENIED (20%) -> Winning Tier: BRONZE
        ballot = CouncilBallot.objects.get(meeting=meeting, application=app)
        self.assertEqual(ballot.ballot_scheme, CouncilBallot.BallotScheme.TIERED_ACCREDITATION)
        for voter, ch, note, rec in [
            (self.chairman, 'BRONZE', 'استيفاء جيد مع فجوة معمل البحث', 'تجهيز معمل البحث خلال 6 أشهر'),
            (self.bm1, 'BRONZE', 'حوكمة ممتازة', 'تعزيز النشر العلمي'),
            (self.bm2, 'SILVER', 'مستوى مؤسسي واعد', ''),
            (self.bm3, 'GOOD', 'بحاجة لمتابعة دورية', 'تقرير متابعة نصف سنوي'),
            (self.bm4, 'DENIED', 'يفضل استكمال المعمل أولاً', ''),
        ]:
            self._c(voter).post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {
                'vote_choice': ch,
                'abstain_justification': note,
                'voter_recommendations': rec,
            })

        c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        ballot.refresh_from_db()
        self.assertEqual(ballot.winning_tier, AccreditationTier.BRONZE)

        # Verify Session Voting Results Report shows exact percentages & recommendations
        r_res = c_chair.get(reverse('decisions:phase3_session_results_report', args=[meeting.pk]))
        self.assertEqual(r_res.status_code, 200)
        self.assertContains(r_res, '40.0%')
        self.assertContains(r_res, 'اعتماد برونزي')
        self.assertContains(r_res, 'تجهيز معمل البحث خلال 6 أشهر')

        # Chairman issues Conditional Accreditation (auto-inheriting winning BRONZE tier)
        r_dec = c_chair.post(reverse('decisions:phase3_issue_decision', args=[app.pk]), {
            'decision_type': AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            'decree_number': 'DEC-E2E-BRONZE-2026',
            'validity_years': '2',
            'legal_justifications': 'بناءً على نتائج التصويت بالدرجة البرونزية (40%).',
            'corrective_requirements': 'استكمال تجهيز معمل المحاكاة البحثي\nرفع نسبة النشر العلمي',
        })
        self.assertEqual(r_dec.status_code, 302)

        decision = AccreditationDecision.objects.get(application=app)
        cert = decision.certificate
        self.assertEqual(decision.accreditation_tier, AccreditationTier.BRONZE)
        self.assertTrue(cert.is_published_in_registry)

        # Verify BRONZE Certificate (HTML + PDF) AND IMMEDIATE AUTOMATIC National Registry Visibility!
        r_cert = c_chair.get(reverse('decisions:certificate_detail', args=[cert.pk]))
        self.assertContains(r_cert, 'data-cert-tier="BRONZE"')
        self.assertContains(r_cert, 'اعتماد برونزي')
        r_pdf = c_chair.get(reverse('decisions:certificate_pdf_export', args=[cert.pk]))
        self.assertTrue(r_pdf.content.startswith(b'%PDF'))

        anon = Client()
        r_reg1 = anon.get(reverse('public_registry'), {'verify_code': cert.national_registry_code})
        self.assertEqual(r_reg1.context['verify_cert'].pk, cert.pk)
        self.assertContains(r_reg1, 'اعتماد برونزي')
        self.assertContains(r_reg1, 'اعتماد مشروط')

        # ======================================================================
        # PART C: 6-STAGE CONTINUOUS IMPROVEMENT & SURVEILLANCE CYCLE -> AUTO REGISTRY UPGRADE
        # ======================================================================
        # Stage 1: Auto-activated immediately upon Council Decision with 2 structured gaps!
        cycle = ImprovementSurveillanceCycle.objects.get(decision=decision)
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_PLANNING)
        gaps = list(cycle.gap_items.order_by('order_index'))
        self.assertEqual(len(gaps), 2)

        # Stage 2A: University submits Action Plan -> Secretariat approves -> STAGE_2_EXECUTION
        plan_payload = {}
        for g in gaps:
            plan_payload[f'action_{g.pk}'] = f'خطة تنفيذية لإغلاق: {g.gap_description}'
            plan_payload[f'unit_{g.pk}'] = 'مركز التطوير وضمان الجودة'
            plan_payload[f'kpi_{g.pk}'] = 'إغلاق 100% ومطابقة ميدانية'
            plan_payload[f'due_{g.pk}'] = str(date.today() + timedelta(days=60))
        self.assertEqual(
            self._c(self.qo).post(reverse('surveillance:cycle_submit_action_plan', args=[cycle.pk]), plan_payload).status_code,
            302,
        )
        self.assertEqual(
            self._c(self.sec).post(reverse('surveillance:cycle_approve_action_plan', args=[cycle.pk]), {
                'plan_action': 'approve',
                'plan_approval_notes': 'الخطة معتمدة؛ يرجى بدء التنفيذ الميداني.',
            }).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION)

        # Stage 2B: University submits Periodic Progress Report -> STAGE_3_DESK_REVIEW
        prog_payload = {
            'reporting_period': 'تقرير النصف الأول 2026',
            'executive_summary': 'تم تجهيز معمل المحاكاة بالكامل ورفع النشر العلمي.',
        }
        for g in gaps:
            prog_payload[f'progress_{g.pk}'] = 'منجز بنسبة 100%'
            prog_payload[f'pct_{g.pk}'] = '100'
        self.assertEqual(
            self._c(self.qo).post(reverse('surveillance:cycle_submit_progress_report', args=[cycle.pk]), prog_payload).status_code,
            302,
        )

        # Stage 3: Secretariat Desk Review -> Track B (Requires Site Verification Visit) -> STAGE_4_SITE_VISIT
        self.assertEqual(
            self._c(self.sec).post(reverse('surveillance:cycle_desk_review', args=[cycle.pk]), {
                'desk_decision': 'TRACK_B_SITE_VISIT',
                'desk_review_notes': 'التقرير مكتمل ومعتمد مكتبياً؛ يلزم تحقق ميداني من المعمل.',
            }).status_code,
            302,
        )

        # Stage 4: Assign Field Auditor -> Auditor signs COI & submits Verification Report -> STAGE_5
        self.assertEqual(
            self._c(self.sec).post(reverse('surveillance:cycle_assign_site_visit', args=[cycle.pk]), {
                'visit_date': str(date.today() + timedelta(days=7)),
                'auditor_ids': [str(self.auditor.pk)],
                'scope_and_deliverables': 'التحقق الميداني من تشغيل معمل المحاكاة البحثي.',
            }).status_code,
            302,
        )
        self.assertEqual(
            self._c(self.auditor).post(reverse('surveillance:cycle_submit_site_visit_report', args=[cycle.pk]), {
                'coi_declared': '1',
                'field_audit_report': 'تم التحقق ميدانياً: معمل المحاكاة البحثي مجهز ويعمل بكفاءة عالية.',
                'findings_verified_progress': 'إغلاق كامل لجميع الفجوات المرصودة.',
                'compliance_result': SurveillanceVisit.ComplianceStatus.MAINTAINED,
                'recommendations_to_council': 'نوصي برفع الشرط والترقية للاعتماد الكامل بالدرجة الذهبية.',
            }).status_code,
            302,
        )

        # Stage 5: Secretariat Comparative Closure Report (100% Closed) -> Elevates to Board (STAGE_6_BOARD_VOTING)
        closure_payload = {
            'comparative_analysis_summary': 'إغلاق كامل 100% لجميع الفجوات مدعوماً بالتحقق الميداني.',
            'secretariat_recommendation': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL,
            'recommendation_justification': 'نجاح كامل في تنفيذ خطة التحسين.',
        }
        for g in gaps:
            closure_payload[f'closure_{g.pk}'] = SurveillanceGapItem.ClosureStatus.CLOSED_FULLY
            closure_payload[f'sec_note_{g.pk}'] = 'مغلق بالكامل وموثق ميدانياً'
        self.assertEqual(
            self._c(self.secgen).post(reverse('surveillance:cycle_submit_closure_report', args=[cycle.pk]), closure_payload).status_code,
            302,
        )

        # Stage 6 Gate Check: Chairman CANNOT decide before Board Meeting & Secret Ballot (403!)
        self.assertEqual(
            c_chair.post(reverse('surveillance:cycle_final_decision', args=[cycle.pk]), {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL,
            }).status_code,
            403,
        )

        # Stage 6: Chairman dockets cycle in formal Council Meeting -> Board votes -> Chairman ends session
        self.assertEqual(
            c_chair.post(reverse('surveillance:cycle_docket_board', args=[cycle.pk]), {
                'meeting_date': str(date.today()),
                'member_ids': [str(self.bm1.pk), str(self.bm2.pk), str(self.bm3.pk)],
            }).status_code,
            302,
        )
        cycle.refresh_from_db()
        imp_meeting = cycle.docketed_meeting
        imp_ballot = cycle.docketed_ballot
        for bm in (self.bm1, self.bm2, self.bm3):
            self._c(bm).post(reverse('decisions:phase3_accept_invite', args=[imp_meeting.pk]))
        c_chair.post(reverse('decisions:phase3_start_session', args=[imp_meeting.pk]))
        for voter in (self.chairman, self.bm1, self.bm2, self.bm3):
            self._c(voter).post(reverse('decisions:phase3_cast_vote', args=[imp_ballot.pk]), {
                'vote_choice': 'FULL',
            })
        c_chair.post(reverse('decisions:phase3_end_session', args=[imp_meeting.pk]))

        # Stage 6 Final Decision: UPGRADE_TO_FULL + Upgrade Tier to GOLD -> Auto-updates National Registry!
        r_stage6 = c_chair.post(reverse('surveillance:cycle_final_decision', args=[cycle.pk]), {
            'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL,
            'accreditation_tier': AccreditationTier.GOLD,
            'final_decree_number': 'DEC-IMP-UPGRADE-GOLD-2026',
            'final_decision_notes': 'رفع الشرط والترقية للاعتماد الكامل والدرجة الذهبية بعد إغلاق 100% من الفجوات.',
        })
        self.assertEqual(r_stage6.status_code, 302)

        decision.refresh_from_db()
        cert.refresh_from_db()
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED)
        self.assertEqual(decision.decision_type, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertEqual(decision.accreditation_tier, AccreditationTier.GOLD)
        self.assertEqual(cert.status, AccreditationCertificate.CertificateStatus.ACTIVE)
        self.assertTrue(cert.is_published_in_registry)

        # Verify Public National Registry & QR Page AUTOMATICALLY reflect FULL ACCREDITATION + GOLD SEAL!
        r_reg2 = anon.get(reverse('public_registry'), {'verify_code': cert.national_registry_code})
        self.assertEqual(r_reg2.status_code, 200)
        self.assertContains(r_reg2, 'شهادة اعتماد أكاديمي رسمية سارية ونافذة المفعول')
        self.assertContains(r_reg2, 'اعتماد ذهبي')
        self.assertContains(r_reg2, 'data-seal-tier="GOLD"')

        r_qr2 = anon.get(reverse('decisions:verify_certificate_public', args=[cert.certificate_uuid]))
        self.assertContains(r_qr2, 'منح الاعتماد الكامل')
        self.assertContains(r_qr2, 'اعتماد ذهبي')
        self.assertContains(r_qr2, 'data-seal-tier="GOLD"')
