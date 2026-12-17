"""
End-to-End Integration & Strict RBAC Test Suite for the Unified Secretariat Central Hub (9 Sections)
====================================================================================================
Verifies:
- Single unified COUNCIL_SECRETARY acts as the central broker between Universities, External Reviewers,
  Directorates General, Grievance Committee, Higher Authorities, and Secretary General.
- All 9 sections render cleanly (HTTP 200) and reject unauthorized roles (HTTP 403).
- Exclusive notification routing at every handoff across Sections 1 through 9.
"""
from datetime import date, timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardCategory, StandardIndicator, StandardVersion
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    SecretariatItemDispatch,
    SecretariatActionLog,
    SelfStudyReport,
    EvidenceDocument,
    IndicatorEvaluationScore,
)
from apps.decisions.models import (
    AccreditationDecision,
    CouncilMeeting,
    CouncilPolicy,
    BoardNomination,
    CouncilEvaluationDossier,
)
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal


class UnifiedSecretariatHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة سبأ الأهلية',
            code='SABA-SEC-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.SINGLE_COLLEGE,
            governorate='صنعاء',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الطب والعلوم الصحية')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس الطب العام', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1', title='معايير الاعتماد 2026', track=AccreditationTrackType.PROGRAMMATIC, status=StandardVersion.VersionStatus.ACTIVE
        )
        self.cat = StandardCategory.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC, code='S1', title='المعيار الأول: الرسالة والحوكمة', order=1, version=self.version
        )
        self.ind = StandardIndicator.objects.create(
            category=self.cat, code='S1.1', title='وضوح الرسالة والأهداف', order=1
        )

        # Users
        self.uni_qo = self._mk_user('sec_test_qo', User.Roles.INSTITUTION_OFFICER, inst=self.inst, college=self.college)
        self.uni_pres = self._mk_user('sec_test_pres', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.secretary = self._mk_user('sec_test_hub', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk_user('sec_test_dg_acc', User.Roles.DG_ACCREDITATION)
        self.dg_fin = self._mk_user('sec_test_dg_fin', User.Roles.DG_FINANCE_ADMIN)
        self.dg_eval = self._mk_user('sec_test_dg_eval', User.Roles.DG_EVALUATION)
        self.secgen = self._mk_user('sec_test_secgen', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.chair = self._mk_user('sec_test_chair', User.Roles.EXTERNAL_REVIEWER)
        self.member = self._mk_user('sec_test_member', User.Roles.EXTERNAL_REVIEWER)
        self.grievance_chair = self._mk_user('sec_test_grv_chair', User.Roles.GRIEVANCE_COMMITTEE_MEMBER)
        self.legal_dir = self._mk_user('sec_test_legal', User.Roles.LEGAL_DIRECTOR)
        self.minister = self._mk_user('sec_test_minister', User.Roles.MINISTER)
        self.chairman = self._mk_user('sec_test_chairman', User.Roles.COUNCIL_CHAIRMAN)

    def _mk_user(self, username, role, inst=None, college=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            college=college,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def _login(self, user):
        self.client.force_login(user)

    def _clear_notifs(self):
        Notification.objects.all().delete()

    def _notif_roles(self):
        return set(Notification.objects.values_list('recipient__role', flat=True))

    def test_complete_9_section_secretariat_central_broker_lifecycle(self):
        # 0. Strict RBAC: Non-Secretariat roles get 403 on Secretariat Hub
        for forbidden_user in [self.uni_pres, self.dg_acc, self.dg_eval, self.chair]:
            self._login(forbidden_user)
            resp = self.client.get(reverse('accreditation:secretariat_hub'))
            self.assertEqual(resp.status_code, 403)

        # Verify all 9 sections render HTTP 200 for COUNCIL_SECRETARY (and /portal/secretariat/ routes to hub)
        self._login(self.secretary)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        for sec_num in range(1, 10):
            resp = self.client.get(f"{reverse('accreditation:secretariat_hub')}?section={sec_num}")
            self.assertEqual(resp.status_code, 200)

        # ======================================================================
        # SECTION 1: University submits App -> ONLY Secretariat receives it!
        # ======================================================================
        app = AccreditationApplication.objects.create(
            application_number='CAQA-SEC-2026-001',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
        )
        self._clear_notifs()
        self._login(self.uni_pres)
        resp = self.client.post(
            reverse('accreditation:president_endorse', kwargs={'pk': app.pk}),
            {'president_decree_ref': 'DEC-100', 'confirm_president_signature': '1'},
        )
        self.assertEqual(resp.status_code, 302)
        hub = SecretariatHubState.objects.get(application=app)
        self.assertEqual(hub.app_intake_status, SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI)
        # EXCLUSIVE NOTIFICATION TO COUNCIL_SECRETARY ONLY (NOT DG_ACCREDITATION!)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Secretariat sends App from Section 1 -> DG_ACCREDITATION ONLY
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec1_send_dg_acc', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.app_intake_status, SecretariatHubState.AppIntakeStatus.SENT_TO_DG_ACC)
        self.assertEqual(self._notif_roles(), {User.Roles.DG_ACCREDITATION})

        # DG_ACCREDITATION signs -> auto-returns to Secretariat & saves in Section 8 (READY_FOR_FINANCE)
        self._clear_notifs()
        self._login(self.dg_acc)
        resp = self.client.post(
            reverse('accreditation:dg_acc_sign_app', kwargs={'pk': app.pk}),
            {'sign_decision': 'SIGN', 'notes': 'مستوفٍ وموقّع'},
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.app_intake_status, SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED)
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.READY_FOR_FINANCE)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # ======================================================================
        # SECTION 8: Financial Tasks & Clearances
        # ======================================================================
        # Secretariat sends signed app from Section 8 -> DG_FINANCE_ADMIN ONLY
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec8_send_dg_finance', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE)
        self.assertEqual(self._notif_roles(), {User.Roles.DG_FINANCE_ADMIN})

        # DG_FINANCE_ADMIN determines cost -> returns automatically to Secretariat Section 8
        self._clear_notifs()
        self._login(self.dg_fin)
        resp = self.client.post(
            reverse('accreditation:dg_finance_determine_cost', kwargs={'pk': app.pk}),
            {'cost_amount': '2500000', 'cost_currency': 'YER', 'cost_breakdown_notes': 'رسوم الاعتماد البرامجي'},
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.COST_RECEIVED_FROM_FINANCE)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Secretariat sends cost & approval to Institution
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec8_send_cost_uni', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        hub.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION)
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.SENT_COST_TO_UNI)

        # University President pays -> DG Finance confirms clearance -> Section 8 shows FINANCIALLY_CLEARED
        inv = app.invoices.first()
        self.assertIsNotNone(inv)
        self._login(self.uni_pres)
        self.client.post(
            reverse('operations:invoice_detail', kwargs={'pk': inv.pk}),
            {'upload_proof': '1', 'payment_reference': 'BNK-2026-999'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.PAID_PENDING_CLEARANCE)

        self._clear_notifs()
        self._login(self.dg_fin)
        self.client.post(
            reverse('operations:invoice_detail', kwargs={'pk': inv.pk}),
            {'confirm_payment': '1'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.finance_status, SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED)
        self.assertIn(User.Roles.COUNCIL_SECRETARY, self._notif_roles())

        # ======================================================================
        # SECTION 2 -> SECTION 4: SSR Submission -> Desk Review -> DG Acc Sign -> DG Eval -> Team -> COI -> SSR -> Visit Plan
        # ======================================================================
        EvidenceDocument.objects.create(
            application=app, indicator=self.ind, code='EV-1', title='شاهد الرسالة'
        )
        self._clear_notifs()
        self._login(self.uni_qo)
        resp = self.client.post(
            reverse('accreditation:self_study_edit', kwargs={'pk': app.pk}),
            {
                'executive_summary': 'ملخص التقييم الذاتي',
                'internal_committee_names': 'لجنة الجودة الداخلية',
                'submit_ssr_officially': '1',
            },
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.uni_report_status, SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI)
        # EXCLUSIVE NOTIFICATION TO COUNCIL_SECRETARY ONLY (Section 2)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 2 -> Refer to Desk Review (Section 4)
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec2_refer_desk', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.PENDING_DESK_REVIEW)

        # Section 4: Conduct Desk Review -> DESK_COMPLETED
        resp = self.client.post(
            reverse('accreditation:desk_review_process', kwargs={'pk': app.pk}),
            {'decision': 'ACCEPTED', 'completeness_percentage': '95', 'formal_criteria_met': 'on'},
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.DESK_COMPLETED)

        # Section 4: Send Desk-Reviewed SSR to DG_ACCREDITATION for signature
        self._clear_notifs()
        resp = self.client.post(reverse('accreditation:sec4_send_ssr_dg_acc', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_ACC_FOR_SIGN)
        self.assertEqual(self._notif_roles(), {User.Roles.DG_ACCREDITATION})

        # DG_ACCREDITATION signs SSR -> auto-returns to Secretariat Section 4
        self._clear_notifs()
        self._login(self.dg_acc)
        resp = self.client.post(
            reverse('accreditation:dg_acc_sign_ssr', kwargs={'pk': app.pk}),
            {'sign_decision': 'SIGN', 'notes': 'تم توقيع الفحص المكتبي والتقييم الذاتي'},
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.DG_ACC_SIGNED_SSR)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 4: Send Signed SSR to DG_EVALUATION
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec4_send_dg_eval', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL)
        self.assertEqual(self._notif_roles(), {User.Roles.DG_EVALUATION})

        # DG_EVALUATION assigns Team -> notifies COUNCIL_SECRETARY ONLY (Section 4) with team roster report!
        self._clear_notifs()
        self._login(self.dg_eval)
        resp = self.client.post(
            reverse('accreditation:assign_review_team', kwargs={'pk': app.pk}),
            {'chairperson': str(self.chair.pk), 'members': [str(self.member.pk)]},
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 4: Secretariat dispatches Team Assignment -> notifies Chairperson & Member
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec4_dispatch_team', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI)
        self.assertEqual(self._notif_roles(), {User.Roles.EXTERNAL_REVIEWER})

        # Chairperson signs clean COI -> notifies COUNCIL_SECRETARY ONLY (Section 4)
        self._clear_notifs()
        self._login(self.chair)
        resp = self.client.post(reverse('accreditation:coi_declare', kwargs={'pk': app.pk}), {})
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.COI_ACCEPTED_READY_FOR_SSR)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 4: Secretariat dispatches SSR & Evidences to Team
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec4_dispatch_ssr_team', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        app.review_team.refresh_from_db()
        self.assertTrue(app.review_team.dossier_dispatched_to_team)
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM)
        self.assertEqual(self._notif_roles(), {User.Roles.EXTERNAL_REVIEWER})

        # DG_EVALUATION creates Visit Plan -> notifies COUNCIL_SECRETARY ONLY
        self._clear_notifs()
        self._login(self.dg_eval)
        resp = self.client.post(
            reverse('accreditation:dg_dispatch_visit_plan', kwargs={'pk': app.pk}),
            {
                'start_date': str(date.today() + timedelta(days=5)),
                'end_date': str(date.today() + timedelta(days=7)),
                'visit_location': 'الحرم الجامعي الرئيسي',
                'agenda_details': 'خطة الزيارة الميدانية',
            },
        )
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 4: Secretariat sends Visit Plan to Chairperson
        self._clear_notifs()
        self._login(self.secretary)
        resp = self.client.post(reverse('accreditation:sec_send_visit_plan_chair', kwargs={'pk': app.pk}), {'next_section': '4'})
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR)
        self.assertEqual(self._notif_roles(), {User.Roles.EXTERNAL_REVIEWER})

        # ======================================================================
        # SECTION 3 -> SECTION 5 -> SECTION 9: Reviewer Reports -> Archive / Forward -> Dispatch to SecGen
        # ======================================================================
        IndicatorEvaluationScore.objects.create(
            application=app, indicator=self.ind, evaluator=self.chair, score_level='FULLY_MET'
        )
        # 3a. Chairperson submits Preliminary Comparison Report -> lands in Section 3
        self._clear_notifs()
        self._login(self.chair)
        self.client.post(
            reverse('accreditation:preliminary_comparison_report', kwargs={'pk': app.pk}),
            {'action': 'submit_preliminary_report', 'desk_findings': 'نتائج المقارنة الأولية'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.prelim_report_status, SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # 3b. Chairperson submits Stage 4 Visit Minutes -> lands in Section 3
        self._clear_notifs()
        self.client.post(
            reverse('accreditation:reviewer_visit_minutes_manage', kwargs={'pk': app.pk}),
            {'action': 'sign_and_submit', 'field_observations': 'شواهد الزيارة الميدانية'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.site_visit_evidence_status, SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # 3c. Chairperson submits Final External Evaluation Report -> lands in Section 3
        self._clear_notifs()
        self.client.post(
            reverse('accreditation:final_external_report_edit', kwargs={'pk': app.pk}),
            {'action': 'sign_and_submit_to_dg', 'executive_summary': 'التقرير النهائي المجمع'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.final_report_status, SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # Section 3: Secretariat forwards Final Report to DG_EVALUATION (also archives in Section 5 & prepares Section 9)
        self._clear_notifs()
        self._login(self.secretary)
        self.client.post(
            reverse('accreditation:sec3_external_action', kwargs={'pk': app.pk}),
            {'report_kind': 'final', 'action_mode': 'send_dg_eval'},
        )
        hub.refresh_from_db()
        self.assertEqual(hub.final_report_status, SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL)
        self.assertTrue(hub.archived_in_ready_reports)
        self.assertTrue(hub.ready_for_secgen)
        self.assertEqual(self._notif_roles(), {User.Roles.DG_EVALUATION})

        # Section 9: Secretariat dispatches complete ready dossier to Secretary General ONLY!
        self._clear_notifs()
        resp = self.client.post(reverse('accreditation:sec9_dispatch_secgen', kwargs={'pk': app.pk}))
        self.assertEqual(resp.status_code, 302)
        hub.refresh_from_db()
        self.assertTrue(hub.sent_to_secgen)
        dossier = CouncilEvaluationDossier.objects.get(application=app)
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY_GENERAL})

        # ======================================================================
        # SECTION 6 (Grievances) & SECTION 7 (Policies & Nominations)
        # ======================================================================
        mtg = CouncilMeeting.objects.create(
            meeting_number='MTG-SEC-2026-01',
            meeting_date=date.today(),
            location='مقر المجلس',
        )
        decision = AccreditationDecision.objects.create(
            application=app,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decree_number='DEC-GRV-2026-1',
            decision_date=date.today(),
            legal_justifications='مبررات القرار',
        )
        pdf = SimpleUploadedFile('petition.pdf', b'%PDF-1.4 test', content_type='application/pdf')
        grv = RegistryGrievanceAppeal.objects.create(
            grievance_number='GRV-2026-0099',
            institution=self.inst,
            decision=decision,
            submitted_by=self.uni_pres,
            ground_category=RegistryGrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
            petition_summary='ملخص التظلم',
            petition_document=pdf,
            fee_receipt_document=pdf,
            status=RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
        )
        # Forward incoming grievance to Legal Director (rebuilt Grievance Cycle Stage 2: Secretariat -> Legal Director)
        self._clear_notifs()
        self.client.post(reverse('accreditation:sec6_forward_grievance_chair', kwargs={'grievance_pk': grv.pk}))
        self.assertIn(User.Roles.LEGAL_DIRECTOR, self._notif_roles())

        # Send Final Council Grievance Ruling to Institution
        grv.status = RegistryGrievanceAppeal.AppealStatus.FINAL_OVERTURNED_GRANTED
        grv.save(update_fields=['status'])
        self._clear_notifs()
        self.client.post(reverse('accreditation:sec6_send_grievance_ruling_uni', kwargs={'grievance_pk': grv.pk}))
        self.assertIn(User.Roles.UNIVERSITY_PRESIDENT, self._notif_roles())

        # Section 7: Policy & BoardNomination dispatch to Higher Authority
        policy = CouncilPolicy.objects.create(
            title='اللائحة التنفيذية للاعتماد 2026',
            council_session_ref='جلسة 10/2026',
            summary='خلاصة اللائحة',
        )
        nom = BoardNomination.objects.create(
            nominee_name='أ.د. محمد الصبري',
            specialization='هندسة البرمجيات',
            current_institution='جامعة صنعاء',
            cv_summary='خبرات أكاديمية',
        )
        self._clear_notifs()
        self.client.post(
            reverse('accreditation:sec7_dispatch_policy', kwargs={'policy_pk': policy.pk}),
            {'target_role': User.Roles.MINISTER},
        )
        self.assertEqual(self._notif_roles(), {User.Roles.MINISTER})

        self._clear_notifs()
        self.client.post(
            reverse('accreditation:sec7_dispatch_nomination', kwargs={'nomination_pk': nom.pk}),
            {'target_role': User.Roles.COUNCIL_CHAIRMAN},
        )
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_CHAIRMAN})
        self.assertGreaterEqual(SecretariatItemDispatch.objects.count(), 4)
        self.assertGreaterEqual(SecretariatActionLog.objects.count(), 12)

    def test_quality_officer_indicators_ssr_and_evidences_arrive_at_secretariat_sec2(self):
        """
        التحقق المباشر من وصول تقرير التقييم الذاتي (عبر صفحة المؤشرات التفصيلية)
        والأدلة والشواهد المرفوعة من مسؤول الجودة حصراً إلى سكرتارية الأمانة العامة (القسم 2)
        مع إمكانية عرض التقرير وتنزيل الشواهد فعلياً دون أي تجاوز للإدارات.
        """
        app = AccreditationApplication.objects.create(
            application_number='CAQA-SSR-VERIFY-2026',
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            track=AccreditationTrackType.PROGRAMMATIC,
            standard_version=self.version,
            status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
        )
        hub = SecretariatHubState.for_app(app)
        hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
        hub.finance_status = SecretariatHubState.FinanceStatus.FINANCIALLY_CLEARED
        hub.save()

        # 1. Quality Officer uploads an Evidence PDF -> notifies ONLY COUNCIL_SECRETARY (Section 2)
        self._clear_notifs()
        self._login(self.uni_qo)
        ev_pdf = SimpleUploadedFile('governance_charter.pdf', b'%PDF-1.4 evidence content', content_type='application/pdf')
        resp_ev = self.client.post(
            reverse('accreditation:evidence_manage', kwargs={'pk': app.pk}),
            {
                'indicator': str(self.ind.pk),
                'code': 'EV-001',
                'title': 'لائحة الحوكمة المعتمدة للكلية',
                'description': 'شاهد رسمي للمعيار الأول',
                'document_file': ev_pdf,
            },
        )
        self.assertEqual(resp_ev.status_code, 302)
        self.assertEqual(app.evidences.count(), 1)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})

        # 2. Quality Officer submits detailed Indicators SSR -> updates Hub Section 2 & notifies ONLY COUNCIL_SECRETARY
        self._clear_notifs()
        resp_ssr = self.client.post(
            reverse('accreditation:self_study_indicators_edit', kwargs={'pk': app.pk}),
            {
                f'compliance_{self.ind.pk}': 'FULL',
                f'justification_{self.ind.pk}': 'تحقق كامل مدعوم بالشاهد EV-001',
                'executive_summary': 'ملخص التقييم الذاتي المكتمل للشواهد',
                'internal_committee_names': 'لجنة ضمان الجودة الداخلية',
                'submit_self_study_official': '1',
            },
        )
        self.assertEqual(resp_ssr.status_code, 302)
        app.refresh_from_db()
        hub.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.SELF_EVALUATION_SUBMITTED)
        self.assertTrue(app.self_study_report.is_locked)
        self.assertEqual(hub.uni_report_status, SecretariatHubState.UniReportStatus.SSR_RECEIVED_FROM_UNI)
        self.assertEqual(self._notif_roles(), {User.Roles.COUNCIL_SECRETARY})
        sec_notif = Notification.objects.filter(recipient=self.secretary).order_by('-created_at').first()
        self.assertEqual(sec_notif.url, '/accreditation/secretariat-hub/?section=2')

        # 3. Council Secretary opens Section 2, views SSR report, views Evidences list, and downloads Evidence PDF
        self._login(self.secretary)
        sec2_resp = self.client.get(reverse('accreditation:secretariat_hub') + '?section=2')
        self.assertEqual(sec2_resp.status_code, 200)
        self.assertContains(sec2_resp, app.application_number)

        ssr_view_resp = self.client.get(reverse('accreditation:self_study_report_view', kwargs={'pk': app.pk}))
        self.assertEqual(ssr_view_resp.status_code, 200)
        self.assertContains(ssr_view_resp, 'ملخص التقييم الذاتي المكتمل للشواهد')

        ev_list_resp = self.client.get(reverse('accreditation:evidence_manage', kwargs={'pk': app.pk}))
        self.assertEqual(ev_list_resp.status_code, 200)
        self.assertContains(ev_list_resp, 'لائحة الحوكمة المعتمدة للكلية')

        ev_obj = app.evidences.first()
        ev_dl_resp = self.client.get(reverse('accreditation:evidence_download', kwargs={'pk': ev_obj.pk}))
        self.assertEqual(ev_dl_resp.status_code, 200)
        ev_dl_resp.close()
