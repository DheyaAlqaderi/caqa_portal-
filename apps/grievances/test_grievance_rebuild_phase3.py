"""
End-to-End Tests for Rebuilt Grievance Cycle — Phase 3:
  1. Eligible Grievance Committee members are strictly Board Members (BOARD_MEMBER / COUNCIL_VICE_CHAIRMAN),
     excluding external reviewers and institution-conflicted members.
  2. Council Chairman forms committee (assigning Chairperson first, then Members) -> COMMITTEE_ASSIGNED.
  3. Assigned Board Members see task in Board Member Hub Section 3, are blocked by COI gate from workspace,
     and sign COI -> COI_COMPLETED_AWAITING_DOSSIER (notifying Chairman & SecGen).
  4. Committee report submission is blocked until 4-file Evaluation Dossier is explicitly dispatched.
  5. Chairman or Secretary General dispatches 4-file Evaluation Dossier -> UNDER_COMMITTEE_INVESTIGATION
     (403 for unauthorized roles); workspace renders the 4 evaluation files.
  6. Committee Chairperson submits Committee Report -> COMMITTEE_REPORT_PENDING_LEGAL (notifying Legal Director).
  7. Legal Director co-signs Committee Report (403 for non-Legal) -> COMMITTEE_REPORT_SUBMITTED (elevated to Chairman).
"""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, Notification
from apps.accreditation.models import AccreditationApplication, ApplicationStatus, SelfStudyReport
from apps.decisions.models import AccreditationDecision, CouncilMeeting
from apps.grievances.models import GrievanceAppeal, GrievanceCommittee, GrievanceCommitteeMember
from apps.grievances.services import get_eligible_committee_members
from apps.institutions.models import Institution
from apps.standards.models import AccreditationTrackType


class GrievanceRebuildPhase3Tests(TestCase):
    def setUp(self):
        self.pwd = 'Phase3Pass!123'
        self.inst = Institution.objects.create(
            name='جامعة عدن الاختبارية',
            code='ADEN-GRV-P3',
            institution_type='PUBLIC',
        )
        self.president = User.objects.create_user(
            username='grv_p3_pres',
            password=self.pwd,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='grv_p3_chair',
            password=self.pwd,
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secgen = User.objects.create_user(
            username='grv_p3_secgen',
            password=self.pwd,
            role=User.Roles.COUNCIL_SECRETARY_GENERAL,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.legal = User.objects.create_user(
            username='grv_p3_legal',
            password=self.pwd,
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        # Eligible Board Members
        self.board_chair_candidate = User.objects.create_user(
            username='grv_p3_bm1',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='أول',
            role=User.Roles.BOARD_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.board_member_2 = User.objects.create_user(
            username='grv_p3_bm2',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='ثانٍ',
            role=User.Roles.COUNCIL_VICE_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        # Disqualified users (same institution, external reviewer, independent judge)
        self.conflicted_bm = User.objects.create_user(
            username='grv_p3_bm_conflicted',
            password=self.pwd,
            role=User.Roles.BOARD_MEMBER,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.ext_reviewer = User.objects.create_user(
            username='grv_p3_ext',
            password=self.pwd,
            role=User.Roles.EXTERNAL_REVIEWER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.judge = User.objects.create_user(
            username='grv_p3_judge',
            password=self.pwd,
            role=User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-GRV-P3-0001',
            institution=self.inst,
            applicant_user=self.president,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.DENIED,
        )
        self.ssr = SelfStudyReport.objects.create(
            application=self.app,
            executive_summary='ملخص التقييم الذاتي للاختبار',
        )
        self.meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-GRV-P3-2026-01',
            meeting_date=timezone.localdate(),
            chairperson_name='أ.د. رئيس المجلس',
        )
        self.decision = AccreditationDecision.objects.create(
            application=self.app,
            meeting=self.meeting,
            decree_number='DEC-GRV-P3-2026-01',
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decision_date=timezone.localdate(),
            legal_justifications='حيثيات القرار المتظلم منه',
        )
        self.grievance = GrievanceAppeal.objects.create(
            grievance_number='GRV-2026-P301',
            institution=self.inst,
            decision=self.decision,
            submitted_by=self.president,
            prepared_by=self.president,
            submission_date=timezone.now(),
            is_within_statutory_deadline=True,
            days_elapsed_at_submission=5,
            ground_category=GrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
            petition_summary='عريضة تظلم لاختبار المرحلة الثالثة',
            petition_document=SimpleUploadedFile('pet.pdf', b'%PDF-1.4 pet'),
            fee_receipt_document=SimpleUploadedFile('fee.pdf', b'%PDF-1.4 fee'),
            status=GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN,
        )

    def test_eligible_members_strictly_board_members_and_conflict_free(self):
        eligible_pks = set(get_eligible_committee_members(self.grievance).values_list('pk', flat=True))
        self.assertIn(self.board_chair_candidate.pk, eligible_pks)
        self.assertIn(self.board_member_2.pk, eligible_pks)
        self.assertNotIn(self.conflicted_bm.pk, eligible_pks)
        self.assertNotIn(self.ext_reviewer.pk, eligible_pks)
        self.assertNotIn(self.judge.pk, eligible_pks)

    def test_full_phase3_committee_coi_dossier_report_and_legal_signature(self):
        # 1. Chairman sees grievance in Chairman Hub Section 4 and forms committee from Board Members
        c_chair = Client()
        c_chair.force_login(self.chairman)
        res = c_chair.get('/decisions/chairman-hub/?section=4')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, self.grievance.grievance_number)

        res = c_chair.post(
            reverse('grievances:form_committee', args=[self.grievance.pk]),
            {
                'chairperson_id': str(self.board_chair_candidate.pk),
                'member_ids': [str(self.board_member_2.pk)],
            },
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED)
        committee = GrievanceCommittee.objects.get(grievance=self.grievance)
        self.assertEqual(committee.chairperson_id, self.board_chair_candidate.pk)
        self.assertEqual(committee.members.count(), 2)

        # 2. Board Member 1 sees committee assignment in Board Member Hub Section 3; blocked from workspace before COI
        c_bm1 = Client()
        c_bm1.force_login(self.board_chair_candidate)
        res = c_bm1.get('/decisions/board-member-hub/?section=3')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, self.grievance.grievance_number)

        ws_before_coi = c_bm1.get(reverse('grievances:workspace', args=[self.grievance.pk]))
        self.assertEqual(ws_before_coi.status_code, 302)
        self.assertIn('/coi-declaration/', ws_before_coi['Location'])

        # 3. Both Board Members accept assignment & sign COI -> COI_COMPLETED_AWAITING_DOSSIER
        res = c_bm1.post(
            reverse('grievances:coi_declaration', args=[self.grievance.pk]),
            {'confirmed': '1', 'coi_statement': 'أقر بعدم وجود أي تعارض مصالح.'},
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        # Still COMMITTEE_ASSIGNED until 2nd member signs
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED)

        c_bm2 = Client()
        c_bm2.force_login(self.board_member_2)
        res = c_bm2.post(
            reverse('grievances:coi_declaration', args=[self.grievance.pk]),
            {'confirmed': '1', 'coi_statement': 'أقر بالحياد الكامل.'},
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        committee.refresh_from_db()
        self.assertTrue(committee.coi_declared)
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER)
        self.assertTrue(Notification.objects.filter(recipient=self.chairman, title__icontains=self.grievance.grievance_number).exists())
        self.assertTrue(Notification.objects.filter(recipient=self.secgen, title__icontains=self.grievance.grievance_number).exists())

        # 4. Before 4-file dossier dispatch: Chairperson CANNOT submit committee report
        res = c_bm1.post(
            reverse('grievances:workspace', args=[self.grievance.pk]),
            {
                'committee_recommendation': GrievanceCommittee.CommitteeRecommendation.OVERTURN_AND_GRANT,
                'reasoned_opinion': 'محاولة رفع مبكرة قبل تسليم الملفات',
            },
        )
        self.assertEqual(res.status_code, 200)
        committee.refresh_from_db()
        self.assertIsNone(committee.submitted_at)

        # 5. Unauthorized role (Board Member / Legal) gets 403 on dispatch_dossier
        res_forbid = c_bm1.post(reverse('grievances:dispatch_dossier', args=[self.grievance.pk]))
        self.assertEqual(res_forbid.status_code, 403)

        # 6. SecGen dispatches 4-file Evaluation Dossier -> UNDER_COMMITTEE_INVESTIGATION
        c_secgen = Client()
        c_secgen.force_login(self.secgen)
        res = c_secgen.get('/accreditation/secgen-hub/?section=2')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, self.grievance.grievance_number)

        res = c_secgen.post(
            reverse('grievances:dispatch_dossier', args=[self.grievance.pk]),
            {'dispatch_notes': 'تم إرسال الملفات الأربعة كاملة إلى اللجنة.'},
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        self.assertTrue(self.grievance.dossier_dispatched_to_committee)
        self.assertEqual(self.grievance.dossier_dispatched_by_id, self.secgen.pk)
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION)

        # Workspace now renders the 4 evaluation files
        ws = c_bm1.get(reverse('grievances:workspace', args=[self.grievance.pk]))
        self.assertEqual(ws.status_code, 200)
        self.assertContains(ws, self.app.application_number)
        self.assertContains(ws, self.decision.decree_number)

        # 7. Committee Chairperson submits Committee Report -> COMMITTEE_REPORT_PENDING_LEGAL
        res = c_bm1.post(
            reverse('grievances:workspace', args=[self.grievance.pk]),
            {
                'committee_recommendation': GrievanceCommittee.CommitteeRecommendation.OVERTURN_AND_GRANT,
                'reasoned_opinion': 'بعد فحص الملفات الأربعة توصي اللجنة بقبول التظلم ومنح الاعتماد.',
            },
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        committee.refresh_from_db()
        self.assertIsNotNone(committee.submitted_at)
        self.assertFalse(committee.legal_signed)
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL)

        # 8. Non-Legal gets 403 on legal_sign_committee_report
        res_forbid_legal = c_chair.post(reverse('grievances:legal_sign_committee_report', args=[self.grievance.pk]))
        self.assertEqual(res_forbid_legal.status_code, 403)

        # 9. Legal Director sees report in Legal Hub Section 1 and co-signs it -> COMMITTEE_REPORT_SUBMITTED
        c_legal = Client()
        c_legal.force_login(self.legal)
        res = c_legal.get('/accreditation/legal-hub/?section=1')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, self.grievance.grievance_number)

        res = c_legal.post(
            reverse('grievances:legal_sign_committee_report', args=[self.grievance.pk]),
            {'legal_signature_notes': 'تقرير لجنة التظلم مستوفٍ للشروط القانونية واللائحية.'},
        )
        self.assertEqual(res.status_code, 302)
        self.grievance.refresh_from_db()
        committee.refresh_from_db()
        self.assertTrue(committee.legal_signed)
        self.assertEqual(committee.legal_signed_by_id, self.legal.pk)
        self.assertEqual(self.grievance.status, GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED)

        # 10. Chairman sees legally-signed committee report ready in Chairman Hub & Detail page
        res_detail = c_chair.get(reverse('grievances:detail', args=[self.grievance.pk]))
        self.assertEqual(res_detail.status_code, 200)
        self.assertContains(res_detail, 'موقّع من الشؤون القانونية')
        res_hub = c_chair.get('/decisions/chairman-hub/?section=4')
        self.assertEqual(res_hub.status_code, 200)
        self.assertContains(res_hub, 'بانتظار سند الإخلاء المالي قبل إنشاء الجلسة')
