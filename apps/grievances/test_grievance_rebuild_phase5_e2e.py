"""
Full 14-Step End-to-End Statutory Grievance & Appeal Cycle Test Suite (Phase 5 Final Verification):
  Tests the entire rebuilt workflow from University submission through Secretariat, Legal Director,
  Secretary General, Council Chairman, Board Committee, COI, 4-File Dossier, Committee Report,
  Legal Co-Sign, DG Finance Clearance, 5-File Council Voting Session, Quorum, Secret Ballot,
  Minutes Extraction, Ruling -> Legal Final Sign & University Dispatch -> Auto Decision/Certificate/
  National Registry Update -> Automatic Fee Refund Directive -> DG Finance Refund Execution,
  plus Rejected/Upheld branch (no refund) and Judge isolation from evaluation cycle.
"""
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, Notification
from apps.accreditation.models import AccreditationApplication, ApplicationStatus, SelfStudyReport
from apps.decisions.models import (
    AccreditationDecision,
    AccreditationCertificate,
    CouncilMeeting,
    CouncilMeetingMinutes,
)
from apps.grievances.models import GrievanceAppeal, GrievanceCommittee, GrievanceLegalReview
from apps.institutions.models import Institution
from apps.operations.models import FeeSchedule
from apps.standards.models import AccreditationTrackType


class GrievanceFull14StepE2ETests(TestCase):
    def setUp(self):
        self.pwd = 'E2EPass!2026'
        self.inst = Institution.objects.create(
            name='جامعة حضرموت الاختبارية',
            code='HAD-GRV-E2E',
            institution_type='PUBLIC',
        )
        self.president = User.objects.create_user(
            username='e2e_pres',
            password=self.pwd,
            first_name='أ.د. رئيس',
            last_name='الجامعة',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.quality_officer = User.objects.create_user(
            username='e2e_qo',
            password=self.pwd,
            role=User.Roles.INSTITUTION_OFFICER,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secretariat = User.objects.create_user(
            username='e2e_sec',
            password=self.pwd,
            role=User.Roles.COUNCIL_SECRETARY,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.legal = User.objects.create_user(
            username='e2e_legal',
            password=self.pwd,
            first_name='أ. مدير عام',
            last_name='الشؤون القانونية',
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.finance = User.objects.create_user(
            username='e2e_fin',
            password=self.pwd,
            role=User.Roles.DG_FINANCE_ADMIN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secgen = User.objects.create_user(
            username='e2e_secgen',
            password=self.pwd,
            role=User.Roles.COUNCIL_SECRETARY_GENERAL,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='e2e_chair',
            password=self.pwd,
            first_name='أ.د. رئيس',
            last_name='المجلس',
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm1 = User.objects.create_user(
            username='e2e_bm1',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='لجنة-1',
            role=User.Roles.BOARD_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm2 = User.objects.create_user(
            username='e2e_bm2',
            password=self.pwd,
            first_name='أ.د. عضو',
            last_name='لجنة-2',
            role=User.Roles.COUNCIL_VICE_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.judge = User.objects.create_user(
            username='e2e_judge',
            password=self.pwd,
            role=User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        FeeSchedule.objects.create(
            service_name='رسوم التظلم المؤسسي الرسمية',
            fee_category=FeeSchedule.FeeCategory.GRIEVANCE_APPEAL,
            track=AccreditationTrackType.INSTITUTIONAL,
            regulatory_reference='اللائحة المالية للتظلمات',
            amount_yer=Decimal('250000.00'),
            is_active=True,
        )
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-E2E-2026-0001',
            institution=self.inst,
            applicant_user=self.quality_officer,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.DENIED,
        )
        SelfStudyReport.objects.create(application=self.app, executive_summary='ملخص التقييم الذاتي الشامل')
        self.orig_meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-E2E-ORIG-01',
            meeting_date=timezone.localdate(),
            chairperson_name='أ.د. رئيس المجلس',
        )
        self.decision = AccreditationDecision.objects.create(
            application=self.app,
            meeting=self.orig_meeting,
            decree_number='DEC-E2E-ORIG-01',
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decision_date=timezone.localdate(),
            legal_justifications='قرار الرفض الأصلي المتظلم منه',
        )

    def test_complete_14_step_grievance_cycle_overturned_with_certificate_and_refund(self):
        # Step 1: Quality Officer submits grievance petition + fee receipt
        c_qo = Client()
        c_qo.force_login(self.quality_officer)
        res = c_qo.post(
            reverse('grievances:submit', args=[self.decision.pk]),
            {
                'ground_category': GrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
                'petition_summary': 'تم إغفال شواهد جوهرية موثقة أثناء التقييم الخارجي.',
                'fee_receipt_number': 'RCPT-E2E-250000',
                'petition_document': SimpleUploadedFile('pet_e2e.pdf', b'%PDF-1.4 pet'),
                'fee_receipt_document': SimpleUploadedFile('fee_e2e.pdf', b'%PDF-1.4 fee'),
            },
        )
        self.assertEqual(res.status_code, 302)
        grv = GrievanceAppeal.objects.get(decision=self.decision)
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.SUBMITTED)
        self.assertEqual(grv.fee_amount, Decimal('250000.00'))

        # Step 2: Secretariat (Sec 6) forwards to Legal Director
        c_sec = Client()
        c_sec.force_login(self.secretariat)
        c_sec.post(reverse('accreditation:sec6_forward_grievance_chair', args=[grv.pk]))
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.SENT_TO_LEGAL)

        # Step 3 (Parallel): DG Finance verifies fee & issues Financial Clearance Certificate
        c_fin = Client()
        c_fin.force_login(self.finance)
        c_fin.post(
            reverse('accreditation:dg_finance_clear_grievance_fee', args=[grv.pk]),
            {
                'clearance_action': 'APPROVE',
                'finance_clearance_number': 'GRV-FIN-CLR-E2E-01',
                'finance_clearance_notes': 'تم التحقق من سداد 250,000 ر.ي',
            },
        )
        grv.refresh_from_db()
        self.assertEqual(grv.finance_clearance_status, GrievanceAppeal.FinanceClearanceStatus.CLEARED)

        # Step 4: Legal Director checks regulations & signs -> returns to Secretariat
        c_legal = Client()
        c_legal.force_login(self.legal)
        c_legal.post(
            reverse('accreditation:legal_hub_review_grievance', args=[grv.pk]),
            {
                'standing_verified': '1',
                'deadline_verified': '1',
                'documents_complete': '1',
                'admissibility_recommendation': GrievanceLegalReview.Recommendation.ACCEPT_FORMALLY,
                'legal_notes': 'مطابق للوائح والقرارات وموقّع قانونياً.',
            },
        )
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC)

        # Step 5: Secretariat forwards to Secretary General
        c_sec.post(reverse('accreditation:sec6_forward_grievance_secgen', args=[grv.pk]))
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.SENT_TO_SECGEN)

        # Step 6: Secretary General elevates to Council Chairman
        c_secgen = Client()
        c_secgen.force_login(self.secgen)
        c_secgen.post(
            reverse('accreditation:secgen_elevate_grievance', args=[grv.pk]),
            {'secgen_memo': 'مرفوع لسعادة رئيس المجلس لتشكيل لجنة التظلم.'},
        )
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN)

        # Step 7: Chairman forms committee strictly from Board Members (Chair first, then Member)
        c_chair = Client()
        c_chair.force_login(self.chairman)
        c_chair.post(
            reverse('grievances:form_committee', args=[grv.pk]),
            {'chairperson_id': str(self.bm1.pk), 'member_ids': [str(self.bm2.pk)]},
        )
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.COMMITTEE_ASSIGNED)

        # Step 8: Both committee members accept & sign COI -> COI_COMPLETED_AWAITING_DOSSIER
        c_bm1 = Client()
        c_bm1.force_login(self.bm1)
        c_bm1.post(reverse('grievances:coi_declaration', args=[grv.pk]), {'confirmed': '1', 'coi_statement': 'أقر بالحياد.'})
        c_bm2 = Client()
        c_bm2.force_login(self.bm2)
        c_bm2.post(reverse('grievances:coi_declaration', args=[grv.pk]), {'confirmed': '1', 'coi_statement': 'أقر بالحياد.'})
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER)

        # Step 9: Chairman dispatches 4-File Evaluation Dossier -> UNDER_COMMITTEE_INVESTIGATION
        c_chair.post(reverse('grievances:dispatch_dossier', args=[grv.pk]))
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.UNDER_COMMITTEE_INVESTIGATION)

        # Step 10: Committee Chairperson submits report -> COMMITTEE_REPORT_PENDING_LEGAL
        c_bm1.post(
            reverse('grievances:workspace', args=[grv.pk]),
            {
                'committee_recommendation': GrievanceCommittee.CommitteeRecommendation.OVERTURN_AND_GRANT,
                'reasoned_opinion': 'ثبت إغفال الشواهد وتوصي اللجنة بقبول التظلم ومنح الاعتماد الكامل.',
            },
        )
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL)

        # Step 11: Legal Director signs Committee Report -> COMMITTEE_REPORT_SUBMITTED
        c_legal.post(reverse('grievances:legal_sign_committee_report', args=[grv.pk]), {'legal_signature_notes': 'موقّع قانونياً.'})
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED)

        # Step 12: Chairman creates formal 5-file CouncilMeeting, invites members, quorum, secret vote, ends & issues ruling
        c_chair.post(
            reverse('decisions:phase3_meeting_create'),
            {
                'meeting_number': 'MTG-E2E-GRV-2026',
                'meeting_type': CouncilMeeting.MeetingType.EXTRAORDINARY,
                'meeting_date': str(timezone.localdate()),
                'quorum_required': '3',
                'registry_grievance_ids': [str(grv.pk)],
            },
        )
        grv.refresh_from_db()
        meeting = grv.docketed_meeting
        c_chair.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {'member_ids': [str(self.bm1.pk), str(self.bm2.pk)]})
        c_bm1.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        c_bm2.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        grv.refresh_from_db()
        ballot = grv.docketed_ballot
        c_chair.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'FULL'})
        c_bm1.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'FULL'})
        c_bm2.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'FULL'})
        c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        self.assertTrue(CouncilMeetingMinutes.objects.filter(meeting=meeting).exists())

        c_chair.post(
            reverse('grievances:issue_ruling', args=[grv.pk]),
            {
                'proposed_final_status': GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED,
                'overturn_target_decision_type': 'FULL_ACCREDITATION',
                'final_decree_number': 'GRV-DEC-E2E-2026',
                'final_resolution_notes': 'قرر المجلس بالإجماع قبول التظلم ومنح الاعتماد الكامل وإرجاع الرسوم.',
            },
        )
        grv.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN)

        # Step 13: Legal Director signs Final Ruling & dispatches to University (403 for non-Legal)
        self.assertEqual(c_chair.post(reverse('grievances:legal_sign_final_ruling', args=[grv.pk])).status_code, 403)

        legal_hub = c_legal.get('/accreditation/legal-hub/?section=1')
        self.assertEqual(legal_hub.status_code, 200)
        self.assertContains(legal_hub, 'GRV-DEC-E2E-2026')

        res = c_legal.post(
            reverse('grievances:legal_sign_final_ruling', args=[grv.pk]),
            {'ruling_legal_notes': 'تمت المصادقة القانونية النهائية والإرسال الرسمي للجامعة.'},
        )
        self.assertEqual(res.status_code, 302)
        grv.refresh_from_db()
        self.decision.refresh_from_db()
        self.app.refresh_from_db()

        # Verify automatic Decision + Application + Certificate + National Registry + Refund Directive!
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED)
        self.assertTrue(grv.is_closed)
        self.assertEqual(grv.ruling_legal_signed_by_id, self.legal.pk)
        self.assertEqual(self.decision.decision_type, AccreditationDecision.DecisionType.FULL_ACCREDITATION)
        self.assertEqual(self.app.status, ApplicationStatus.FULL_ACCREDITATION)

        cert = AccreditationCertificate.objects.get(decision=self.decision)
        self.assertEqual(cert.status, AccreditationCertificate.CertificateStatus.ACTIVE)
        self.assertTrue(cert.is_published_in_registry)
        self.assertFalse(cert.is_revoked)

        # Verify automatic Fee Refund Directive to DG Finance & University President Notification
        self.assertEqual(grv.refund_status, GrievanceAppeal.RefundStatus.PENDING_REFUND)
        self.assertTrue(Notification.objects.filter(recipient=self.finance, title__icontains=grv.grievance_number).exists())
        self.assertTrue(Notification.objects.filter(recipient=self.president, title__icontains='GRV-DEC-E2E-2026').exists())

        # Step 14: DG Finance executes Fee Refund Directive (403 for non-Finance) -> REFUNDED
        self.assertEqual(c_legal.post(reverse('grievances:finance_refund_fee', args=[grv.pk])).status_code, 403)

        fin_hub = c_fin.get('/accreditation/dg-finance-hub/?section=2')
        self.assertEqual(fin_hub.status_code, 200)
        self.assertContains(fin_hub, grv.grievance_number)

        res_ref = c_fin.post(
            reverse('grievances:finance_refund_fee', args=[grv.pk]),
            {
                'refund_voucher_number': 'GRV-REFUND-E2E-01',
                'refund_notes': 'تم إرجاع 250,000 ر.ي لحساب رئاسة جامعة حضرموت.',
            },
        )
        self.assertEqual(res_ref.status_code, 302)
        grv.refresh_from_db()
        self.assertEqual(grv.refund_status, GrievanceAppeal.RefundStatus.REFUNDED)
        self.assertEqual(grv.refund_voucher_number, 'GRV-REFUND-E2E-01')
        self.assertTrue(Notification.objects.filter(recipient=self.president, title__icontains='GRV-REFUND-E2E-01').exists())

        # Detail page renders official logos, signatures, and refund voucher cleanly (200 OK)
        c_pres = Client()
        c_pres.force_login(self.president)
        det = c_pres.get(reverse('grievances:detail', args=[grv.pk]))
        self.assertEqual(det.status_code, 200)
        self.assertContains(det, 'GRV-REFUND-E2E-01')

    def test_upheld_ruling_triggers_no_refund_and_judge_isolated_from_evaluation(self):
        # Judge must NEVER enter evaluation cycle
        c_judge = Client()
        c_judge.force_login(self.judge)
        self.assertEqual(c_judge.get('/accreditation/institutional/').status_code, 403)
        self.assertEqual(c_judge.get('/accreditation/programmatic/').status_code, 403)

        # Upheld/rejected grievance must NOT create a certificate or refund directive
        grv = GrievanceAppeal.objects.create(
            grievance_number='GRV-2026-UPH01',
            institution=self.inst,
            decision=self.decision,
            submitted_by=self.president,
            prepared_by=self.president,
            submission_date=timezone.now(),
            is_within_statutory_deadline=True,
            days_elapsed_at_submission=3,
            ground_category=GrievanceAppeal.GroundCategory.PROCEDURAL_VIOLATION,
            petition_summary='تظلم مرفوض موضوعاً',
            petition_document=SimpleUploadedFile('pet_uph.pdf', b'%PDF-1.4 uph'),
            fee_receipt_document=SimpleUploadedFile('fee_uph.pdf', b'%PDF-1.4 uph'),
            status=GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN,
            proposed_final_status=GrievanceAppeal.AppealStatus.FINAL_UPHELD,
            final_decree_number='GRV-DEC-UPH-2026',
            final_resolution_notes='رفض التظلم وتأييد قرار المجلس السابق.',
            resolved_by=self.chairman,
            resolved_at=timezone.now(),
        )
        c_legal = Client()
        c_legal.force_login(self.legal)
        c_legal.post(reverse('grievances:legal_sign_final_ruling', args=[grv.pk]))
        grv.refresh_from_db()
        self.decision.refresh_from_db()
        self.assertEqual(grv.status, GrievanceAppeal.AppealStatus.FINAL_UPHELD)
        self.assertTrue(grv.is_closed)
        self.assertEqual(grv.refund_status, GrievanceAppeal.RefundStatus.NOT_APPLICABLE)
        self.assertEqual(self.decision.decision_type, AccreditationDecision.DecisionType.DENIED)
        self.assertFalse(AccreditationCertificate.objects.filter(decision=self.decision).exists())
