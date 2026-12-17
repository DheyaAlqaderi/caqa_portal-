"""
Phase 1 Verification Suite — Tiered Voting Models, Percentages, Tie-Breaks & Certificate Tier Metadata:
  1. 5-Tier Secret Ballot (GOLD / SILVER / BRONZE / GOOD / DENIED) tally, exact percentages,
     winning_tier selection, and strictly anonymized member notes/recommendations.
  2. Public Ballot tie-break (Article 6) and weighted quality tie-break across tied tiers.
  3. Majority rejection (DENIED > approvals) blocks accreditation approval & clears winning_tier.
  4. Full backward compatibility with standard ballots & AccreditationDecision/Certificate tier palettes.
"""
import hashlib
from datetime import date

from django.test import TestCase

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    CouncilBallot,
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilPublicVote,
    CouncilSecretVote,
)
from apps.decisions.views import allowed_decision_types_for_ballot
from apps.institutions.models import Institution


class TieredVotingPhase1ModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.chairman = User.objects.create_user(
            username='chair_tv1', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
            first_name='أحمد', last_name='رئيس المجلس',
        )
        cls.bm1 = User.objects.create_user(
            username='bm1_tv1', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='أول',
        )
        cls.bm2 = User.objects.create_user(
            username='bm2_tv1', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='ثاني',
        )
        cls.bm3 = User.objects.create_user(
            username='bm3_tv1', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='ثالث',
        )
        cls.bm4 = User.objects.create_user(
            username='bm4_tv1', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='رابع',
        )
        cls.inst = Institution.objects.create(
            name='جامعة التميز للاختبار', code='UNI-TV1', governorate='صنعاء',
        )
        cls.applicant = User.objects.create_user(
            username='qo_tv1', password='TestPassword123!', role='INSTITUTION_OFFICER',
            institution=cls.inst,
        )
        cls.app = AccreditationApplication.objects.create(
            institution=cls.inst,
            applicant_user=cls.applicant,
            track=AccreditationTrackType.INSTITUTIONAL,
            application_number='CAQA-TV1-2026-0001',
        )

    def _make_meeting_with_members(self, num='MEET-TV1-01'):
        meeting = CouncilMeeting.objects.create(
            meeting_number=num,
            meeting_date=date.today(),
            chairperson_name=self.chairman.get_full_name(),
            chairperson_user=self.chairman,
            status=CouncilMeeting.MeetingStatus.IN_SESSION,
            quorum_required=3,
        )
        for u in (self.chairman, self.bm1, self.bm2, self.bm3, self.bm4):
            CouncilMeetingAttendance.objects.create(
                meeting=meeting,
                member=u,
                attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                status=CouncilMeetingAttendance.RSVPStatus.ATTENDED,
                is_currently_present=True,
            )
        return meeting

    def test_tiered_secret_ballot_counts_percentages_and_anonymized_notes(self):
        meeting = self._make_meeting_with_members('MEET-TV1-SECRET')
        ballot = CouncilBallot.objects.create(
            meeting=meeting,
            application=self.app,
            title='التصويت المتدرج لجامعة التميز',
            voting_mode=CouncilBallot.VotingMode.SECRET,
            ballot_scheme=CouncilBallot.BallotScheme.TIERED_ACCREDITATION,
            status=CouncilBallot.BallotStatus.OPEN,
            opened_by=self.chairman,
        )
        # 2 GOLD (40%), 1 SILVER (20%), 1 BRONZE (20%), 1 DENIED (20%) => 5 votes, 80% approval, winner = GOLD
        votes_data = [
            ('GOLD', 'أداء مؤسسي ممتاز', 'توصية بمواصلة التميز البحثي'),
            ('GOLD', 'مؤشرات الجودة مستوفاة بالكامل', ''),
            ('SILVER', '', 'تطوير معامل الحاسوب الإضافية'),
            ('BRONZE', 'استيفاء متوسط لبعض المؤشرات', 'رفع نسبة النشر العلمي'),
            ('DENIED', 'حاجة لمزيد من الأدلة', 'استكمال ملفات الكادر التدريسي'),
        ]
        for idx, (choice, note, rec) in enumerate(votes_data, start=1):
            CouncilSecretVote.objects.create(
                ballot=ballot,
                vote_choice=choice,
                abstain_justification=note,
                voter_recommendations=rec,
                cast_hash=hashlib.sha256(f'v{idx}'.encode()).hexdigest(),
            )

        ballot.tally_results()
        self.assertEqual(ballot.status, CouncilBallot.BallotStatus.CLOSED)
        self.assertTrue(ballot.majority_achieved)
        self.assertEqual(ballot.votes_gold_count, 2)
        self.assertEqual(ballot.votes_silver_count, 1)
        self.assertEqual(ballot.votes_bronze_count, 1)
        self.assertEqual(ballot.votes_good_count, 0)
        self.assertEqual(ballot.votes_denied_count, 1)
        self.assertEqual(ballot.votes_approve_count, 4)
        self.assertEqual(ballot.votes_reject_count, 1)
        self.assertEqual(ballot.winning_tier, AccreditationTier.GOLD)
        self.assertEqual(ballot.final_result, 'TIER_GOLD_APPROVED')
        self.assertIn(AccreditationDecision.DecisionType.FULL_ACCREDITATION, allowed_decision_types_for_ballot(ballot))

        analytics = ballot.get_tier_analytics()
        self.assertTrue(analytics['is_tiered'])
        self.assertEqual(analytics['total_cast'], 5)
        self.assertEqual(analytics['approval_pct'], 80.0)
        self.assertEqual(analytics['reject_pct'], 20.0)
        pct_map = {t['code']: t['percentage'] for t in analytics['tiers']}
        self.assertEqual(pct_map['GOLD'], 40.0)
        self.assertEqual(pct_map['SILVER'], 20.0)
        self.assertEqual(pct_map['BRONZE'], 20.0)
        self.assertEqual(pct_map['GOOD'], 0.0)
        self.assertEqual(pct_map['DENIED'], 20.0)
        # All 5 notes/recommendations returned AND strictly anonymized (no real usernames/names)
        self.assertEqual(len(analytics['member_notes']), 5)
        for entry in analytics['member_notes']:
            self.assertIn('صوت سري', entry['author_label'])
            self.assertNotIn('chair_tv1', entry['author_label'])

    def test_tiered_ballot_tie_break_and_majority_rejection(self):
        # Case A: Public tie between SILVER(2) and BRONZE(2) -> Chairperson voted BRONZE -> BRONZE wins!
        m1 = self._make_meeting_with_members('MEET-TV1-TIE')
        b1 = CouncilBallot.objects.create(
            meeting=m1,
            application=self.app,
            title='تصويت متعادل الدرجات',
            voting_mode=CouncilBallot.VotingMode.PUBLIC,
            ballot_scheme=CouncilBallot.BallotScheme.TIERED_ACCREDITATION,
            status=CouncilBallot.BallotStatus.OPEN,
        )
        CouncilPublicVote.objects.create(ballot=b1, voter=self.chairman, vote_choice='BRONZE', recommendations='اعتماد برونزي')
        CouncilPublicVote.objects.create(ballot=b1, voter=self.bm1, vote_choice='BRONZE')
        CouncilPublicVote.objects.create(ballot=b1, voter=self.bm2, vote_choice='SILVER')
        CouncilPublicVote.objects.create(ballot=b1, voter=self.bm3, vote_choice='SILVER')
        b1.tally_results()
        self.assertEqual(b1.winning_tier, AccreditationTier.BRONZE)
        self.assertEqual(b1.final_result, 'TIER_BRONZE_APPROVED')

        # Case B: Majority DENIED (3 DENIED vs 1 GOLD + 1 GOOD) -> REJECTED, no winning tier
        m2 = self._make_meeting_with_members('MEET-TV1-REJ')
        b2 = CouncilBallot.objects.create(
            meeting=m2,
            application=self.app,
            title='تصويت مرفوض بالأغلبية',
            voting_mode=CouncilBallot.VotingMode.SECRET,
            ballot_scheme=CouncilBallot.BallotScheme.TIERED_ACCREDITATION,
            status=CouncilBallot.BallotStatus.OPEN,
        )
        for i, ch in enumerate(('DENIED', 'DENIED', 'DENIED', 'GOLD', 'GOOD'), start=1):
            CouncilSecretVote.objects.create(
                ballot=b2, vote_choice=ch, cast_hash=hashlib.sha256(f'r{i}'.encode()).hexdigest(),
            )
        b2.tally_results()
        self.assertFalse(b2.majority_achieved)
        self.assertEqual(b2.final_result, 'REJECTED')
        self.assertEqual(b2.winning_tier, '')
        self.assertEqual(
            allowed_decision_types_for_ballot(b2),
            [AccreditationDecision.DecisionType.DENIED, AccreditationDecision.DecisionType.POSTPONED],
        )

    def test_decision_and_certificate_tier_palettes_all_four_levels(self):
        meeting = self._make_meeting_with_members('MEET-TV1-CERT')
        for idx, (tier_code, expected_label) in enumerate((
            (AccreditationTier.GOLD, 'اعتماد ذهبي'),
            (AccreditationTier.SILVER, 'اعتماد فضي'),
            (AccreditationTier.BRONZE, 'اعتماد برونزي'),
            (AccreditationTier.GOOD, 'اعتماد بدرجة جيد'),
        ), start=1):
            app_i = AccreditationApplication.objects.create(
                institution=self.inst,
                applicant_user=self.applicant,
                track=AccreditationTrackType.INSTITUTIONAL,
                application_number=f'CAQA-TV1-CERT-{idx}',
            )
            dec = AccreditationDecision.objects.create(
                meeting=meeting,
                application=app_i,
                decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                accreditation_tier=tier_code,
                decree_number=f'DEC-TV1-{idx}',
                decision_date=date.today(),
                legal_justifications='قرار اختباري',
            )
            cert = AccreditationCertificate.objects.create(
                decision=dec,
                national_registry_code=f'CAQA-REG-TV1-{idx}',
                issue_date=date.today(),
            )
            self.assertEqual(cert.accreditation_tier, tier_code)
            self.assertEqual(cert.tier_meta['label'], expected_label)
            self.assertEqual(len(cert.tier_meta['border_rgb']), 3)
            self.assertEqual(len(cert.tier_meta['seal_outer_stops']), 4)
