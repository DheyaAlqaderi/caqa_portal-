"""
Integrity of the evaluation cycle:
1. uploaded files are never served without the page-level access rules;
2. only the assigned, conflict-free review panel writes the external report;
3. an accreditation decision only transcribes a closed Council ballot;
4. a tie is broken by the Council Chairman only.
"""
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.institutions.models import Institution
from apps.standards.models import StandardVersion, StandardCategory, StandardIndicator, AccreditationTrackType
from apps.accreditation.models import (
    AccreditationApplication, ApplicationStatus, StageChoices, EvidenceDocument,
    ReviewTeam, ReviewTeamMember, ConflictOfInterestDeclaration, ExternalReviewReport,
)
from apps.decisions.models import (
    CouncilMeeting, CouncilMeetingAttendance, CouncilBallot, AccreditationDecision,
)

TEMP_MEDIA = tempfile.mkdtemp()


@override_settings(
    MEDIA_ROOT=TEMP_MEDIA,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class EvaluationCycleIntegrityTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.client = Client()
        self.inst_a = Institution.objects.create(
            name="جامعة صنعاء", code="UNIV-SNA",
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
        )
        self.inst_b = Institution.objects.create(
            name="جامعة تعز", code="UNIV-TAIZ",
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
        )

        def user(username, role, institution=None, staff=False):
            return User.objects.create_user(
                username=username, password="password123", role=role, institution=institution,
                is_staff=staff, approval_status=User.ApprovalStatus.APPROVED,
            )

        self.officer_a = user("officer_a", User.Roles.INSTITUTION_OFFICER, self.inst_a)
        self.officer_b = user("officer_b", User.Roles.INSTITUTION_OFFICER, self.inst_b)
        self.rev_chair = user("rev_chair", User.Roles.EXTERNAL_REVIEWER)
        self.rev_member = user("rev_member", User.Roles.EXTERNAL_REVIEWER)
        self.rev_outsider = user("rev_outsider", User.Roles.EXTERNAL_REVIEWER)
        self.it_director = user("it_dir", User.Roles.IT_DIRECTOR, staff=True)
        self.chairman = user("chair", User.Roles.COUNCIL_CHAIRMAN, staff=True)
        self.board_1 = user("board_1", User.Roles.BOARD_MEMBER, staff=True)
        self.board_2 = user("board_2", User.Roles.BOARD_MEMBER, staff=True)
        self.secretary = user("secretary", User.Roles.COUNCIL_SECRETARY, staff=True)

        std = StandardVersion.objects.create(
            title="المعايير المؤسسية", track=AccreditationTrackType.INSTITUTIONAL, version_number="1.0",
        )
        cat = StandardCategory.objects.create(
            version=std, track=AccreditationTrackType.INSTITUTIONAL,
            code="S1", title="الرسالة والأهداف", order=1,
        )
        self.indicator = StandardIndicator.objects.create(category=cat, code="S1-1", title="وضوح الرسالة", order=1)

        self.app = AccreditationApplication.objects.create(
            application_number="APP-INT-001", institution=self.inst_a,
            track=AccreditationTrackType.INSTITUTIONAL, standard_version=std,
            applicant_user=self.officer_a, current_stage=StageChoices.STAGE_5,
            status=ApplicationStatus.SITE_VISIT_COMPLETED,
        )
        team = ReviewTeam.objects.create(
            application=self.app, decree_number="قرار تشكيل (1)",
            formation_date=timezone.now().date(), chairperson=self.rev_chair,
        )
        ReviewTeamMember.objects.create(team=team, user=self.rev_member)
        for rev in (self.rev_chair, self.rev_member):
            ConflictOfInterestDeclaration.objects.create(
                application=self.app, reviewer=rev, is_conflict_acknowledged=False,
            )

        self.meeting = CouncilMeeting.objects.create(
            meeting_number="M-INT-1", meeting_date=timezone.now().date(),
            chairperson_name="رئيس المجلس", meeting_agenda="جدول الأعمال", quorum_required=2,
            chairperson_user=self.chairman,
        )
        for m in (self.chairman, self.board_1, self.board_2):
            CouncilMeetingAttendance.objects.create(
                meeting=self.meeting, member=m,
                attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                status=CouncilMeetingAttendance.RSVPStatus.CONFIRMED,
            )

    # ── 1. protected media ───────────────────────────────────────────────────
    def _evidence(self):
        return EvidenceDocument.objects.create(
            application=self.app, indicator=self.indicator, code="EV-1", title="دليل الجودة",
            document_file=SimpleUploadedFile("guide.pdf", b"%PDF-1.4 evidence", content_type="application/pdf"),
        )

    def test_evidence_file_requires_login(self):
        url = self._evidence().document_file.url
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/accounts/login/', resp['Location'])

    def test_evidence_file_access_by_role(self):
        url = self._evidence().document_file.url
        cases = [
            (self.officer_a, 200),     # owning institution
            (self.officer_b, 403),     # other institution
            (self.rev_member, 200),    # assigned, clean COI
            (self.rev_outsider, 403),  # not on the panel
            (self.secretary, 200),     # secretariat
        ]
        for u, expected in cases:
            self.client.force_login(u)
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, expected, u.username)
            if expected == 200:
                self.assertEqual(b''.join(resp.streaming_content), b"%PDF-1.4 evidence")

    def test_reviewer_with_declared_conflict_cannot_open_evidence(self):
        url = self._evidence().document_file.url
        ConflictOfInterestDeclaration.objects.filter(reviewer=self.rev_member).update(is_conflict_acknowledged=True)
        self.client.force_login(self.rev_member)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_path_traversal_is_rejected(self):
        self.client.force_login(self.secretary)
        self.assertEqual(self.client.get('/media/../caqa_core/settings.py').status_code, 404)

    # ── 2. external report ───────────────────────────────────────────────────
    def _post_draft(self, who):
        self.client.force_login(who)
        return self.client.post(reverse('accreditation:external_report_manage', args=[self.app.pk]), {
            'action': 'save_draft', 'draft_executive_summary': f'مسودة {who.username}',
            'draft_findings_per_standard': 'نتائج', 'response_deadline_days': '14',
        })

    def test_unassigned_reviewer_cannot_open_or_write_report(self):
        resp = self._post_draft(self.rev_outsider)
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ExternalReviewReport.objects.filter(
            application=self.app, draft_executive_summary__contains='rev_outsider').exists())

    def test_staff_outside_panel_cannot_write_report(self):
        resp = self._post_draft(self.it_director)
        self.assertEqual(resp.status_code, 403)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.SITE_VISIT_COMPLETED)

    def test_panel_member_drafts_but_only_chair_finalizes(self):
        self.assertEqual(self._post_draft(self.rev_member).status_code, 302)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.WAITING_INSTITUTION_RESPONSE)

        self.app.status = ApplicationStatus.RESPONSE_SUBMITTED
        self.app.save(update_fields=['status'])
        final = {'action': 'finalize_report', 'final_report_text': 'التقرير النهائي',
                 'final_recommendation': ExternalReviewReport.FinalRecommendation.FULL_ACCREDITATION}
        self.client.force_login(self.rev_member)
        self.assertEqual(self.client.post(
            reverse('accreditation:external_report_manage', args=[self.app.pk]), final).status_code, 403)
        self.client.force_login(self.rev_chair)
        self.client.post(reverse('accreditation:external_report_manage', args=[self.app.pk]), final)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.FINAL_REPORT_READY)

    # ── 3. decision follows the ballot ───────────────────────────────────────
    def _ready_for_council(self):
        self.app.status = ApplicationStatus.IN_COUNCIL_REVIEW
        self.app.current_stage = StageChoices.STAGE_6
        self.app.save()

    def _ballot(self, result, approve=2, reject=1, full=2, cond=0):
        return CouncilBallot.objects.create(
            meeting=self.meeting, application=self.app, title="اقتراع الاعتماد",
            voting_mode=CouncilBallot.VotingMode.PUBLIC, status=CouncilBallot.BallotStatus.CLOSED,
            final_result=result, votes_approve_count=approve, votes_reject_count=reject,
            votes_full_count=full, votes_conditional_count=cond, closed_at=timezone.now(),
        )

    def _issue(self, who, decision_type):
        self.client.force_login(who)
        return self.client.post(reverse('decisions:issue_decision', args=[self.app.pk]), {
            'meeting_id': self.meeting.pk, 'decision_type': decision_type,
            'decree_number': 'قرار (INT-1)', 'validity_years': 5,
        })

    def test_board_member_or_staff_cannot_issue_decision(self):
        self._ready_for_council()
        self._ballot('APPROVED')
        for who in (self.board_1, self.it_director):
            self._issue(who, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
            self.assertFalse(AccreditationDecision.objects.filter(application=self.app).exists(), who.username)

    def test_no_decision_without_closed_ballot(self):
        self._ready_for_council()
        self._issue(self.chairman, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertFalse(AccreditationDecision.objects.filter(application=self.app).exists())

    def test_decision_type_must_match_ballot_result(self):
        self._ready_for_council()
        self._ballot('REJECTED', approve=1, reject=2, full=1)
        self._issue(self.chairman, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertFalse(AccreditationDecision.objects.filter(application=self.app).exists())

        self._issue(self.chairman, AccreditationDecision.DecisionType.DENIED)
        decision = AccreditationDecision.objects.get(application=self.app)
        self.assertEqual(decision.votes_in_favor, 1)
        self.assertEqual(decision.votes_against, 2)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.DENIED)
        self.assertTrue(self.app.status_history.filter(to_status=ApplicationStatus.DENIED).exists())

    def test_approved_ballot_issues_decision_with_official_tally(self):
        self._ready_for_council()
        self._ballot('APPROVED', approve=3, reject=0, full=3)
        self._issue(self.secretary, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        decision = AccreditationDecision.objects.get(application=self.app)
        self.assertEqual((decision.votes_in_favor, decision.votes_against), (3, 0))
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.FULL_ACCREDITATION)

    def test_no_decision_before_application_reaches_council(self):
        self._ballot('APPROVED')
        self._issue(self.chairman, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertFalse(AccreditationDecision.objects.filter(application=self.app).exists())

    def test_no_fabricated_meeting(self):
        self._ready_for_council()
        before = CouncilMeeting.objects.count()
        self.client.force_login(self.chairman)
        self.client.post(reverse('decisions:issue_decision', args=[self.app.pk]), {
            'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
        })
        self.assertEqual(CouncilMeeting.objects.count(), before)
        self.assertFalse(AccreditationDecision.objects.filter(application=self.app).exists())

    # ── 4. tie-break ─────────────────────────────────────────────────────────
    def _tied_ballot(self):
        return CouncilBallot.objects.create(
            meeting=self.meeting, application=self.app, title="اقتراع متعادل",
            voting_mode=CouncilBallot.VotingMode.SECRET, status=CouncilBallot.BallotStatus.OPEN,
        )

    def _cast_tie(self, ballot):
        from apps.decisions.models import CouncilSecretVote
        CouncilSecretVote.objects.create(ballot=ballot, vote_choice='APPROVE', cast_hash='a')
        CouncilSecretVote.objects.create(ballot=ballot, vote_choice='REJECT', cast_hash='b')

    def test_secretary_cannot_break_tie(self):
        ballot = self._tied_ballot()
        self._cast_tie(ballot)
        self.client.force_login(self.secretary)
        self.client.post(reverse('decisions:ballot_close_and_tally', args=[ballot.pk]), {'chairperson_tie_break': 'APPROVE'})
        ballot.refresh_from_db()
        self.assertFalse(ballot.tie_broken_by_chairperson)
        self.assertEqual(ballot.status, CouncilBallot.BallotStatus.OPEN)

    def test_chairman_breaks_tie(self):
        ballot = self._tied_ballot()
        self._cast_tie(ballot)
        self.client.force_login(self.chairman)
        self.client.post(reverse('decisions:ballot_close_and_tally', args=[ballot.pk]), {'chairperson_tie_break': 'REJECT'})
        ballot.refresh_from_db()
        self.assertTrue(ballot.tie_broken_by_chairperson)
        self.assertEqual(ballot.final_result, 'REJECTED_BY_CHAIR_TIEBREAK')

    # ── 5. choosing the application for an agenda item ───────────────────────
    def _add_item(self, category, app_id):
        from apps.decisions.models import CouncilAgendaItem
        self.client.force_login(self.secretary)
        self.client.post(reverse('decisions:agenda_item_create', args=[self.meeting.pk]), {
            'item_category': category, 'title': 'بند اعتماد', 'description': 'وصف',
            'application_id': app_id,
        })
        return CouncilAgendaItem.objects.filter(meeting=self.meeting, application_id=app_id)

    def test_agenda_lists_only_completed_cycle_with_readiness(self):
        self._ready_for_council()
        self.client.force_login(self.secretary)
        resp = self.client.get(reverse('decisions:meeting_detail', args=[self.meeting.pk]))
        candidates = {c['app'].pk: c for c in resp.context['eligible_applications']}
        self.assertIn(self.app.pk, candidates)
        self.assertTrue(candidates[self.app.pk]['selectable'])
        self.assertEqual(candidates[self.app.pk]['track'], 'INSTITUTIONAL')

    def test_agenda_rejects_application_not_yet_referred(self):
        from apps.decisions.models import CouncilAgendaItem
        self.app.status = ApplicationStatus.FINAL_REPORT_READY
        self.app.save(update_fields=['status'])
        self.assertFalse(self._add_item(CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION, self.app.pk).exists())

    def test_agenda_rejects_track_mismatch_and_duplicates(self):
        from apps.decisions.models import CouncilAgendaItem
        self._ready_for_council()
        self.assertFalse(self._add_item(CouncilAgendaItem.ItemCategory.PROGRAM_ACCREDITATION, self.app.pk).exists())
        self.assertEqual(self._add_item(CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION, self.app.pk).count(), 1)
        # Same application cannot be placed on a second active item
        self.assertEqual(self._add_item(CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION, self.app.pk).count(), 1)

    def test_decided_application_is_not_offered(self):
        self._ready_for_council()
        self._ballot('APPROVED', approve=3, reject=0, full=3)
        self._issue(self.chairman, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.client.force_login(self.secretary)
        resp = self.client.get(reverse('decisions:meeting_detail', args=[self.meeting.pk]))
        self.assertNotIn(self.app.pk, [c['app'].pk for c in resp.context['eligible_applications']])
