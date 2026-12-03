"""
Automated Test Suite for Phase 8: Council Chairman (6 Sections) & Board Member (4 Sections) Hubs
================================================================================================
Verifies:
- Strict RBAC separation (403 between Chairman Hub and Board Member Hub & non-board roles).
- Portal auto-routing (/portal/council/) for Chairman vs Board Member.
- Full Hub-driven meeting lifecycle: Dossier intake -> Meeting creation -> Invitations ->
  Member acceptance (quorum) -> Start session -> Secret voting -> End session -> Final Decision & QR.
- NEW Section 5: Continuous Improvement Plans & Annual Monitoring Reports follow-up and official
  Chairman Council decisions + notifications to University, Secretary General, and Secretariat.
- Section 4 Policy approval.
"""
from datetime import date
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.surveillance.models import ContinuousImprovementPlan, AnnualMonitoringReport
from apps.decisions.models import (
    CouncilEvaluationDossier,
    CouncilMeeting,
    CouncilBallot,
    CouncilSecretVote,
    AccreditationDecision,
    AccreditationCertificate,
    CouncilPolicy,
)


class CouncilChairmanAndBoardMemberHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة العلوم الحديثة',
            code='MOD-CNCL-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.SINGLE_COLLEGE,
            governorate='صنعاء',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الهندسة وتقنية المعلومات')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس ذكاء اصطناعي', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير الذكاء الاصطناعي',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.chairman = self._mk_user('ch_hub_user', User.Roles.COUNCIL_CHAIRMAN)
        self.bm1 = self._mk_user('bm1_hub_user', User.Roles.BOARD_MEMBER)
        self.bm2 = self._mk_user('bm2_hub_user', User.Roles.COUNCIL_VICE_CHAIRMAN)
        self.secgen = self._mk_user('sg_cncl_peer', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.secretary = self._mk_user('sec_cncl_peer', User.Roles.COUNCIL_SECRETARY)
        self.uni_pres = self._mk_user('pres_cncl_peer', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.uni_qo = self._mk_user('qo_cncl_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_chairman_6_sections_and_board_member_4_sections_full_governance_and_improvement_plans(self):
        # 1. Strict RBAC Separation
        self.client.force_login(self.bm1)
        self.assertEqual(self.client.get(reverse('decisions:chairman_hub')).status_code, 403)
        self.client.force_login(self.chairman)
        self.assertEqual(self.client.get(reverse('decisions:board_member_hub')).status_code, 403)
        self.client.force_login(self.secretary)
        self.assertEqual(self.client.get(reverse('decisions:chairman_hub')).status_code, 403)
        self.assertEqual(self.client.get(reverse('decisions:board_member_hub')).status_code, 403)

        # 2. Portal auto-routing & All Sections HTTP 200
        self.client.force_login(self.chairman)
        self.assertEqual(self.client.get(reverse('portal:council_dashboard')).status_code, 200)
        for sec in range(1, 7):
            self.assertEqual(self.client.get(f"{reverse('decisions:chairman_hub')}?section={sec}").status_code, 200)

        self.client.force_login(self.bm1)
        self.assertEqual(self.client.get(reverse('portal:council_dashboard')).status_code, 200)
        for sec in range(1, 5):
            self.assertEqual(self.client.get(f"{reverse('decisions:board_member_hub')}?section={sec}").status_code, 200)

        # 3. Full Hub-Driven Session -> Voting -> Final Decision & Certificate QR
        app = AccreditationApplication.objects.create(
            application_number='CAQA-CNCL-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.FINAL_REPORT_READY,
        )
        dossier = CouncilEvaluationDossier.objects.create(
            application=app,
            dossier_number='DOSSIER-CNCL-2026-01',
            title='ملف التقييم الجامع — جامعة العلوم الحديثة',
            dg_acc_sent=True,
            dg_eval_sent=True,
            status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN,
        )

        # Chairman creates meeting with dossier
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse('decisions:phase3_meeting_create'),
            {
                'meeting_number': 'MTG-HUB-2026-01',
                'meeting_date': str(date.today()),
                'location': 'قاعة مجلس الاعتماد الرئيسية',
                'quorum_required': '2',
                'dossier_ids': [str(dossier.pk)],
            },
        )
        self.assertEqual(resp.status_code, 302)
        meeting = CouncilMeeting.objects.get(meeting_number='MTG-HUB-2026-01')

        # Chairman invites 2 Board Members from Section 2
        resp = self.client.post(
            reverse('decisions:phase3_invite_members', kwargs={'meeting_pk': meeting.pk}),
            {'member_ids': [str(self.bm1.pk), str(self.bm2.pk)], 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=2')

        # Board Members accept invitations from Board Member Hub Section 1
        for bm in [self.bm1, self.bm2]:
            self.client.force_login(bm)
            resp = self.client.post(
                reverse('decisions:phase3_accept_invite', kwargs={'meeting_pk': meeting.pk}),
                {'from_hub': '1'},
            )
            self.assertRedirects(resp, '/decisions/board-member-hub/?section=1')

        # Chairman starts session from Section 2
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse('decisions:phase3_start_session', kwargs={'meeting_pk': meeting.pk}),
            {'from_hub': '1'},
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=2')
        ballot = CouncilBallot.objects.get(meeting=meeting, application=app)

        # Board Members cast secret votes from Board Member Hub Section 2
        for bm in [self.bm1, self.bm2]:
            self.client.force_login(bm)
            resp = self.client.post(
                reverse('decisions:phase3_cast_vote', kwargs={'ballot_pk': ballot.pk}),
                {'vote_choice': CouncilSecretVote.VoteChoice.APPROVE, 'from_hub': '1'},
            )
            self.assertRedirects(resp, '/decisions/board-member-hub/?section=2')

        # Chairman ends session & issues Final Decision + QR Certificate from Section 3
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse('decisions:phase3_end_session', kwargs={'meeting_pk': meeting.pk}),
            {'from_hub': '1'},
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=3')

        resp = self.client.post(
            reverse('decisions:phase3_issue_decision', kwargs={'app_pk': app.pk}),
            {
                'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                'decree_number': 'DEC-HUB-2026-01',
                'validity_years': '5',
                'legal_justifications': 'حاز الأغلبية الكاملة لأعضاء المجلس',
                'from_hub': '1',
            },
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=3')
        decision = AccreditationDecision.objects.get(application=app)
        self.assertTrue(AccreditationCertificate.objects.filter(decision=decision).exists())

        # 4. NEW SECTION 5: Continuous Improvement Plan & Annual Monitoring Report Council Decisions!
        plan = ContinuousImprovementPlan.objects.create(
            decision=decision,
            plan_title='خطة التحسين المستمر لبرنامج الذكاء الاصطناعي 2026-2028',
            status=ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL,
            implementation_timeframe='سنتان أكاديميتان',
            corrective_actions_matrix='تحديث مختبرات الذكاء الاصطناعي وزيادة الكادر البحثي',
        )
        annual_rep = AnnualMonitoringReport.objects.create(
            decision=decision,
            year_number=1,
            reporting_period='2026 / 2027',
            progress_summary='تم إنجاز 85% من بنود خطة التحسين المستمر',
            quality_improvements_achieved='تجهيز معملين جديدين وتحديث الخطط الدراسية',
            review_status=AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL,
        )

        # Board Member cannot decide on Improvement Plan or Annual Report (403)
        self.client.force_login(self.bm1)
        self.assertEqual(
            self.client.post(reverse('decisions:chairman_decide_improvement_plan', kwargs={'plan_pk': plan.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse('decisions:chairman_decide_annual_report', kwargs={'report_pk': annual_rep.pk})).status_code,
            403,
        )
        # Board Member CAN study Improvement Plan & Annual Report in Board Member Hub Section 3
        r_bm3 = self.client.get(f"{reverse('decisions:board_member_hub')}?section=3")
        self.assertContains(r_bm3, 'خطة التحسين المستمر لبرنامج الذكاء الاصطناعي')

        # Chairman issues official Council decision on Improvement Plan
        Notification.objects.all().delete()
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse('decisions:chairman_decide_improvement_plan', kwargs={'plan_pk': plan.pk}),
            {
                'plan_decision': ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL,
                'approval_notes': 'تُعتمد خطة التحسين مع رفع تقرير إنجاز نصف سنوي',
            },
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=5')
        plan.refresh_from_db()
        self.assertEqual(plan.status, ContinuousImprovementPlan.PlanStatus.APPROVED_BY_COUNCIL)
        self.assertTrue(plan.is_approved_by_council)
        notif_roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertTrue({User.Roles.UNIVERSITY_PRESIDENT, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.COUNCIL_SECRETARY}.issubset(notif_roles))

        # Chairman issues official Council decision on Annual Monitoring Report
        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('decisions:chairman_decide_annual_report', kwargs={'report_pk': annual_rep.pk}),
            {
                'report_decision': AnnualMonitoringReport.ReviewStatus.SATISFACTORY,
                'council_feedback_comments': 'أداء متميز ويستمر سريان الاعتماد',
            },
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=5')
        annual_rep.refresh_from_db()
        self.assertEqual(annual_rep.review_status, AnnualMonitoringReport.ReviewStatus.SATISFACTORY)
        self.assertIsNotNone(annual_rep.decided_at)

        # 5. Section 4 Policy Approval
        policy = CouncilPolicy.objects.create(
            title='اللائحة الداخلية الجديدة للمجلس',
            council_session_ref='جلسة 12/2026',
            summary='خلاصة اللائحة',
            status=CouncilPolicy.RatificationStatus.DRAFT,
        )
        resp = self.client.post(
            reverse('decisions:chairman_approve_policy', kwargs={'policy_pk': policy.pk}),
            {'policy_action': 'APPROVE'},
        )
        self.assertRedirects(resp, '/decisions/chairman-hub/?section=4')
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.PENDING_RATIFICATION)
