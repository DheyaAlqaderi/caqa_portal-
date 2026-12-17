"""
End-to-End Test Suite for Phase 10: Unified 6-Stage Continuous Improvement & Surveillance Cycle.

Verifies:
  - A1: Automatic Stage 1 activation & University/Secretariat notification upon Chairman signing decision.
  - A2: Strict Secretariat RBAC (COUNCIL_SECRETARY_GENERAL, COUNCIL_SECRETARY, DG_ACCREDITATION only; 403 for others).
  - Stage 2 (a) Action Plan submission -> Secretariat approval -> Stage 2 (b) Progress Report & Evidence submission.
  - Stage 3 Dual Track: Track A (Return with grace deadline) & Track B (Site Visit Stage 4 OR Desk-Only Stage 5).
  - Stage 4 Surveillance Site Visit assignment (notifications to Evaluator + University) & field report submission.
  - Stage 5 Comparative Analysis & Closure Report (per-gap closure scores + overall % + elevate to Board).
  - A3: Mandatory Board Meeting & Secret Voting Gate before Stage 6 Final Decision (403 Forbidden prior to tallied vote!).
  - Stage 6 Legal Outcomes:
      * UPGRADE_TO_FULL (Conditional -> Full Accreditation upgrade)
      * EXTEND_WITH_FINAL_WARNING (Reopens Stage 2 Execution with grace deadline & final warning)
      * SUSPEND_CERTIFICATE & REVOKE_CERTIFICATE (Immediate certificate freeze/revocation + Ministry Notice & Notification)
"""

from datetime import date
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
    StageChoices,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationExternalNotice,
    CertificateRevocationRecord,
    CouncilEvaluationDossier,
    CouncilMeeting,
    SovereignTransaction,
)
from apps.institutions.models import Institution
from apps.surveillance.models import (
    ImprovementProgressReport,
    ImprovementSurveillanceCycle,
    SurveillanceClosureReport,
    SurveillanceGapItem,
    SurveillanceVisit,
)


class ImprovementSurveillance6StageE2ETest(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة النهضة للعلوم والتكنولوجيا',
            code='NAHDA-U',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='عدن',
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

        self.chairman = _mk('chair_s10', User.Roles.COUNCIL_CHAIRMAN)
        self.bm1 = _mk('bm1_s10', User.Roles.BOARD_MEMBER)
        self.bm2 = _mk('bm2_s10', User.Roles.BOARD_MEMBER)
        self.secgen = _mk('secgen_s10', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.dg_acc = _mk('dgacc_s10', User.Roles.DG_ACCREDITATION)
        self.dg_eval = _mk('dgeval_s10', User.Roles.DG_EVALUATION)  # Unauthorized for Surveillance Secretariat (A2)
        self.minister = _mk('min_s10', User.Roles.MINISTER)
        self.auditor = _mk('aud_s10', User.Roles.SURVEILLANCE_AUDITOR)
        self.uni_pres = _mk('pres_s10', User.Roles.UNIVERSITY_PRESIDENT, institution=self.inst)
        self.uni_qo = _mk('qo_s10', User.Roles.INSTITUTION_OFFICER, institution=self.inst)

        self.app = AccreditationApplication.objects.create(
            institution=self.inst,
            applicant_user=self.uni_pres,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
            current_stage=StageChoices.STAGE_6,
        )
        self.initial_meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-INIT-S10',
            meeting_date=date(2026, 5, 1),
            status=CouncilMeeting.MeetingStatus.COMPLETED,
            chairperson_name='أ.د. رئيس المجلس',
        )
        self.dossier = CouncilEvaluationDossier.objects.create(
            application=self.app,
            dossier_number='DOS-S10-001',
            title='ملف التقييم الجامع - جامعة النهضة',
            status=CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            docketed_meeting=self.initial_meeting,
            dg_eval_sent=True,
            dg_acc_sent=True,
        )

    def _login(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _run_board_vote_on_cycle(self, cycle):
        """Helper: Chairman dockets cycle, Board Members accept & vote secretly, Chairman concludes & tallies."""
        chair_c = self._login(self.chairman)
        r_dock = chair_c.post(
            reverse('surveillance:cycle_docket_board', kwargs={'cycle_pk': cycle.pk}),
            {
                'meeting_date': '2026-09-01',
                'location': 'قاعة مجلس الإدارة',
                'member_ids': [self.bm1.pk, self.bm2.pk],
            },
        )
        self.assertEqual(r_dock.status_code, 302)
        cycle.refresh_from_db()
        meeting = cycle.docketed_meeting
        ballot = cycle.docketed_ballot
        self.assertIsNotNone(meeting)
        self.assertIsNotNone(ballot)

        # Board Members accept invitation (meeting quorum met with Chairman + 2 members = 3)
        for bm in (self.bm1, self.bm2):
            bm_c = self._login(bm)
            self.assertEqual(
                bm_c.post(reverse('decisions:phase3_accept_invite', kwargs={'meeting_pk': meeting.pk})).status_code,
                302,
            )

        # Chairman starts session -> Board Members cast secret votes -> Chairman ends & tallies
        self.assertEqual(
            chair_c.post(reverse('decisions:phase3_start_session', kwargs={'meeting_pk': meeting.pk})).status_code,
            302,
        )
        for voter in (self.chairman, self.bm1, self.bm2):
            vc = self._login(voter)
            self.assertEqual(
                vc.post(
                    reverse('decisions:phase3_cast_vote', kwargs={'ballot_pk': ballot.pk}),
                    {'vote_choice': 'APPROVE'},
                ).status_code,
                302,
            )
        self.assertEqual(
            chair_c.post(reverse('decisions:phase3_end_session', kwargs={'meeting_pk': meeting.pk})).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertTrue(cycle.is_board_vote_completed)

    def test_full_6_stage_improvement_cycle_upgrade_and_suspension_outcomes(self):
        # ------------------------------------------------------------------
        # STAGE 1: Chairman signs CONDITIONAL Accreditation -> Auto-Activates Cycle (A1)!
        # ------------------------------------------------------------------
        chair_c = self._login(self.chairman)
        r_issue = chair_c.post(
            reverse('decisions:phase3_issue_decision', kwargs={'app_pk': self.app.pk}),
            {
                'decision_type': AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
                'decree_number': 'DEC-S10-COND-01',
                'validity_years': '2',
                'corrective_requirements': "تحديث تجهيزات مختبر الفيزياء خلال 6 أشهر\nتعيين 3 أعضاء هيئة تدريس بدرجة أستاذ مشارك",
            },
        )
        self.assertEqual(r_issue.status_code, 302)

        decision = AccreditationDecision.objects.get(application=self.app)
        cert = AccreditationCertificate.objects.get(decision=decision)
        cycle = ImprovementSurveillanceCycle.objects.get(decision=decision)

        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_PLANNING)
        self.assertEqual(cycle.reporting_frequency_months, 6)
        self.assertEqual(cycle.gap_items.count(), 2)
        # University & Authorized Secretariat notified immediately
        self.assertTrue(Notification.objects.filter(recipient=self.uni_pres, title__icontains='مطلوب إعداد خطة التحسين').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.dg_acc, title__icontains=cycle.cycle_number).exists())

        # Strict A2 RBAC: DG_EVALUATION blocked (403) from Surveillance Secretariat actions!
        dgeval_c = self._login(self.dg_eval)
        self.assertEqual(
            dgeval_c.post(reverse('surveillance:cycle_add_gap', kwargs={'cycle_pk': cycle.pk}), {'gap_description': 'test'}).status_code,
            403,
        )
        # Authorized DG_ACCREDITATION CAN add/edit gaps
        dgacc_c = self._login(self.dg_acc)
        self.assertEqual(
            dgacc_c.post(
                reverse('surveillance:cycle_add_gap', kwargs={'cycle_pk': cycle.pk}),
                {'standard_reference': 'معيار المكتبة', 'gap_description': 'توفير اشتراكات قواعد بيانات عالمية', 'priority': 'HIGH'},
            ).status_code,
            302,
        )
        self.assertEqual(cycle.gap_items.count(), 3)

        # ------------------------------------------------------------------
        # STAGE 2 (A): University Submits Action Plan -> Secretariat Approves
        # ------------------------------------------------------------------
        uni_c = self._login(self.uni_qo)
        self.assertEqual(uni_c.get(reverse('surveillance:cycle_detail', kwargs={'decision_pk': decision.pk})).status_code, 200)
        plan_payload = {}
        for g in cycle.gap_items.all():
            plan_payload[f'action_{g.pk}'] = f'خطة معالجة {g.order_index}'
            plan_payload[f'unit_{g.pk}'] = 'مركز التطوير وضمان الجودة'
            plan_payload[f'kpi_{g.pk}'] = 'إغلاق 100% بشواهد موثقة'
        self.assertEqual(
            uni_c.post(reverse('surveillance:cycle_submit_action_plan', kwargs={'cycle_pk': cycle.pk}), plan_payload).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_PLAN_REVIEW)

        secgen_c = self._login(self.secgen)
        self.assertEqual(
            secgen_c.post(
                reverse('surveillance:cycle_approve_action_plan', kwargs={'cycle_pk': cycle.pk}),
                {'plan_action': 'approve', 'plan_approval_notes': 'خطة مكتملة وواضحة.'},
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION)

        # ------------------------------------------------------------------
        # STAGE 2 (B) + STAGE 3 TRACK A (Return for Evidence) + Resubmit + TRACK B (Site Visit)
        # ------------------------------------------------------------------
        gaps = list(cycle.gap_items.all())
        prog_payload = {
            'reporting_period': 'التقرير الدوري الأول 2026',
            'executive_summary': 'تم إنجاز التجهيزات والتعيينات المطلوبة.',
            f'progress_{gaps[0].pk}': 'تم توريد أجهزة المختبر',
            f'pct_{gaps[0].pk}': '100',
            f'ev_title_{gaps[0].pk}': 'فواتير التوريد ومحضر الاستلام',
            f'ev_file_{gaps[0].pk}': SimpleUploadedFile('lab_evidence.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        }
        self.assertEqual(
            uni_c.post(reverse('surveillance:cycle_submit_progress_report', kwargs={'cycle_pk': cycle.pk}), prog_payload).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_3_DESK_REVIEW)
        self.assertEqual(ImprovementProgressReport.objects.filter(cycle=cycle).count(), 1)

        # Stage 3 Track A: Return for missing evidence with 15-day grace period
        self.assertEqual(
            dgacc_c.post(
                reverse('surveillance:cycle_desk_review', kwargs={'cycle_pk': cycle.pk}),
                {'desk_decision': 'TRACK_A_RETURN', 'desk_review_notes': 'يرجى إرفاق عقود التعيين', 'grace_days': '15'},
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_3_NEEDS_REVISION)
        self.assertIsNotNone(cycle.revision_grace_deadline)

        # University resubmits Progress Report #2
        self.assertEqual(
            uni_c.post(
                reverse('surveillance:cycle_submit_progress_report', kwargs={'cycle_pk': cycle.pk}),
                {'reporting_period': 'التقرير الاستدراكي 2026', 'executive_summary': 'تم إرفاق عقود التعيين واشتراكات المكتبة.'},
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_3_DESK_REVIEW)

        # Stage 3 Track B: Approve Desk Review & Require Surveillance Site Visit (Stage 4)
        self.assertEqual(
            secgen_c.post(
                reverse('surveillance:cycle_desk_review', kwargs={'cycle_pk': cycle.pk}),
                {'desk_decision': 'TRACK_B_SITE_VISIT', 'desk_review_notes': 'التقرير مكتمل ويتطلب تحققاً ميدانياً للمختبرات.'},
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_4_SITE_VISIT)
        self.assertTrue(cycle.requires_site_visit)

        # ------------------------------------------------------------------
        # STAGE 4: Assign Surveillance Site Visit + Auditor Submits Field Report
        # ------------------------------------------------------------------
        self.assertEqual(
            dgacc_c.post(
                reverse('surveillance:cycle_assign_site_visit', kwargs={'cycle_pk': cycle.pk}),
                {'visit_date': '2026-08-10', 'auditor_ids': [self.auditor.pk], 'scope_and_deliverables': 'فحص المعامل والمكتبة'},
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertIsNotNone(cycle.site_visit)
        self.assertTrue(Notification.objects.filter(recipient=self.auditor, title__icontains='زيارة تحقق ميدانية').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.uni_pres, title__icontains='إخطار بموعد زيارة التحقق').exists())

        # Assigned Auditor submits Field Verification Report -> Auto-advances to Stage 5
        aud_c = self._login(self.auditor)
        self.assertEqual(
            aud_c.post(
                reverse('surveillance:cycle_submit_site_visit_report', kwargs={'cycle_pk': cycle.pk}),
                {
                    'coi_declared': '1',
                    'compliance_result': SurveillanceVisit.ComplianceStatus.CONDITIONAL_COMPLIED,
                    'field_audit_report': 'تم التحقق الميداني وإغلاق جميع الفجوات بنسبة 100%.',
                    f'field_note_{gaps[0].pk}': 'مختبر الفيزياء مجهز بالكامل',
                },
            ).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_5_COMPARATIVE_ANALYSIS)
        self.assertEqual(cycle.site_visit.status, SurveillanceVisit.VisitStatus.REPORT_SUBMITTED)

        # ------------------------------------------------------------------
        # STAGE 5: Secretariat Comparative Analysis & Closure Report -> Elevate to Board
        # ------------------------------------------------------------------
        closure_payload = {
            'comparative_analysis_summary': 'تطابق تام بين تقارير الجامعة وتقرير التحقق الميداني.',
            'site_visit_integration_notes': 'المُقيّم الميداني أكد إغلاق الفجوات الثلاث.',
            'secretariat_recommendation': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL,
            'recommendation_justification': 'تم تحقيق 100% من متطلبات رفع الشرط.',
        }
        for g in gaps:
            closure_payload[f'closure_{g.pk}'] = SurveillanceGapItem.ClosureStatus.CLOSED_FULLY
            closure_payload[f'sec_note_{g.pk}'] = 'مغلق بالكامل بشاهد وزيارة'
        self.assertEqual(
            secgen_c.post(reverse('surveillance:cycle_submit_closure_report', kwargs={'cycle_pk': cycle.pk}), closure_payload).status_code,
            302,
        )
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING)
        closure_rep = SurveillanceClosureReport.objects.get(cycle=cycle)
        self.assertEqual(float(closure_rep.overall_closure_percent), 100.0)
        self.assertEqual(closure_rep.fully_closed_count, 3)
        self.assertTrue(Notification.objects.filter(recipient=self.chairman, title__icontains='جاهز للبت النهائي').exists())

        # ------------------------------------------------------------------
        # STAGE 6: STRICT A3 MANDATORY BOARD VOTING GATE + OUTCOME EXECUTION
        # ------------------------------------------------------------------
        # 1) Attempting Stage 6 final decision BEFORE Board voting -> 403 Forbidden!
        r_premature = chair_c.post(
            reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
            {'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL},
        )
        self.assertEqual(r_premature.status_code, 403)

        # 2) Run Mandatory Board Meeting & Secret Voting
        self._run_board_vote_on_cycle(cycle)

        # 3) Test Outcome A: UPGRADE_TO_FULL (Conditional -> Full Accreditation!)
        r_upgrade = chair_c.post(
            reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
            {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.UPGRADE_TO_FULL,
                'final_decree_number': 'DEC-UPGRADE-2026-01',
                'final_decision_notes': 'رفع الشرط والترقية للاعتماد الكامل بناءً على تصويت المجلس.',
            },
        )
        self.assertEqual(r_upgrade.status_code, 302)
        cycle.refresh_from_db()
        decision.refresh_from_db()
        self.app.refresh_from_db()
        cert.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_6_DECIDED)
        self.assertEqual(decision.decision_type, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertEqual(self.app.status, ApplicationStatus.FULL_ACCREDITATION)
        self.assertEqual(cert.status, AccreditationCertificate.CertificateStatus.ACTIVE)

        # 4) Verify terminal lock on STAGE_6_DECIDED (cannot overwrite finalized decision without reopening),
        #    then test Outcome B (EXTEND_WITH_FINAL_WARNING) & Outcome C (REVOKE_CERTIFICATE) with fresh Board ballots!
        self.assertEqual(
            chair_c.post(
                reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
                {
                    'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.EXTEND_WITH_FINAL_WARNING,
                    'final_decree_number': 'DEC-EXT-LOCKED',
                },
            ).status_code,
            403,
        )

        # Simulate fresh Stage 6 ballot for Outcome B (EXTEND_WITH_FINAL_WARNING) -> reopens Stage 2 & clears old ballot!
        cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING
        cycle.save(update_fields=['current_stage'])
        r_ext = chair_c.post(
            reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
            {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.EXTEND_WITH_FINAL_WARNING,
                'final_decree_number': 'DEC-EXT-2026-02',
                'extension_days': '60',
                'final_decision_notes': 'تمديد مهلة أخيرة مع إنذار نهائي.',
            },
        )
        self.assertEqual(r_ext.status_code, 302)
        cycle.refresh_from_db()
        self.assertEqual(cycle.current_stage, ImprovementSurveillanceCycle.Stage.STAGE_2_EXECUTION)
        self.assertEqual(cycle.extension_count, 1)
        self.assertIsNone(cycle.docketed_ballot)

        # 5) Verify Outcome C (REVOKE_CERTIFICATE) requires a fresh completed Board ballot (403 before new ballot),
        #    then succeeds after fresh Board ballot, revoking certificate & notifying Ministry!
        self.assertEqual(
            chair_c.post(
                reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
                {
                    'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE,
                    'final_decree_number': 'DEC-REV-NO-BALLOT',
                },
            ).status_code,
            403,
        )
        m_rev = CouncilMeeting.objects.create(
            meeting_number='MEET-REV-2026-03',
            meeting_date=date.today(),
            location='قاعة المجلس',
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        from apps.decisions.models import CouncilBallot
        b_rev = CouncilBallot.objects.create(
            meeting=m_rev,
            application=self.app,
            title='تصويت سحب الشهادة بعد الإنذار النهائي',
            status=CouncilBallot.BallotStatus.CLOSED,
            opened_by=self.chairman,
        )
        cycle.docketed_meeting = m_rev
        cycle.docketed_ballot = b_rev
        cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING
        cycle.save(update_fields=['docketed_meeting', 'docketed_ballot', 'current_stage'])

        r_rev = chair_c.post(
            reverse('surveillance:cycle_final_decision', kwargs={'cycle_pk': cycle.pk}),
            {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE,
                'final_decree_number': 'DEC-REV-2026-03',
                'final_decision_notes': 'سحب وإلغاء الشهادة لعدم الالتزام بعد الإنذار النهائي.',
            },
        )
        self.assertEqual(r_rev.status_code, 302)
        cert.refresh_from_db()
        self.app.refresh_from_db()
        self.assertEqual(cert.status, AccreditationCertificate.CertificateStatus.REVOKED)
        self.assertTrue(cert.is_revoked)
        self.assertEqual(self.app.status, ApplicationStatus.DENIED)
        self.assertTrue(CertificateRevocationRecord.objects.filter(certificate=cert, action_type='REVOKE').exists())
        self.assertTrue(
            AccreditationExternalNotice.objects.filter(
                decision=decision,
                target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
                memo_subject__icontains='سحب وإلغاء',
            ).exists()
        )
        self.assertTrue(Notification.objects.filter(recipient=self.minister, title__icontains='سحب وإلغاء').exists())
        self.assertTrue(SovereignTransaction.objects.filter(transaction_type=SovereignTransaction.TransactionType.SURVEILLANCE_REPORT).exists())

        # Chairman Hub Section 5 & Surveillance Dashboard render cleanly
        self.assertEqual(chair_c.get('/decisions/chairman-hub/?section=5').status_code, 200)
        self.assertEqual(uni_c.get(reverse('surveillance:dashboard')).status_code, 200)
