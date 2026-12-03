from datetime import date
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification, UserDocument, DocumentShare
from apps.accounts.library_service import get_authorized_recipients
from apps.institutions.models import Institution
from apps.decisions.models import (
    CouncilPolicy,
    PolicyAcknowledgment,
    OfficialCircular,
    CircularAcknowledgment,
    CouncilMeeting,
    CouncilAgendaItem,
    SovereignTransaction,
)


class UnifiedPolicyCircularAndLibraryLifecycleTests(TestCase):
    """
    اختبار شامل للدورة الكاملة للوائح والسياسات والتعاميم الرسمية والوثائق (7 محطات)
    + عزل الصلاحيات (RBAC) + الإقرار بالعلم والتنفيذ + عزل "مكتبتي" وفق محور السكرتارية المركزي.
    """

    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة المستقبل الأهلية',
            code='FUTURE-UNI-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
        )

        def make_user(username, role, institution=None):
            return User.objects.create_user(
                username=username,
                password='password123',
                role=role,
                institution=institution,
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )

        self.uni_pres = make_user('uni_pres_pol', User.Roles.UNIVERSITY_PRESIDENT, self.inst)
        self.reviewer = make_user('rev_pol', User.Roles.EXTERNAL_REVIEWER)
        self.dg_fin = make_user('dg_fin_pol', User.Roles.DG_FINANCE_ADMIN)
        self.dg_acc = make_user('dg_acc_pol', User.Roles.DG_ACCREDITATION)
        self.dg_eval = make_user('dg_eval_pol', User.Roles.DG_EVALUATION)
        self.sec = make_user('sec_pol', User.Roles.COUNCIL_SECRETARY)
        self.legal = make_user('legal_pol', User.Roles.LEGAL_DIRECTOR)
        self.secgen = make_user('secgen_pol', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.chairman = make_user('chair_pol', User.Roles.COUNCIL_CHAIRMAN)
        self.board_member = make_user('bm_pol', User.Roles.BOARD_MEMBER)
        self.minister = make_user('min_pol', User.Roles.MINISTER)

        self.old_fee_policy = CouncilPolicy.objects.create(
            reference_code='POL-2025-001',
            title='لائحة الرسوم القديمة 2025',
            policy_type=CouncilPolicy.PolicyType.FEES_SCHEDULE,
            version_number='1.0',
            council_session_ref='جلسة سابقة',
            summary='لائحة رسوم الخدمات السابقة.',
            status=CouncilPolicy.RatificationStatus.EFFECTIVE,
            target_audience=CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS,
        )

        self.meeting = CouncilMeeting.objects.create(
            meeting_number='CM-POL-2026-01',
            meeting_date=date(2026, 12, 15),
            location='قاعة المجلس الرئيسية',
            chairperson_user=self.chairman,
            status=CouncilMeeting.MeetingStatus.UNDER_PREPARATION,
        )

    def test_7_stage_policy_lifecycle_circulars_rbac_and_library_hub_and_spoke(self):
        # ------------------------------------------------------------------
        # 0. STRICT RBAC CHECKS (University & Reviewer CANNOT create policies/circulars)
        # ------------------------------------------------------------------
        self.client.force_login(self.uni_pres)
        self.assertEqual(
            self.client.post(reverse('decisions:policy_create_draft'), {
                'title': 'محاولة جامعة', 'summary': 'ممنوع'
            }).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse('decisions:circular_create'), {
                'title': 'تعميم غير مصرح', 'body': 'ممنوع'
            }).status_code,
            403,
        )

        self.client.force_login(self.reviewer)
        self.assertEqual(
            self.client.post(reverse('decisions:policy_create_draft'), {
                'title': 'محاولة مراجع', 'summary': 'ممنوع'
            }).status_code,
            403,
        )

        # ------------------------------------------------------------------
        # 1. STAGE 1: DG Finance creates DRAFT policy superseding v1.0 -> Notifies Secretariat Sec 7
        # ------------------------------------------------------------------
        self.client.force_login(self.dg_fin)
        res = self.client.post(reverse('decisions:policy_create_draft'), {
            'title': 'لائحة الرسوم وأجور خدمات الاعتماد المحدثة 2026',
            'policy_type': CouncilPolicy.PolicyType.FEES_SCHEDULE,
            'version_number': '2.0',
            'target_audience': CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS,
            'supersedes_policy_id': str(self.old_fee_policy.pk),
            'summary': 'تحديث هيكل رسوم الاعتماد المؤسسي والبرامجي وفق المعايير الوطنية.',
        })
        self.assertEqual(res.status_code, 302)

        policy = CouncilPolicy.objects.get(title='لائحة الرسوم وأجور خدمات الاعتماد المحدثة 2026')
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.DRAFT)
        self.assertEqual(policy.proposed_by, self.dg_fin)
        self.assertTrue(policy.reference_code.startswith('POL-'))
        self.assertTrue(
            Notification.objects.filter(recipient=self.sec, title__icontains='مسودة لائحة').exists()
        )

        # University CANNOT acknowledge an unpublished DRAFT
        self.client.force_login(self.uni_pres)
        self.assertEqual(
            self.client.post(reverse('decisions:policy_acknowledge', args=[policy.pk]), {
                'implementation_status': PolicyAcknowledgment.ImplementationStatus.ACKNOWLEDGED,
            }).status_code,
            403,
        )

        # ------------------------------------------------------------------
        # 2. STAGE 2: Secretariat (Section 7) dispatches to Legal Director -> UNDER_LEGAL_REVIEW
        # ------------------------------------------------------------------
        self.client.force_login(self.sec)
        res = self.client.post(reverse('accreditation:sec7_dispatch_policy', args=[policy.pk]), {
            'target_role': User.Roles.LEGAL_DIRECTOR,
            'notes': 'للفحص القانوني والصياغة',
        })
        self.assertEqual(res.status_code, 302)
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.UNDER_LEGAL_REVIEW)

        # ------------------------------------------------------------------
        # 3. STAGE 3: Legal Director flags revision -> DG Finance revises -> Legal clears (LEGAL_CLEARED)
        # ------------------------------------------------------------------
        self.client.force_login(self.legal)
        self.client.post(reverse('accreditation:legal_hub_policy_opinion', args=[policy.pk]), {
            'legal_verdict': 'NEEDS_REVISION',
            'legal_notes': 'يرجى توضيح المادة 4 الخاصة برسوم إعادة التقييم.',
        })
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.NEEDS_LEGAL_REVISION)
        self.assertEqual(policy.legal_review_status, 'NEEDS_REVISION')
        self.assertEqual(policy.legal_reviewed_by, self.legal)

        # DG Finance revises -> back to DRAFT
        self.client.force_login(self.dg_fin)
        self.client.post(reverse('decisions:policy_revise_draft', args=[policy.pk]), {
            'version_number': '2.1',
            'summary': 'تحديث هيكل رسوم الاعتماد شاملة المادة 4 لرسوم إعادة التقييم.',
            'revision_notes': 'تم تعديل المادة 4 وفق رأي القانونية.',
        })
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.DRAFT)
        self.assertEqual(policy.version_number, '2.1')

        # Legal clears -> LEGAL_CLEARED
        self.client.force_login(self.legal)
        self.client.post(reverse('accreditation:legal_hub_policy_opinion', args=[policy.pk]), {
            'legal_verdict': 'COMPLIANT',
            'legal_notes': 'الصياغة القانونية مستوفية ومطابقة للنظام.',
        })
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.LEGAL_CLEARED)
        self.assertEqual(policy.legal_review_status, 'COMPLIANT')

        # ------------------------------------------------------------------
        # 4. STAGE 4: Secretary General elevates to Council Chairman -> SUBMITTED_TO_COUNCIL
        # ------------------------------------------------------------------
        self.client.force_login(self.secgen)
        self.client.post(reverse('accreditation:secgen_elevate_policy', args=[policy.pk]), {
            'secgen_memo': 'مرفوعة لإدراجها في جلسة المجلس بعد إجازتها قانونياً.',
        })
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.SUBMITTED_TO_COUNCIL)

        # ------------------------------------------------------------------
        # 5. STAGE 5: Chairman dockets in meeting & approves -> PENDING_RATIFICATION + SovereignTransaction
        # ------------------------------------------------------------------
        self.client.force_login(self.chairman)
        res = self.client.post(reverse('decisions:chairman_docket_policy', args=[policy.pk]), {
            'meeting_id': str(self.meeting.pk),
        })
        self.assertEqual(res.status_code, 302)
        self.assertTrue(CouncilAgendaItem.objects.filter(meeting=self.meeting, policy=policy).exists())

        res = self.client.post(reverse('decisions:chairman_approve_policy', args=[policy.pk]), {
            'policy_action': 'APPROVE',
            'notes': 'تم الإقرار بالمجلس وترفع لمعالي الوزير للمصادقة.',
        })
        self.assertEqual(res.status_code, 302)
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.PENDING_RATIFICATION)
        self.assertTrue(
            SovereignTransaction.objects.filter(
                transaction_type=SovereignTransaction.TransactionType.POLICY_RATIFICATION,
                subject__icontains=policy.title,
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=self.minister, title__icontains=policy.title).exists()
        )

        # ------------------------------------------------------------------
        # 6. STAGE 6: Minister ratifies -> RATIFIED
        # ------------------------------------------------------------------
        self.client.force_login(self.minister)
        res = self.client.post(reverse('decisions:minister_policy_ratify', args=[policy.pk]), {
            'action_decision': 'RATIFY',
            'ministerial_decree_number': 'قرار وزاري 88/2026',
            'minister_directive': 'يُعمل بها من تاريخ صدورها.',
        })
        self.assertEqual(res.status_code, 302)
        policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.RATIFIED)
        self.assertEqual(policy.ministerial_decree_number, 'قرار وزاري 88/2026')

        # ------------------------------------------------------------------
        # 7. STAGE 7: Publish & Enforce -> EFFECTIVE + Old Policy SUPERSEDED + Sync + Enforcement Hook
        # ------------------------------------------------------------------
        self.client.force_login(self.chairman)
        res = self.client.post(reverse('decisions:policy_publish_enforce', args=[policy.pk]))
        self.assertEqual(res.status_code, 302)

        policy.refresh_from_db()
        self.old_fee_policy.refresh_from_db()
        self.assertEqual(policy.status, CouncilPolicy.RatificationStatus.EFFECTIVE)
        self.assertEqual(self.old_fee_policy.status, CouncilPolicy.RatificationStatus.SUPERSEDED)

        # Library sync & notifications reached University President + Financial Operational Hook
        self.assertTrue(
            DocumentShare.objects.filter(recipient=self.uni_pres, document__title__icontains=policy.title).exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=self.dg_fin, title__icontains='توجيه تنفيذي مالي').exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=self.uni_pres, title__icontains=policy.title).exists()
        )

        # University President accesses National Registry & confirms full implementation
        self.client.force_login(self.uni_pres)
        reg_resp = self.client.get(reverse('decisions:policies_registry'))
        self.assertEqual(reg_resp.status_code, 200)
        self.assertContains(reg_resp, policy.title)

        ack_resp = self.client.post(reverse('decisions:policy_acknowledge', args=[policy.pk]), {
            'implementation_status': PolicyAcknowledgment.ImplementationStatus.IMPLEMENTED,
            'compliance_notes': 'تم تعميم لائحة الرسوم الجديدة على الشؤون المالية بالجامعة.',
        })
        self.assertEqual(ack_resp.status_code, 302)
        ack = PolicyAcknowledgment.objects.get(policy=policy, user=self.uni_pres)
        self.assertEqual(ack.implementation_status, PolicyAcknowledgment.ImplementationStatus.IMPLEMENTED)
        self.assertEqual(ack.institution, self.inst)

        # ------------------------------------------------------------------
        # 8. OFFICIAL CIRCULAR LIFECYCLE & AUDIENCE ISOLATION
        # ------------------------------------------------------------------
        self.client.force_login(self.secgen)
        res = self.client.post(reverse('decisions:circular_create'), {
            'title': 'تعميم للجامعات بشأن تقارير المتابعة السنوية',
            'circular_type': OfficialCircular.CircularType.SECRETARIAT_CIRCULAR,
            'target_audience': CouncilPolicy.TargetAudience.UNIVERSITIES_ONLY,
            'body': 'يُرجى رفع تقارير المتابعة السنوية عبر النظام قبل نهاية الشهر.',
            'publish_now': '1',
        })
        self.assertEqual(res.status_code, 302)
        circular = OfficialCircular.objects.get(title='تعميم للجامعات بشأن تقارير المتابعة السنوية')
        self.assertTrue(circular.is_published)

        # University President receives & acknowledges circular
        self.client.force_login(self.uni_pres)
        self.assertEqual(
            self.client.post(reverse('decisions:circular_acknowledge', args=[circular.pk]), {
                'notes': 'تم العلم والتوجيه لعمادة الجودة.',
            }).status_code,
            302,
        )
        self.assertTrue(CircularAcknowledgment.objects.filter(circular=circular, user=self.uni_pres).exists())

        # External Reviewer is OUTSIDE UNIVERSITIES_ONLY audience -> 403 Forbidden
        self.client.force_login(self.reviewer)
        self.assertEqual(
            self.client.post(reverse('decisions:circular_acknowledge', args=[circular.pk])).status_code,
            403,
        )

        # ------------------------------------------------------------------
        # 9. STRICT HUB & SPOKE ISOLATION IN "MY LIBRARY" (get_authorized_recipients)
        # ------------------------------------------------------------------
        uni_targets = list(get_authorized_recipients(self.uni_pres))
        self.assertIn(self.sec, uni_targets)
        self.assertIn(self.secgen, uni_targets)
        self.assertNotIn(self.dg_acc, uni_targets)
        self.assertNotIn(self.dg_eval, uni_targets)
        self.assertNotIn(self.dg_fin, uni_targets)
        self.assertNotIn(self.reviewer, uni_targets)
        self.assertNotIn(self.board_member, uni_targets)

        rev_targets = list(get_authorized_recipients(self.reviewer))
        self.assertIn(self.sec, rev_targets)
        self.assertIn(self.secgen, rev_targets)
        self.assertNotIn(self.uni_pres, rev_targets)
        self.assertNotIn(self.dg_eval, rev_targets)
        self.assertNotIn(self.board_member, rev_targets)
