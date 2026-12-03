"""
Automated Test Suite for DG Evaluation & External Review 5-Section Hub (المرحلة الثالثة)
Verifies strict RBAC, all 5 sections rendering, portal auto-routing, inline Team Formation
(Section 1 -> Secretariat Section 4), inline Visit Plan submission (Section 2 -> Secretariat Section 4),
Final External Report Endorsement & Return-with-Notes (Section 3 -> Secretariat Section 9 / 3),
Section 4 Evaluator Registry search, and Section 5 Archive.
"""
from datetime import date, timedelta
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    ConflictOfInterestDeclaration,
    FinalExternalEvaluationReport,
)


class DGEvaluationHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة تعز الأهلية',
            code='TAIZ-EV-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='تعز',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الصيدلة')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس صيدلة سريرية', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير الصيدلة',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.dg_eval = self._mk_user('dg_eval_hub_u', User.Roles.DG_EVALUATION)
        self.secretary = self._mk_user('sec_eval_peer', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk_user('dg_acc_eval_peer', User.Roles.DG_ACCREDITATION)
        self.uni_qo = self._mk_user('uni_qo_eval_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)
        self.chair = self._mk_user('chair_eval_hub', User.Roles.EXTERNAL_REVIEWER, spec='جودة التعليم الطبي', certified=True)
        self.member = self._mk_user('member_eval_hub', User.Roles.EXTERNAL_REVIEWER, spec='صيدلة سريرية', certified=True)

    def _mk_user(self, username, role, inst=None, spec='', certified=False):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            specialization=spec,
            is_certified_evaluator=certified,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_dg_evaluation_5_sections_rbac_and_broker_workflows(self):
        # 1. Strict RBAC: Only DG_EVALUATION may enter DG Evaluation Hub
        for u in [self.secretary, self.dg_acc, self.chair, self.uni_qo]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:dg_evaluation_hub')).status_code, 403)

        # 2. Portal auto-routes DG_EVALUATION & all 5 sections render HTTP 200
        self.client.force_login(self.dg_eval)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        for sec in range(1, 6):
            r = self.client.get(f"{reverse('accreditation:dg_evaluation_hub')}?section={sec}")
            self.assertEqual(r.status_code, 200)

        # 3. Section 1: Assign Team from Hub -> notifies COUNCIL_SECRETARY ONLY & returns to Hub Section 1
        app = AccreditationApplication.objects.create(
            application_number='CAQA-EV-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.REFERRED_TO_EVALUATION,
        )
        hub = SecretariatHubState.for_app(app)
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
        hub.save()

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:assign_review_team', kwargs={'pk': app.pk}),
            {'chairperson': str(self.chair.pk), 'members': [str(self.member.pk)], 'from_hub': '1'},
        )
        self.assertRedirects(resp, '/accreditation/dg-evaluation-hub/?section=1')
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 4. Section 2: After clean COI, submit Visit Plan from Hub -> notifies COUNCIL_SECRETARY ONLY
        ConflictOfInterestDeclaration.objects.create(
            application=app, reviewer=self.chair, is_conflict_acknowledged=False
        )
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
        hub.save()

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_dispatch_visit_plan', kwargs={'pk': app.pk}),
            {
                'start_date': str(date.today() + timedelta(days=4)),
                'end_date': str(date.today() + timedelta(days=6)),
                'visit_location': 'الحرم الجامعي بتعز',
                'agenda_details': 'خطة الزيارة الميدانية الكاملة',
                'from_hub': '1',
            },
        )
        self.assertRedirects(resp, '/accreditation/dg-evaluation-hub/?section=2')
        hub.refresh_from_db()
        self.assertEqual(hub.desk_status, SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_RECEIVED_FROM_DG_EVAL)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 5. Section 3: Return-with-notes & Technical Endorsement of Final Report -> Secretariat Section 3 / Section 9
        final_rep = FinalExternalEvaluationReport.objects.create(
            application=app,
            cover_title='التقرير النهائي لتقييم جامعة تعز',
            executive_summary='ملخص التقرير النهائي',
            is_signed_by_chair=True,
        )
        hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL
        hub.save()

        # Return with notes first
        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_eval_endorse_final', kwargs={'pk': app.pk}),
            {'endorse_decision': 'RETURN', 'notes': 'يرجى استكمال جدول المؤشرات في المعيار الثاني'},
        )
        self.assertRedirects(resp, '/accreditation/dg-evaluation-hub/?section=3')
        hub.refresh_from_db()
        self.assertEqual(hub.final_report_status, SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # Approve final report -> ready in Section 9 for Secretary General
        hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL
        hub.save()
        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:dg_eval_endorse_final', kwargs={'pk': app.pk}),
            {'endorse_decision': 'APPROVE', 'notes': 'معتمد فنياً ومطابق للمعايير'},
        )
        self.assertRedirects(resp, '/accreditation/dg-evaluation-hub/?section=3')
        hub.refresh_from_db()
        final_rep.refresh_from_db()
        self.assertTrue(hub.ready_for_secgen)
        self.assertEqual(final_rep.workflow_stage, FinalExternalEvaluationReport.WorkflowStep.REGISTERED_AND_REFERRED)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 6. Section 4 Evaluator Registry search & Section 5 Archive
        r4 = self.client.get(f"{reverse('accreditation:dg_evaluation_hub')}?section=4&q=صيدلة&certified=1")
        self.assertEqual(r4.status_code, 200)
        self.assertContains(r4, 'صيدلة سريرية')

        r5 = self.client.get(f"{reverse('accreditation:dg_evaluation_hub')}?section=5")
        self.assertEqual(r5.status_code, 200)
        self.assertContains(r5, 'الحرم الجامعي بتعز')
