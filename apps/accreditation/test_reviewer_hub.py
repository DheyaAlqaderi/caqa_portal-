"""
Automated Test Suite for External Reviewer Dual-Role Hub (المرحلة السابعة)
Verifies strict RBAC, Secretariat broker isolation (hidden while TEAM_ASSIGNED_AT_SEC),
Chair Hub (4 sections) vs Member Hub (3 sections) separation, COI & SSR unlock gating,
inline Member task submission notifying Chair ONLY, and dual-role switching.
"""
from datetime import date
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardCategory, StandardIndicator, StandardVersion
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ReviewTeam,
    ReviewTeamMember,
    ConflictOfInterestDeclaration,
    ReviewerTaskAssignment,
    SecretariatHubState,
)


class ReviewerDualRoleHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة الحديدة الأهلية',
            code='HOD-REV-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.SINGLE_COLLEGE,
            governorate='الحديدة',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية العلوم الإدارية')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس نظم معلومات', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير البرامج 2026',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.cat = StandardCategory.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC, code='R1', title='المعيار الأول', order=1, version=self.version
        )
        self.ind = StandardIndicator.objects.create(category=self.cat, code='R1.1', title='مؤشر 1', order=1)

        self.chair = self._mk_user('rev_hub_chair', User.Roles.EXTERNAL_REVIEWER)
        self.member = self._mk_user('rev_hub_member', User.Roles.EXTERNAL_REVIEWER)
        self.secretary = self._mk_user('sec_rev_peer', User.Roles.COUNCIL_SECRETARY)
        self.uni_qo = self._mk_user('qo_rev_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_chair_4_sections_and_member_3_sections_separation_and_workflows(self):
        # 1. Strict RBAC: Non-EXTERNAL_REVIEWER gets 403
        for u in [self.secretary, self.uni_qo]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:reviewer_hub')).status_code, 403)

        app = AccreditationApplication.objects.create(
            application_number='CAQA-REV-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.PANEL_ASSIGNED,
        )
        team = ReviewTeam.objects.create(
            application=app,
            decree_number='TM-2026-01',
            formation_date=date.today(),
            chairperson=self.chair,
        )
        ReviewTeamMember.objects.create(team=team, user=self.chair, role_in_team=ReviewTeamMember.PanelRole.CHAIRPERSON)
        ReviewTeamMember.objects.create(team=team, user=self.member, role_in_team=ReviewTeamMember.PanelRole.QUALITY_EXPERT)

        # 2. Broker Isolation: While TEAM_ASSIGNED_AT_SEC, neither Chair nor Member sees the app!
        hub = SecretariatHubState.for_app(app)
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
        hub.save()

        self.client.force_login(self.chair)
        r = self.client.get(reverse('portal:reviewer_dashboard'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'CAQA-REV-2026-01')

        # 3. Once Secretariat dispatches Team Assignment -> Chair gets 4 sections, Member gets 3 sections
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI
        hub.save()

        self.client.force_login(self.chair)
        for sec in range(1, 5):
            r = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=chair&section={sec}")
            self.assertEqual(r.status_code, 200)
        r_c1 = self.client.get(f"{reverse('accreditation:reviewer_hub')}?section=1")
        self.assertContains(r_c1, 'بوابة رئيس فريق التقييم الخارجي')
        self.assertContains(r_c1, 'CAQA-REV-2026-01')

        self.client.force_login(self.member)
        for sec in range(1, 4):
            r = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=member&section={sec}")
            self.assertEqual(r.status_code, 200)
        # Member trying to force ?mode=chair still stays in member mode (no Chair-only controls!)
        r_m_force = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=chair&section=1")
        self.assertContains(r_m_force, 'بوابة عضو فريق التقييم الخارجي')
        self.assertNotContains(r_m_force, 'توزيع المهام على أعضاء الفريق')

        # 4. After clean COI & Secretariat dispatching SSR -> Section 2 unlocks & Member submits task from Hub Section 3
        ConflictOfInterestDeclaration.objects.create(application=app, reviewer=self.chair, is_conflict_acknowledged=False)
        ConflictOfInterestDeclaration.objects.create(application=app, reviewer=self.member, is_conflict_acknowledged=False)
        team.dossier_dispatched_to_team = True
        team.save(update_fields=['dossier_dispatched_to_team'])
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
        hub.save()

        # Before Preliminary Visit Plan -> Rubrics stays locked; after Visit Plan -> unlocks!
        r_m2_locked = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=member&section=2")
        self.assertContains(r_m2_locked, 'الزيارة الأولية ومطابقة التقييم الذاتي والشواهد')

        from apps.site_visits.models import SiteVisitSchedule
        SiteVisitSchedule.objects.create(
            application=app,
            plan_title='الزيارة الأولية ومطابقة التقييم الذاتي والشواهد',
            start_date=date.today(),
            end_date=date.today(),
            visit_location='المقر الرئيسي',
            agenda_details='جدول الزيارة الأولية',
        )
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
        hub.save()
        r_m2 = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=member&section=2")
        self.assertContains(r_m2, 'تعبئة استمارة التقييم المعياري ومطابقة الشواهد')

        task = ReviewerTaskAssignment.objects.create(
            application=app,
            review_team=team,
            assigned_by=self.chair,
            assigned_to=self.member,
            standard_category=self.cat,
            title='تقييم المعيار الأول والشواهد',
            instructions='فحص جميع شواهد المعيار الأول',
        )
        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:team_task_submit', kwargs={'task_pk': task.pk}),
            {
                'member_report_content': 'تم فحص كافة شواهد المعيار الأول وتبين استيفاؤها.',
                'member_findings': 'نقاط قوة واضحة في التوثيق',
                'from_hub': '1',
            },
        )
        self.assertRedirects(resp, '/accreditation/reviewer-hub/?mode=member&section=3')
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewerTaskAssignment.TaskStatus.SUBMITTED)
        # Exclusive notification to Chairperson ONLY
        self.assertEqual(list(Notification.objects.values_list('recipient_id', flat=True)), [self.chair.pk])

    def test_mandatory_team_members_dg_eval_evidence_access_visit_plan_gate_and_multi_indicator_delegation(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.standards.models import StandardCategory, StandardIndicator, StandardVersion
        from apps.accreditation.models import EvidenceDocument, SelfStudyReport, IndicatorEvaluationScore
        from apps.site_visits.models import SiteVisitSchedule

        dg_eval = User.objects.create_user(
            username='rev_test_dg_eval', password='password123', role=User.Roles.DG_EVALUATION,
            approval_status=User.ApprovalStatus.APPROVED, is_active=True,
        )
        sec = User.objects.create_user(
            username='rev_test_sec', password='password123', role=User.Roles.COUNCIL_SECRETARY,
            approval_status=User.ApprovalStatus.APPROVED, is_active=True,
        )
        ver = StandardVersion.objects.create(
            version_number='2026.9', title='معايير 2026', track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        cat1 = StandardCategory.objects.create(track=AccreditationTrackType.PROGRAMMATIC, code='S1', title='الحوكمة', order=1, version=ver)
        cat2 = StandardCategory.objects.create(track=AccreditationTrackType.PROGRAMMATIC, code='S2', title='المناهج', order=2, version=ver)
        ind1 = StandardIndicator.objects.create(category=cat1, code='S1.1', title='الرسالة والأهداف', order=1)
        ind2 = StandardIndicator.objects.create(category=cat2, code='S2.1', title='توصيف المقررات', order=1)

        app2 = AccreditationApplication.objects.create(
            application_number='CAQA-GATE-2026-01',
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            track=AccreditationTrackType.PROGRAMMATIC,
            standard_version=ver,
            status=ApplicationStatus.REFERRED_TO_EVALUATION,
        )
        SelfStudyReport.objects.create(application=app2, executive_summary='تقييم ذاتي كامل', is_locked=True)
        ev = EvidenceDocument.objects.create(
            application=app2,
            indicator=ind1,
            code='EV-G1',
            title='شاهد الحوكمة المعتمد',
            document_file=SimpleUploadedFile('ev_g1.pdf', b'%PDF-1.4 gate test', content_type='application/pdf'),
        )
        hub2 = SecretariatHubState.for_app(app2)
        hub2.desk_status = SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL
        hub2.save()

        # 1. DG_EVALUATION CANNOT assign team without selecting at least 1 member!
        self.client.force_login(dg_eval)
        resp_fail = self.client.post(
            reverse('accreditation:assign_review_team', kwargs={'pk': app2.pk}),
            {'chairperson': str(self.chair.pk), 'from_hub': '1'},
        )
        self.assertEqual(resp_fail.status_code, 302)
        hub2.refresh_from_db()
        self.assertEqual(hub2.desk_status, SecretariatHubState.DeskReviewFlowStatus.SENT_TO_DG_EVAL)
        self.assertFalse(ReviewTeam.objects.filter(application=app2).exists())

        # 2. DG_EVALUATION assigns BOTH Chairperson + Member -> moves to TEAM_ASSIGNED_AT_SEC
        resp_ok = self.client.post(
            reverse('accreditation:assign_review_team', kwargs={'pk': app2.pk}),
            {'chairperson': str(self.chair.pk), 'members': [str(self.member.pk)], 'from_hub': '1'},
        )
        self.assertEqual(resp_ok.status_code, 302)
        hub2.refresh_from_db()
        self.assertEqual(hub2.desk_status, SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC)

        # 3. DG_EVALUATION CAN open SSR, Evidences list, Download Evidence PDF, AND Visit Minutes (zero 403!)
        self.assertEqual(self.client.get(reverse('accreditation:self_study_report_view', kwargs={'pk': app2.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:evidence_manage', kwargs={'pk': app2.pk})).status_code, 200)
        dl = self.client.get(reverse('accreditation:evidence_download', kwargs={'pk': ev.pk}))
        self.assertEqual(dl.status_code, 200)
        dl.close()
        self.assertEqual(self.client.get(reverse('accreditation:reviewer_visit_minutes_manage', kwargs={'pk': app2.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:reviewer_desk_report_manage', kwargs={'pk': app2.pk})).status_code, 200)

        # 4. Dispatch team & SSR to Chair (WITHOUT Visit Plan yet) -> Chair gets 403 on Rubrics Scoring!
        ConflictOfInterestDeclaration.objects.create(application=app2, reviewer=self.chair, is_conflict_acknowledged=False)
        ConflictOfInterestDeclaration.objects.create(application=app2, reviewer=self.member, is_conflict_acknowledged=False)
        team2 = app2.review_team
        team2.dossier_dispatched_to_team = True
        team2.save(update_fields=['dossier_dispatched_to_team'])
        hub2.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
        hub2.save(update_fields=['desk_status'])

        self.client.force_login(self.chair)
        self.assertEqual(
            self.client.get(reverse('accreditation:external_rubrics_evaluation', kwargs={'pk': app2.pk})).status_code,
            403,
        )
        ssr_before = self.client.get(reverse('accreditation:self_study_report_view', kwargs={'pk': app2.pk}))
        self.assertEqual(ssr_before.status_code, 200)
        self.assertContains(ssr_before, 'الزيارة الأولية ومطابقة التقييم الذاتي والشواهد')

        # 5. DG_EVALUATION creates Preliminary Visit Plan & Secretariat sends it to Chair -> UNLOCKS Rubrics & Actions!
        self.client.force_login(dg_eval)
        self.client.post(
            reverse('accreditation:dg_dispatch_visit_plan', kwargs={'pk': app2.pk}),
            {
                'plan_title': 'الزيارة الأولية ومطابقة التقييم الذاتي والشواهد',
                'start_date': '2026-12-20',
                'end_date': '2026-12-22',
                'visit_location': 'جامعة الإيمان',
                'from_hub': '1',
            },
        )
        visit2 = SiteVisitSchedule.objects.get(application=app2)
        self.assertEqual(visit2.plan_title, 'الزيارة الأولية ومطابقة التقييم الذاتي والشواهد')

        self.client.force_login(sec)
        self.client.post(reverse('accreditation:sec_send_visit_plan_chair', kwargs={'pk': app2.pk}))
        hub2.refresh_from_db()
        self.assertEqual(hub2.desk_status, SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR)

        # Now Chair CAN open Rubrics AND sees action buttons inside BOTH SSR & Evidences views!
        self.client.force_login(self.chair)
        self.assertEqual(
            self.client.get(reverse('accreditation:external_rubrics_evaluation', kwargs={'pk': app2.pk})).status_code,
            200,
        )
        ssr_after = self.client.get(reverse('accreditation:self_study_report_view', kwargs={'pk': app2.pk}))
        self.assertContains(ssr_after, 'تعبئة استمارة التقييم المعياري ومطابقة الشواهد لفريق المحكمين')
        self.assertContains(ssr_after, 'تكليف عضو من الفريق')
        ev_after = self.client.get(reverse('accreditation:evidence_manage', kwargs={'pk': app2.pk}))
        self.assertContains(ev_after, 'تعبئة استمارة التقييم المعياري ومطابقة الشواهد لفريق المحكمين')

        # 6. Chair delegates multi-work, multi-standard, multi-indicator task (with SSR + Evidences + Visit Plan) to Member
        Notification.objects.all().delete()
        resp_del = self.client.post(
            reverse('accreditation:team_tasks_manage', kwargs={'pk': app2.pk}),
            {
                'assigned_to': str(self.member.pk),
                'title': 'تقييم معياري الحوكمة والمناهج ومطابقة الشواهد',
                'standard_categories': [str(cat1.pk), str(cat2.pk)],
                'assigned_indicators': [str(ind1.pk), str(ind2.pk)],
                'assigned_works': 'فحص التقييم الذاتي\nمطابقة شواهد الحوكمة\nتقييم توصيف المقررات',
                'instructions': 'يرجى تعبئة المؤشرات المحددة وإرفاق دليل المطابقة وإرسال التقرير.',
                'include_ssr': '1',
                'include_evidences': '1',
                'include_visit_plan': '1',
            },
        )
        self.assertEqual(resp_del.status_code, 302)
        del_task = ReviewerTaskAssignment.objects.get(application=app2, assigned_to=self.member)
        self.assertEqual(del_task.standard_categories.count(), 2)
        self.assertEqual(del_task.assigned_indicators.count(), 2)
        self.assertEqual(len(del_task.get_works_list()), 3)
        self.assertTrue(del_task.include_ssr and del_task.include_evidences and del_task.include_visit_plan)

        # Member opens tasks, scores both indicators, uploads evidence, submits back to Chair
        self.client.force_login(self.member)
        member_page = self.client.get(reverse('accreditation:team_tasks_manage', kwargs={'pk': app2.pk}))
        self.assertEqual(member_page.status_code, 200)
        self.assertContains(member_page, 'S1.1')
        self.assertContains(member_page, 'S2.1')

        Notification.objects.all().delete()
        member_ev = SimpleUploadedFile('member_proof.pdf', b'%PDF-1.4 member evidence', content_type='application/pdf')
        resp_sub = self.client.post(
            reverse('accreditation:team_task_submit', kwargs={'task_pk': del_task.pk}),
            {
                f'score_ind_{ind1.pk}': 'FULLY_MET',
                f'notes_ind_{ind1.pk}': 'مطابق تماماً للشاهد EV-G1',
                f'score_ind_{ind2.pk}': 'SUBSTANTIALLY_MET',
                f'notes_ind_{ind2.pk}': 'مستوفٍ بدرجة كبيرة',
                'evidence_title': 'محضر مطابقة المعايير الميداني',
                'member_attachment': member_ev,
                'member_report_content': 'تم تقييم المعيارين والمؤشرين ومطابقة الشواهد بنجاح.',
                'member_findings': 'نقاط قوة متميزة في الحوكمة.',
            },
        )
        self.assertEqual(resp_sub.status_code, 302)
        del_task.refresh_from_db()
        self.assertEqual(del_task.status, ReviewerTaskAssignment.TaskStatus.SUBMITTED)
        self.assertEqual(del_task.evidence_title, 'محضر مطابقة المعايير الميداني')
        self.assertTrue(bool(del_task.member_attachment))
        self.assertEqual(
            IndicatorEvaluationScore.objects.filter(application=app2, evaluator=self.member).count(),
            2,
        )
        self.assertEqual(list(Notification.objects.values_list('recipient_id', flat=True)), [self.chair.pk])
