"""
End-to-End Tests for Rebuilt Grievance Cycle — Phase 4:
  1. Financial Clearance Gate blocks docketing a grievance into a CouncilMeeting without DG Finance clearance.
  2. Council Chairman creates formal CouncilMeeting with all 5 statutory files (Grievance + SSR & Evidences +
     Final External Report + Legally Signed Committee Report + Financial Clearance Certificate) -> REFERRED_TO_COUNCIL.
  3. Chairman invites Board Members -> quorum gate blocks session start until members confirm attendance.
  4. Invited Board Members see 5-file docket in Board Member Hub & Meeting Room.
  5. Chairman starts session (binds docketed_ballot) -> Board Members & Chairman cast secret votes.
  6. Chairman ends session -> tallies closed ballot & auto-extracts official CouncilMeetingMinutes report.
  7. Chairman issues Grievance Ruling (403 for non-Chairman) -> RULING_PENDING_LEGAL_SIGN -> notifies LEGAL_DIRECTOR.
"""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, Notification
from apps.accreditation.models import AccreditationApplication, ApplicationStatus, SelfStudyReport
from apps.decisions.models import AccreditationDecision, CouncilMeeting, CouncilBallot, CouncilMeetingMinutes
from apps.grievances.models import GrievanceAppeal, GrievanceCommittee
from apps.institutions.models import Institution
from apps.standards.models import AccreditationTrackType


class GrievanceRebuildPhase4Tests(TestCase):
    def setUp(self):
        self.pwd = 'Phase4Pass!123'
        self.inst = Institution.objects.create(
            name='جامعة تعز الاختبارية',
            code='TAIZ-GRV-P4',
            institution_type='PUBLIC',
        )
        self.president = User.objects.create_user(
            username='grv_p4_pres',
            password=self.pwd,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='grv_p4_chair',
            password=self.pwd,
            first_name='أ.د. رئيس',
            last_name='المجلس',
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm1 = User.objects.create_user(
            username='grv_p4_bm1',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='أول',
            role=User.Roles.BOARD_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm2 = User.objects.create_user(
            username='grv_p4_bm2',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='ثانٍ',
            role=User.Roles.COUNCIL_VICE_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.legal = User.objects.create_user(
            username='grv_p4_legal',
            password=self.pwd,
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.finance = User.objects.create_user(
            username='grv_p4_fin',
            password=self.pwd,
            role=User.Roles.DG_FINANCE_ADMIN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-GRV-P4-0001',
            institution=self.inst,
            applicant_user=self.president,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.DENIED,
        )
        SelfStudyReport.objects.create(application=self.app, executive_summary='ملخص التقييم الذاتي')
        self.orig_meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-ORIG-P4-2026',
            meeting_date=timezone.localdate(),
            chairperson_name='أ.د. رئيس المجلس',
        )
        self.decision = AccreditationDecision.objects.create(
            application=self.app,
            meeting=self.orig_meeting,
            decree_number='DEC-ORIG-P4-2026',
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decision_date=timezone.localdate(),
            legal_justifications='حيثيات القرار الأصلي',
        )
        self.grievance = GrievanceAppeal.objects.create(
            grievance_number='GRV-2026-P401',
            institution=self.inst,
            decision=self.decision,
            submitted_by=self.president,
            prepared_by=self.president,
            submission_date=timezone.now(),
            is_within_statutory_deadline=True,
            days_elapsed_at_submission=4,
            ground_category=GrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
            petition_summary='تظلم جاهز لجلسة التصويت الرسمية',
            petition_document=SimpleUploadedFile('pet4.pdf', b'%PDF-1.4 pet4'),
            fee_receipt_document=SimpleUploadedFile('fee4.pdf', b'%PDF-1.4 fee4'),
            status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
            finance_clearance_status=GrievanceAppeal.FinanceClearanceStatus.PENDING,
        )
        self.committee = GrievanceCommittee.objects.create(
            grievance=self.grievance,
            formed_by=self.chairman,
            chairperson=self.bm1,
            coi_declared=True,
            committee_recommendation=GrievanceCommittee.CommitteeRecommendation.OVERTURN_AND_GRANT,
            reasoned_opinion='رأي لجنة التظلم المسبب بقبول التظلم',
            submitted_at=timezone.now(),
            legal_signed=True,
            legal_signed_by=self.legal,
            legal_signed_at=timezone.now(),
        )

    def test_financial_clearance_gate_blocks_docketing_before_clearance(self):
        c_chair = Client()
        c_chair.force_login(self.chairman)
        before_count = CouncilMeeting.objects.count()
        res = c_chair.post(
            reverse('decisions:phase3_meeting_create'),
            {
                'meeting_number': 'MTG-GRV-BLOCKED-01',
                'meeting_type': CouncilMeeting.MeetingType.EXTRAORDINARY,
                'meeting_date': str(timezone.localdate()),
                'quorum_required': '3',
                'registry_grievance_ids': [str(self.grievance.pk)],
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(CouncilMeeting.objects.count(), before_count)
        self.grievance.refresh_from_db()
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED)

    def test_full_phase4_meeting_quorum_secret_voting_minutes_and_ruling_to_legal(self):
        # 1. Clear financial fee first
        self.grievance.finance_clearance_status = GrievanceAppeal.FinanceClearanceStatus.CLEARED
        self.grievance.finance_clearance_number = 'GRV-FIN-CLR-2026-0401'
        self.grievance.finance_cleared_by = self.finance
        self.grievance.finance_cleared_at = timezone.now()
        self.grievance.save()

        c_chair = Client()
        c_chair.force_login(self.chairman)

        # Chairman Hub Section 4 offers direct button to create meeting
        hub_res = c_chair.get('/decisions/chairman-hub/?section=4')
        self.assertEqual(hub_res.status_code, 200)
        self.assertContains(hub_res, f'registry_grievance_id={self.grievance.pk}')

        # 2. Chairman creates formal CouncilMeeting with 5-file grievance docket
        res = c_chair.post(
            reverse('decisions:phase3_meeting_create'),
            {
                'meeting_number': 'MTG-GRV-VOTE-2026-01',
                'meeting_type': CouncilMeeting.MeetingType.EXTRAORDINARY,
                'meeting_date': str(timezone.localdate()),
                'quorum_required': '3',
                'meeting_agenda': 'البت والتصويت في التظلم GRV-2026-P401',
                'registry_grievance_ids': [str(self.grievance.pk)],
            },
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.REFERRED_TO_COUNCIL)
        self.assertIsNotNone(self.grievance.docketed_meeting_id)
        self.assertIsNotNone(self.grievance.docketed_agenda_item_id)
        meeting = self.grievance.docketed_meeting
        self.assertTrue(meeting.attachments.filter(document_type='GRIEVANCE_FIVE_FILE_DOSSIER').exists())

        # 3. Chairman invites 2 Board Members; quorum blocks start before RSVP
        res = c_chair.post(
            reverse('decisions:phase3_invite_members', args=[meeting.pk]),
            {'member_ids': [str(self.bm1.pk), str(self.bm2.pk)]},
        )
        self.assertEqual(res.status_code, 302)
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.INVITATIONS_SENT)

        # Attempt start before quorum (1/3) -> stays INVITATIONS_SENT
        c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.INVITATIONS_SENT)

        # 4. Invited Board Members see 5-file docket in Hub & Meeting Room, then confirm attendance
        c_bm1 = Client()
        c_bm1.force_login(self.bm1)
        bm_hub = c_bm1.get('/decisions/board-member-hub/?section=3')
        self.assertEqual(bm_hub.status_code, 200)
        self.assertContains(bm_hub, self.grievance.grievance_number)

        room_bm1 = c_bm1.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk]))
        self.assertEqual(room_bm1.status_code, 200)
        self.assertContains(room_bm1, 'GRV-FIN-CLR-2026-0401')

        c_bm1.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        c_bm2 = Client()
        c_bm2.force_login(self.bm2)
        c_bm2.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        self.assertTrue(meeting.is_quorum_met())

        # 5. Chairman starts session -> binds docketed_ballot -> secret voting
        c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        meeting.refresh_from_db()
        self.grievance.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.IN_SESSION)
        ballot = self.grievance.docketed_ballot
        self.assertIsNotNone(ballot)
        self.assertEqual(ballot.status, CouncilBallot.BallotStatus.OPEN)

        # Cast 3 secret votes (2 FULL = overturn & grant, 1 DENIED = uphold)
        c_chair.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'FULL'})
        c_bm1.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'FULL'})
        c_bm2.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'DENIED'})

        # 6. Chairman ends session -> tallies ballot & auto-extracts CouncilMeetingMinutes
        c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        meeting.refresh_from_db()
        ballot.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.COMPLETED)
        self.assertEqual(ballot.status, CouncilBallot.BallotStatus.CLOSED)
        self.assertEqual(ballot.votes_full_count, 2)
        self.assertEqual(ballot.votes_denied_count, 1)
        self.assertTrue(CouncilMeetingMinutes.objects.filter(meeting=meeting).exists())

        # 7. Non-Chairman gets 403 on issuing ruling
        res_forbid = c_bm1.post(
            reverse('grievances:issue_ruling', args=[self.grievance.pk]),
            {'proposed_final_status': 'FINAL_OVERTURNED_GRANTED', 'final_resolution_notes': 'غير مصرح'},
        )
        self.assertEqual(res_forbid.status_code, 403)

        # 8. Chairman issues Grievance Ruling -> RULING_PENDING_LEGAL_SIGN (sent to Legal Director!)
        res = c_chair.post(
            reverse('grievances:issue_ruling', args=[self.grievance.pk]),
            {
                'proposed_final_status': GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
                'overturn_target_decision_type': 'FULL_ACCREDITATION',
                'final_decree_number': 'GRV-DEC-2026-0401',
                'final_resolution_notes': 'بناءً على تصويت أغلبية المجلس تقرر قبول التظلم موضوعاً ومنح الاعتماد الكامل.',
            },
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN)
        self.assertEqual(self.grievance.final_decree_number, 'GRV-DEC-2026-0401')
        self.assertEqual(self.grievance.proposed_final_status, GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED)
        self.assertFalse(self.grievance.is_closed)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.legal,
                title__icontains=self.grievance.grievance_number,
            ).exists()
        )
