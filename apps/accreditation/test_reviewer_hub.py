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

        r_m2 = self.client.get(f"{reverse('accreditation:reviewer_hub')}?mode=member&section=2")
        self.assertContains(r_m2, 'تعبئة استمارة التقييم الخارجي')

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
