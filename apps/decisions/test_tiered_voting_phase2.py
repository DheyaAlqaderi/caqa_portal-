"""
Phase 2 Verification Suite — Tiered Voting UI, Session Results Report & Decision Issuance:
  1. Starting a session with an Evaluation Dossier opens a TIERED_ACCREDITATION secret ballot.
  2. Meeting room & Board Member Hub display all 5 tiers (Gold/Silver/Bronze/Good/Denied) + notes/recommendations.
  3. Ending the session renders exact percentages, winning tier, and anonymized member notes/recommendations
     in both the Meeting Room and the Printable Session Results Report (/results-report/).
  4. Strict RBAC blocks uninvited/non-council users (403) from the Session Results Report.
  5. Chairman issues Final Accreditation Decision preserving winning/chosen AccreditationTier.
"""
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType, ApplicationStatus
from apps.decisions.models import (
    AccreditationDecision,
    AccreditationTier,
    CouncilBallot,
    CouncilEvaluationDossier,
    CouncilMeeting,
)
from apps.institutions.models import Institution


class TieredVotingPhase2UITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.chairman = User.objects.create_user(
            username='chair_tv2', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
            first_name='رئيس', last_name='المجلس',
        )
        cls.bm1 = User.objects.create_user(
            username='bm1_tv2', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='د. سليم', last_name='العضو',
        )
        cls.bm2 = User.objects.create_user(
            username='bm2_tv2', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='د. نادية', last_name='العضوة',
        )
        cls.bm3 = User.objects.create_user(
            username='bm3_tv2', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='د. عادل', last_name='العضو',
        )
        cls.bm4 = User.objects.create_user(
            username='bm4_tv2', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='د. هدى', last_name='العضوة',
        )
        cls.outsider = User.objects.create_user(
            username='outsider_tv2', password='TestPassword123!', role='PUBLIC_VERIFIER',
        )
        cls.inst = Institution.objects.create(
            name='جامعة المستقبل اليمنية', code='UNI-TV2', governorate='عدن',
        )
        cls.applicant = User.objects.create_user(
            username='qo_tv2', password='TestPassword123!', role='INSTITUTION_OFFICER',
            institution=cls.inst,
        )
        cls.app = AccreditationApplication.objects.create(
            institution=cls.inst,
            applicant_user=cls.applicant,
            track=AccreditationTrackType.INSTITUTIONAL,
            application_number='CAQA-TV2-2026-0001',
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
        )
        cls.dossier = CouncilEvaluationDossier.objects.create(
            application=cls.app,
            dossier_number='DOSS-TV2-0001',
            title='ملف التقييم الجامع — جامعة المستقبل اليمنية',
            status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN,
            dg_eval_sent=True,
            dg_acc_sent=True,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_tiered_voting_ui_session_results_report_and_decision_tier(self):
        # 1. Chairman creates meeting embedding dossier
        c_chair = self._c(self.chairman)
        r_create = c_chair.post(reverse('decisions:phase3_meeting_create'), {
            'meeting_number': 'جلسة-تقييم-متدرج-01',
            'meeting_date': str(date.today()),
            'quorum_required': '4',
            'dossier_ids': [str(self.dossier.pk)],
        })
        self.assertEqual(r_create.status_code, 302)
        meeting = CouncilMeeting.objects.get(meeting_number='جلسة-تقييم-متدرج-01')

        # 2. Invite 4 Board Members & all 4 accept -> Quorum met (5/4 including Chairman)
        c_chair.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {
            'member_ids': [str(u.pk) for u in (self.bm1, self.bm2, self.bm3, self.bm4)],
        })
        for bm in (self.bm1, self.bm2, self.bm3, self.bm4):
            self._c(bm).post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))

        # 3. Start session -> opens TIERED_ACCREDITATION secret ballot automatically
        r_start = c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        self.assertEqual(r_start.status_code, 302)
        ballot = CouncilBallot.objects.get(meeting=meeting, application=self.app)
        self.assertEqual(ballot.ballot_scheme, CouncilBallot.BallotScheme.TIERED_ACCREDITATION)
        self.assertTrue(ballot.is_tiered)

        # 4. Meeting Room & Board Member Hub display all 5 tiered options
        r_room = self._c(self.bm1).get(reverse('decisions:phase3_meeting_room', args=[meeting.pk]))
        self.assertEqual(r_room.status_code, 200)
        html_room = r_room.content.decode('utf-8')
        for label in ('تصويت ذهبي', 'تصويت فضي', 'تصويت برونزي', 'جيد', 'لا يوافق'):
            self.assertIn(label, html_room)

        r_hub = self._c(self.bm1).get(reverse('decisions:board_member_hub') + '?section=2')
        self.assertEqual(r_hub.status_code, 200)
        self.assertIn('تصويت ذهبي', r_hub.content.decode('utf-8'))

        # 5. Cast 5 votes: 2 SILVER (40%), 1 GOLD (20%), 1 BRONZE (20%), 1 DENIED (20%) with notes/recs
        votes = [
            (self.chairman, 'SILVER', 'مستوى جودة متميز', 'تعزيز النشر الدولي'),
            (self.bm1, 'SILVER', 'معامل متطورة وبرامج حديثة', 'رفع نسبة أعضاء هيئة التدريس المتفرغين'),
            (self.bm2, 'GOLD', 'التزام كامل بمعايير الجودة', ''),
            (self.bm3, 'BRONZE', 'حاجة لتحديث المكتبة الرقمية', 'خطة تطوير خلال 6 أشهر'),
            (self.bm4, 'DENIED', 'نقص في بعض شواهد التدريب السريري', 'استيفاء الشواهد أولاً'),
        ]
        for voter, ch, note, rec in votes:
            r_v = self._c(voter).post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {
                'vote_choice': ch,
                'abstain_justification': note,
                'voter_recommendations': rec,
            })
            self.assertEqual(r_v.status_code, 302)

        # 6. Chairman ends session -> tallies exact percentages & winning tier = SILVER
        r_end = c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        self.assertEqual(r_end.status_code, 302)
        ballot.refresh_from_db()
        self.assertEqual(ballot.winning_tier, AccreditationTier.SILVER)
        self.assertEqual(ballot.final_result, 'TIER_SILVER_APPROVED')

        # 7. Session Results Report renders exact percentages, winning tier, anonymized notes/recs
        report_url = reverse('decisions:phase3_session_results_report', args=[meeting.pk])
        self.assertEqual(self._c(self.outsider).get(report_url).status_code, 403)
        r_rep = c_chair.get(report_url)
        self.assertEqual(r_rep.status_code, 200)
        rep_html = r_rep.content.decode('utf-8')
        self.assertIn('40.0%', rep_html)
        self.assertIn('20.0%', rep_html)
        self.assertIn('اعتماد فضي', rep_html)
        self.assertIn('تعزيز النشر الدولي', rep_html)
        self.assertIn('رفع نسبة أعضاء هيئة التدريس المتفرغين', rep_html)
        self.assertNotIn('د. سليم العضو', rep_html)  # Secret vote anonymity preserved!

        # 8. Chairman issues Final Decision (auto-inheriting or explicitly confirming SILVER tier)
        r_dec = c_chair.post(reverse('decisions:phase3_issue_decision', args=[self.app.pk]), {
            'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            'accreditation_tier': AccreditationTier.SILVER,
            'decree_number': 'قرار-فضي-2026-01',
            'validity_years': '5',
            'legal_justifications': 'بناءً على تصويت أغلبية المجلس بالدرجة الفضية (40%).',
            'corrective_requirements': 'تعزيز النشر الدولي وتطوير المكتبة الرقمية',
        })
        self.assertEqual(r_dec.status_code, 302)
        dec = AccreditationDecision.objects.get(application=self.app)
        self.assertEqual(dec.accreditation_tier, AccreditationTier.SILVER)
        self.assertEqual(dec.certificate.accreditation_tier, AccreditationTier.SILVER)

        # Verify results report & meeting room reflect the issued tiered decision + certificate link
        r_rep_after = c_chair.get(report_url)
        self.assertContains(r_rep_after, 'قرار-فضي-2026-01')
        self.assertContains(r_rep_after, 'اعتماد فضي')
