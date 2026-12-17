"""
End-to-End Tests for Rebuilt Grievance Cycle — Phase 2:
  1. University President OR Quality Officer submits grievance with auto-bound Grievance FeeSchedule.
  2. Secretariat (Section 6) receives SUBMITTED petition (strict central broker) and forwards to Legal Director (SENT_TO_LEGAL).
  3. DG Finance verifies fee receipt and issues Financial Clearance Certificate (CLEARED), with strict RBAC (403 for others).
  4. Legal Director examines & signs formal compliance -> returns to Secretariat (LEGAL_SIGNED_RETURNED_SEC).
  5. Secretariat forwards legally-signed petition to Secretary General (SENT_TO_SECGEN).
  6. Secretary General elevates petition to Council Chairman (SENT_TO_CHAIRMAN), visible in Chairman Hub Section 4.
"""
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, Notification
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.decisions.models import AccreditationDecision, CouncilMeeting
from apps.grievances.models import GrievanceAppeal, GrievanceLegalReview
from apps.institutions.models import Institution
from apps.operations.models import FeeSchedule
from apps.standards.models import AccreditationTrackType


class GrievanceRebuildPhase2Tests(TestCase):
    def setUp(self):
        self.pwd = 'Phase2Pass!123'
        self.inst = Institution.objects.create(
            name='جامعة سبأ الاختبارية',
            code='SABA-GRV-P2',
            institution_type='PUBLIC',
        )
        self.quality_officer = User.objects.create_user(
            username='grv_p2_qo',
            password=self.pwd,
            role=User.Roles.INSTITUTION_OFFICER,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.president = User.objects.create_user(
            username='grv_p2_pres',
            password=self.pwd,
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secretariat = User.objects.create_user(
            username='grv_p2_sec',
            password=self.pwd,
            role=User.Roles.COUNCIL_SECRETARY,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.legal = User.objects.create_user(
            username='grv_p2_legal',
            password=self.pwd,
            role=User.Roles.LEGAL_DIRECTOR,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.finance = User.objects.create_user(
            username='grv_p2_fin',
            password=self.pwd,
            role=User.Roles.DG_FINANCE_ADMIN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secgen = User.objects.create_user(
            username='grv_p2_secgen',
            password=self.pwd,
            role=User.Roles.COUNCIL_SECRETARY_GENERAL,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='grv_p2_chair',
            password=self.pwd,
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_staff=True,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.fee_sched = FeeSchedule.objects.create(
            service_name='رسوم التظلم المؤسسي',
            fee_category=FeeSchedule.FeeCategory.GRIEVANCE_APPEAL,
            track=AccreditationTrackType.INSTITUTIONAL,
            regulatory_reference='اللائحة المالية للتظلمات',
            amount_yer=Decimal('250000.00'),
            is_active=True,
        )
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-GRV-P2-0001',
            institution=self.inst,
            applicant_user=self.quality_officer,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.DENIED,
        )
        self.meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-GRV-P2-2026-01',
            meeting_date=timezone.localdate(),
            chairperson_name='أ.د. رئيس المجلس',
        )
        self.decision = AccreditationDecision.objects.create(
            application=self.app,
            meeting=self.meeting,
            decree_number='DEC-GRV-P2-2026-01',
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decision_date=timezone.localdate(),
        )

    def test_full_phase2_routing_chain_and_financial_clearance(self):
        # 1. Quality Officer submits grievance directly (auto-binds FeeSchedule -> SUBMITTED -> Secretariat Sec 6 + Finance)
        c_qo = Client()
        c_qo.force_login(self.quality_officer)
        Notification.objects.all().delete()
        resp_sub = c_qo.post(
            reverse('grievances:submit', kwargs={'decision_pk': self.decision.pk}),
            {
                'ground_category': GrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
                'petition_summary': 'إغفال شواهد جوهرية مرفوعة ضمن التقييم الذاتي.',
                'fee_receipt_number': 'BNK-2026-7788',
                'petition_document': SimpleUploadedFile('petition.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
                'fee_receipt_document': SimpleUploadedFile('fee.pdf', b'%PDF-1.4 fee', content_type='application/pdf'),
            },
        )
        self.assertEqual(resp_sub.status_code, 302)
        g = GrievanceAppeal.objects.get(decision=self.decision)
        self.assertEqual(g.status, GrievanceAppeal.AppealStatus.SUBMITTED)
        self.assertEqual(g.fee_schedule, self.fee_sched)
        self.assertEqual(g.fee_amount, Decimal('250000.00'))
        self.assertEqual(g.fee_receipt_number, 'BNK-2026-7788')
        # Strict central broker: notified Secretariat & Finance, NOT Legal directly!
        notified_roles = set(Notification.objects.values_list('recipient__role', flat=True))
        self.assertIn(User.Roles.COUNCIL_SECRETARY, notified_roles)
        self.assertIn(User.Roles.DG_FINANCE_ADMIN, notified_roles)
        self.assertNotIn(User.Roles.LEGAL_DIRECTOR, notified_roles)

        # 2. Secretariat forwards SUBMITTED -> SENT_TO_LEGAL (Section 6)
        c_sec = Client()
        c_sec.force_login(self.secretariat)
        r_fwd_leg = c_sec.post(reverse('accreditation:sec6_forward_grievance_chair', kwargs={'grievance_pk': g.pk}))
        self.assertEqual(r_fwd_leg.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.status, GrievanceAppeal.AppealStatus.SENT_TO_LEGAL)
        self.assertEqual(g.sec_forwarded_legal_by, self.secretariat)

        # 3. DG Finance issues Financial Clearance (403 for non-Finance)
        r_forb = c_sec.post(reverse('accreditation:dg_finance_clear_grievance_fee', kwargs={'grievance_pk': g.pk}))
        self.assertEqual(r_forb.status_code, 403)

        c_fin = Client()
        c_fin.force_login(self.finance)
        r_clr = c_fin.post(
            reverse('accreditation:dg_finance_clear_grievance_fee', kwargs={'grievance_pk': g.pk}),
            {
                'clearance_action': 'APPROVE',
                'finance_clearance_number': 'FIN-CLR-GRV-2026-01',
                'finance_clearance_notes': 'تمت مطابقة سند سداد رسوم التظلم وإصدار الإخلاء المالي.',
            },
        )
        self.assertEqual(r_clr.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.finance_clearance_status, GrievanceAppeal.FinanceClearanceStatus.CLEARED)
        self.assertEqual(g.finance_clearance_number, 'FIN-CLR-GRV-2026-01')
        self.assertEqual(g.finance_cleared_by, self.finance)

        # 4. Legal Director examines & signs -> returns to Secretariat (LEGAL_SIGNED_RETURNED_SEC)
        c_leg = Client()
        c_leg.force_login(self.legal)
        r_leg = c_leg.post(
            reverse('accreditation:legal_hub_review_grievance', kwargs={'grievance_pk': g.pk}),
            {
                'standing_verified': '1',
                'deadline_verified': '1',
                'documents_complete': '1',
                'admissibility_recommendation': GrievanceLegalReview.Recommendation.ACCEPT_FORMALLY,
                'legal_notes': 'الإجراءات مطابقة للوائح والقرارات، تم التوقيع القانوني.',
            },
        )
        self.assertEqual(r_leg.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.status, GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC)

        # 5. Secretariat forwards LEGAL_SIGNED_RETURNED_SEC -> SENT_TO_SECGEN
        r_secgen = c_sec.post(reverse('accreditation:sec6_forward_grievance_secgen', kwargs={'grievance_pk': g.pk}))
        self.assertEqual(r_secgen.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.status, GrievanceAppeal.AppealStatus.SENT_TO_SECGEN)
        self.assertEqual(g.sec_forwarded_secgen_by, self.secretariat)

        # 6. Secretary General elevates SENT_TO_SECGEN -> SENT_TO_CHAIRMAN
        c_sg = Client()
        c_sg.force_login(self.secgen)
        r_elev = c_sg.post(
            reverse('accreditation:secgen_elevate_grievance', kwargs={'grievance_pk': g.pk}),
            {'secgen_memo': 'مرفوع لرئيس المجلس لتشكيل لجنة التظلم من أعضاء المجلس.'},
        )
        self.assertEqual(r_elev.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.status, GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN)
        self.assertEqual(g.secgen_elevated_by, self.secgen)

        # 7. Appears in Chairman Hub Section 4 cleanly
        c_ch = Client()
        c_ch.force_login(self.chairman)
        r_ch = c_ch.get('/decisions/chairman-hub/?section=4')
        self.assertEqual(r_ch.status_code, 200)
        self.assertContains(r_ch, g.grievance_number)
