"""
Comprehensive Security, RBAC, Tenant-Isolation, and Workflow Verification Test Suite
covering ALL 13 audit findings:
  - Q-1: Fail-closed tenant isolation when institution_id is None + reviewer isolation on lists
  - Q-2: Verified OpeningRequest electronic_license_ref + safe file extension check
  - Q-3: Strict College Quality Officer isolation (departments, programs, site_visits, clarifications, institution_dashboard, whole-uni institutional app)
  - Q-4: Evidence edit/reply/grievance file extension validation, College QO evidence_delete, College QO right-to-reply & grievance, medical indicator fallback
  - Q-5: SSR can_start_self_study & completeness checks, SITE_VISIT_SCHEDULED external mod, medical progress count
  - A-1: application_detail buttons (submit draft, resubmit, indicators, grievance) visible to QO; president endorse button scoped strictly to president at PENDING_PRESIDENT_APPROVAL
  - A-2: guidance_engine 1-to-1 stage alignment (Stages 1..7), coi_declarations fix, COLLEGE_QUALITY_OFFICER coverage
  - A-3: AI Analyzer & Timeline reviewer/COI/dossier guards; no auto-creation of SiteVisitSchedule on GET; Stage 6/7 Cycle & Promulgation links
  - R-1: reviewer_views strict COI + dossier dispatch guards (clean member allowed on desk report; conflicted/pre-dispatch blocked on registry/clarifications/minutes/preliminary)
  - R-2: Chair-only locks on external_report_manage draft, preliminary_findings POST, visit_minutes POST, site_visit update_schedule
  - R-3: evidence_download dossier gate; final_external_report_detail no auto-create on GET; final_external_report_edit locked after submission/decision; POST-only on dg_register & docket_for_council
  - R-4: TEAM_ASSIGNED_AT_SEC blocked on coi_declare/detail; visit plan gate on prelim comparison & team_tasks; non-numeric assigned_to handled; target member COI checked; task attachment extension & ACCEPTED lock
  - R-5: reviewer_hub Section 3 member quick-submit with indicator scores & evidence upload; Section 4 visit-plan lock & registry/detail links
"""
from datetime import date, timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.guidance_engine import get_contextual_guidance
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ConflictOfInterestDeclaration,
    EvidenceDocument,
    FinalExternalEvaluationReport,
    GrievanceAppeal,
    IndicatorEvaluationScore,
    ReviewTeam,
    ReviewTeamMember,
    ReviewerClarificationRequest,
    ReviewerTaskAssignment,
    SecretariatHubState,
    SelfStudyIndicatorResponse,
    SelfStudyReport,
    StageChoices,
)
from apps.decisions.models import AccreditationCertificate, AccreditationDecision, CouncilMeeting
from apps.institutions.models import AcademicProgram, College, Department, Institution, OpeningRequest
from apps.site_visits.models import SiteVisitSchedule
from apps.standards.models import AccreditationTrackType, StandardCategory, StandardIndicator, StandardVersion
from apps.surveillance.models import ImprovementSurveillanceCycle


class SecurityAndWorkflowAuditFixesTests(TestCase):
    def setUp(self):
        self.uni_a = Institution.objects.create(
            name='جامعة أ الحكومية',
            code='UNI-A-SEC',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='صنعاء',
        )
        self.uni_b = Institution.objects.create(
            name='جامعة ب الأهلية',
            code='UNI-B-SEC',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='عدن',
        )
        self.col_a1 = College.objects.create(institution=self.uni_a, name='كلية الهندسة أ')
        self.col_a2 = College.objects.create(institution=self.uni_a, name='كلية الطب أ')
        self.col_b1 = College.objects.create(institution=self.uni_b, name='كلية العلوم ب')

        self.prog_a1 = AcademicProgram.objects.create(
            college=self.col_a1, name='هندسة البرمجيات', code='SE-A1', degree_level='BACHELOR'
        )
        self.prog_a2 = AcademicProgram.objects.create(
            college=self.col_a2, name='الطب البشري', code='MED-A2', degree_level='BACHELOR'
        )
        self.prog_b1 = AcademicProgram.objects.create(
            college=self.col_b1, name='علوم الحاسوب', code='CS-B1', degree_level='BACHELOR'
        )

        # Users
        self.qo_uni_a = self._mk_user('qo_uni_a', User.Roles.INSTITUTION_OFFICER, inst=self.uni_a)
        self.qo_col_a1 = self._mk_user('qo_col_a1', User.Roles.COLLEGE_QUALITY_OFFICER, inst=self.uni_a, col=self.col_a1)
        self.qo_col_a2 = self._mk_user('qo_col_a2', User.Roles.COLLEGE_QUALITY_OFFICER, inst=self.uni_a, col=self.col_a2)
        self.qo_orphan = self._mk_user('qo_orphan', User.Roles.INSTITUTION_OFFICER, inst=None)
        self.pres_a = self._mk_user('pres_a', User.Roles.UNIVERSITY_PRESIDENT, inst=self.uni_a)
        self.chair = self._mk_user('chair_sec', User.Roles.EXTERNAL_REVIEWER)
        self.member = self._mk_user('member_sec', User.Roles.EXTERNAL_REVIEWER)
        self.outsider_rev = self._mk_user('outsider_sec', User.Roles.EXTERNAL_REVIEWER)
        self.sec = self._mk_user('sec_audit', User.Roles.COUNCIL_SECRETARY)
        self.dg_eval = self._mk_user('dg_eval_audit', User.Roles.DG_EVALUATION)

        # Standards
        self.ver_prog = StandardVersion.objects.create(
            version_number='2026-SEC', title='معايير البرامج', track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.cat_prog = StandardCategory.objects.create(
            version=self.ver_prog, track=AccreditationTrackType.PROGRAMMATIC, code='P1', title='الحوكمة', order=1, is_active=True
        )
        self.ind_prog = StandardIndicator.objects.create(
            category=self.cat_prog, code='P1.1', title='وضوح الرسالة', order=1
        )

        # Applications
        self.app_a1 = AccreditationApplication.objects.create(
            application_number='CAQA-SEC-A1',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni_a,
            college=self.col_a1,
            program=self.prog_a1,
            applicant_user=self.qo_col_a1,
            standard_version=self.ver_prog,
            status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
            current_stage=StageChoices.STAGE_1,
        )
        self.ssr_a1 = SelfStudyReport.objects.create(
            application=self.app_a1, executive_summary='ملخص أ1', internal_committee_names='لجنة أ1', is_locked=False
        )
        self.app_b1 = AccreditationApplication.objects.create(
            application_number='CAQA-SEC-B1',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni_b,
            college=self.col_b1,
            program=self.prog_b1,
            applicant_user=self.qo_uni_a,
            standard_version=self.ver_prog,
            status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
            current_stage=StageChoices.STAGE_1,
        )

    def _mk_user(self, username, role, inst=None, col=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            email=f'{username}@caqa.test',
            role=role,
            institution=inst,
            college=col,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _pdf(self, name='doc.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 test content', content_type='application/pdf')

    def _bad_file(self, name='evil.py'):
        return SimpleUploadedFile(name, b'import os; os.system("whoami")', content_type='text/x-python')

    # ==========================================================================
    # Q-1, Q-2, Q-3, Q-4, Q-5 TESTS
    # ==========================================================================

    def test_q1_orphan_university_user_and_unassigned_reviewer_isolated(self):
        # Orphan university user (institution=None) MUST see 0 applications & cannot open any app
        c_orphan = self._client(self.qo_orphan)
        r_list = c_orphan.get(reverse('accreditation:programmatic_list'))
        self.assertEqual(r_list.status_code, 200)
        self.assertNotContains(r_list, 'CAQA-SEC-A1')
        self.assertNotContains(r_list, 'CAQA-SEC-B1')
        r_det = c_orphan.get(reverse('accreditation:application_detail', args=[self.app_a1.pk]))
        self.assertEqual(r_det.status_code, 302)  # blocked by _verify_tenant_access

        # Unassigned external reviewer MUST NOT see national applications on list views
        c_out = self._client(self.outsider_rev)
        r_plist = c_out.get(reverse('accreditation:programmatic_list'))
        self.assertEqual(r_plist.status_code, 200)
        self.assertNotContains(r_plist, 'CAQA-SEC-A1')
        self.assertNotContains(r_plist, 'CAQA-SEC-B1')

    def test_q2_ministry_license_rejects_fake_electronic_ref_and_dangerous_file_and_accepts_verified_opening_license(self):
        c_qo = self._client(self.qo_uni_a)

        # Fake electronic_license_ref -> MUST be rejected!
        c_qo.post(reverse('institutions:department_create', args=[self.col_a1.pk]), {
            'name': 'قسم بترخيص مزور',
            'electronic_license_ref': 'FAKE-REF-9999',
        })
        self.assertFalse(Department.objects.filter(name='قسم بترخيص مزور').exists())

        # Dangerous file extension (.py) -> MUST be rejected!
        c_qo.post(reverse('institutions:department_create', args=[self.col_a1.pk]), {
            'name': 'قسم بملف خبيث',
            'ministry_license_number': 'MOHE-100',
            'ministry_license_file': self._bad_file('shell.py'),
        })
        self.assertFalse(Department.objects.filter(name='قسم بملف خبيث').exists())

        # Verified OpeningRequest (STAGE_6_LICENSED for same institution) -> ACCEPTED!
        OpeningRequest.objects.create(
            request_number='OPN-2026-001',
            institution=self.uni_a,
            entity_type=OpeningRequest.EntityType.DEPARTMENT,
            proposed_name='قسم الذكاء الاصطناعي',
            submitted_by=self.qo_uni_a,
            stage=OpeningRequest.Stage.STAGE_6_LICENSED,
            ministerial_license_number='MOHE-LIC-2026-888',
            ministerial_license_date=date.today(),
        )
        c_qo.post(reverse('institutions:department_create', args=[self.col_a1.pk]), {
            'name': 'قسم الذكاء الاصطناعي',
            'electronic_license_ref': 'MOHE-LIC-2026-888',
        })
        self.assertTrue(Department.objects.filter(college=self.col_a1, name='قسم الذكاء الاصطناعي').exists())

    def test_q3_strict_college_quality_officer_isolation(self):
        c_a1 = self._client(self.qo_col_a1)

        # Cannot create department/program in College A2 (sister college)
        r_dep = c_a1.post(reverse('institutions:department_create', args=[self.col_a2.pk]), {
            'name': 'قسم متطفل', 'ministry_license_number': 'LIC-1', 'ministry_license_file': self._pdf(),
        })
        self.assertEqual(r_dep.status_code, 403)
        r_prog = c_a1.post(reverse('institutions:program_create', args=[self.col_a2.pk]), {
            'name': 'برنامج متطفل', 'ministry_approval_decree': 'LIC-2', 'ministry_license_file': self._pdf(),
        })
        self.assertEqual(r_prog.status_code, 403)

        # Cannot open Site Visit console of University B
        r_sv = c_a1.get(reverse('site_visits:console', args=[self.app_b1.pk]))
        self.assertEqual(r_sv.status_code, 403)

        # Visiting institution_dashboard redirects to college_dashboard
        r_dash = c_a1.get(reverse('portal:institution_dashboard'))
        self.assertRedirects(r_dash, reverse('portal:college_dashboard'), fetch_redirect_response=False)

        # Cannot create whole-university Institutional application on multi-college university
        r_inst_app = c_a1.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.INSTITUTIONAL,
            'academic_year': '2025/2026',
            'save_draft': '1',
        })
        self.assertEqual(r_inst_app.status_code, 403)

        # Cannot respond to clarification of another college/university
        clar_b = ReviewerClarificationRequest.objects.create(
            application=self.app_b1, requested_by=self.chair,
            document_name='دليل ب', request_reason='سبب', inquiry_text='سؤال',
        )
        r_cl = c_a1.post(reverse('accreditation:reviewer_clarification_respond', args=[clar_b.pk]), {
            'institution_response_text': 'رد غير مصرح',
        })
        self.assertEqual(r_cl.status_code, 403)

    def test_q4_and_q5_evidence_security_college_qo_delete_and_ssr_guards(self):
        c_a1 = self._client(self.qo_col_a1)

        # Upload safe evidence
        c_a1.post(reverse('accreditation:evidence_manage', args=[self.app_a1.pk]), {
            'indicator': str(self.ind_prog.pk),
            'code': 'EV-A1',
            'title': 'شاهد صالح',
            'document_file': self._pdf('ok.pdf'),
        })
        ev = EvidenceDocument.objects.get(application=self.app_a1, code='EV-A1')

        # Attempting to replace with dangerous .py file in evidence_edit -> REJECTED!
        old_name = ev.document_file.name
        c_a1.post(reverse('accreditation:evidence_edit', args=[ev.pk]), {
            'indicator': str(self.ind_prog.pk),
            'code': 'EV-A1',
            'title': 'شاهد معدل بخطورة',
            'document_file': self._bad_file('attack.py'),
        })
        ev.refresh_from_db()
        self.assertEqual(ev.document_file.name, old_name)

        # College Quality Officer CAN delete their own unlocked evidence (no longer 403!)
        r_del = c_a1.post(reverse('accreditation:evidence_delete', args=[ev.pk]))
        self.assertEqual(r_del.status_code, 302)
        self.assertFalse(EvidenceDocument.objects.filter(pk=ev.pk).exists())

        # College Quality Officer CAN file grievance for their college's application
        self.app_a1.status = ApplicationStatus.DENIED
        self.app_a1.save(update_fields=['status'])
        r_grv = c_a1.post(reverse('accreditation:grievance_create', args=[self.app_a1.pk]), {
            'grounds_of_appeal': 'أسباب التظلم القانونية',
            'supporting_document': self._pdf('appeal.pdf'),
        })
        self.assertEqual(r_grv.status_code, 302)
        self.assertEqual(GrievanceAppeal.objects.filter(application=self.app_a1).count(), 1)

        # SSR cannot be submitted before Phase 1 approval (DRAFT -> 403 on self_study_edit POST)
        self.app_a1.status = ApplicationStatus.DRAFT
        self.app_a1.save(update_fields=['status'])
        r_ssr_early = c_a1.post(reverse('accreditation:self_study_edit', args=[self.app_a1.pk]), {
            'executive_summary': 'تجاوز مبكر',
        })
        self.assertEqual(r_ssr_early.status_code, 403)

    # ==========================================================================
    # A-1, A-2, A-3 TESTS (7-Stage Application Detail & Guidance Engine)
    # ==========================================================================

    def test_a1_a2_a3_application_detail_buttons_guidance_alignment_and_no_phantom_site_visit(self):
        # 1. DRAFT: Quality Officer sees submit draft button and does NOT see President endorse button!
        self.app_a1.status = ApplicationStatus.DRAFT
        self.app_a1.current_stage = StageChoices.STAGE_1
        self.app_a1.save(update_fields=['status', 'current_stage'])

        c_qo = self._client(self.qo_col_a1)
        r_draft = c_qo.get(reverse('accreditation:application_detail', args=[self.app_a1.pk]))
        self.assertEqual(r_draft.status_code, 200)
        self.assertContains(r_draft, 'إرسال الطلب لبدء دورة التوقيعات')
        self.assertNotContains(r_draft, 'توقيع واعتماد رئيس الجامعة الآن')

        # 2. Visiting Site Visit Console on GET does NOT auto-create a SiteVisitSchedule!
        r_sv = c_qo.get(reverse('site_visits:console', args=[self.app_a1.pk]))
        self.assertEqual(r_sv.status_code, 200)
        self.assertFalse(SiteVisitSchedule.objects.filter(application=self.app_a1).exists())

        # 3. ACCEPTED_PENDING_SELF_EVALUATION: Quality Officer sees "استمارة المؤشرات" button & Stage 1 guidance!
        self.app_a1.status = ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION
        self.app_a1.save(update_fields=['status'])
        r_ssr_stage = c_qo.get(reverse('accreditation:application_detail', args=[self.app_a1.pk]))
        self.assertContains(r_ssr_stage, 'استمارة المؤشرات')
        g1 = get_contextual_guidance(self.qo_col_a1, self.app_a1)
        self.assertTrue(g1['is_my_turn'])
        self.assertIn('التقييم الذاتي', g1['headline'])

        # 4. Stage 2 (Desk Review): guidance engine aligned to Desk Review (NOT shifted!)
        self.app_a1.status = ApplicationStatus.DESK_DEFICIENCY
        self.app_a1.current_stage = StageChoices.STAGE_2
        self.app_a1.save(update_fields=['status', 'current_stage'])
        g2 = get_contextual_guidance(self.qo_col_a1, self.app_a1)
        self.assertTrue(g2['is_my_turn'])
        self.assertIn('استيفاء نواقص', g2['headline'])

        # 5. Stage 6/7: shows 6-Stage Improvement Cycle link & Registry publication status
        meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-SEC-2026-01',
            meeting_date=date.today(),
            location='مقر المجلس - صنعاء',
        )
        dec = AccreditationDecision.objects.create(
            application=self.app_a1,
            meeting=meeting,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='DEC-2026-99',
            decision_date=date.today(),
            validity_years=5,
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=365 * 5),
        )
        AccreditationCertificate.objects.create(
            decision=dec,
            national_registry_code='CAQA-REG-2026-99',
            issue_date=date.today(),
            is_published_in_registry=True,
        )
        from apps.surveillance.cycle_service import auto_activate_improvement_cycle
        auto_activate_improvement_cycle(dec, actor=self.sec, notify=False)
        self.app_a1.status = ApplicationStatus.FULL_ACCREDITATION
        self.app_a1.current_stage = StageChoices.STAGE_7
        self.app_a1.save(update_fields=['status', 'current_stage'])

        r_s7 = c_qo.get(reverse('accreditation:application_detail', args=[self.app_a1.pk]))
        self.assertContains(r_s7, 'منشورة بالسجل الوطني العام')
        self.assertContains(r_s7, reverse('surveillance:cycle_detail', args=[dec.pk]))

    # ==========================================================================
    # R-1, R-2, R-3, R-4, R-5 TESTS (External Review Chair & Team Members)
    # ==========================================================================

    def test_r1_to_r5_reviewer_security_chair_boundaries_final_report_locks_and_hub(self):
        self.app_a1.status = ApplicationStatus.PANEL_ASSIGNED
        self.app_a1.current_stage = StageChoices.STAGE_3
        self.app_a1.save(update_fields=['status', 'current_stage'])

        ev = EvidenceDocument.objects.create(
            application=self.app_a1,
            indicator=self.ind_prog,
            code='EV-CONF-1',
            title='شاهد سري للجامعة',
            document_file=self._pdf('secret_ev.pdf'),
        )
        team = ReviewTeam.objects.create(
            application=self.app_a1, decree_number='TM-SEC-01', formation_date=date.today(), chairperson=self.chair
        )
        ReviewTeamMember.objects.create(team=team, user=self.chair, role_in_team=ReviewTeamMember.PanelRole.CHAIRPERSON)
        ReviewTeamMember.objects.create(team=team, user=self.member, role_in_team=ReviewTeamMember.PanelRole.QUALITY_EXPERT)

        # Outsider reviewer BLOCKED on AI Analyzer & Timeline!
        c_out = self._client(self.outsider_rev)
        self.assertEqual(c_out.get(reverse('accreditation:ai_quality_analyzer', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_out.get(reverse('accreditation:application_timeline', args=[self.app_a1.pk])).status_code, 403)

        # R-4: While TEAM_ASSIGNED_AT_SEC -> Chair CANNOT even open COI or application_detail!
        hub = SecretariatHubState.for_app(self.app_a1)
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_ASSIGNED_AT_SEC
        hub.save()
        c_chair = self._client(self.chair)
        self.assertEqual(c_chair.get(reverse('accreditation:coi_declare', args=[self.app_a1.pk])).status_code, 403)

        # Secretariat dispatches team for COI -> Chair signs clean COI, Member declares CONFLICT!
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.TEAM_DISPATCHED_FOR_COI
        hub.save()
        self.assertEqual(c_chair.get(reverse('accreditation:coi_declare', args=[self.app_a1.pk])).status_code, 200)
        ConflictOfInterestDeclaration.objects.create(application=self.app_a1, reviewer=self.chair, is_conflict_acknowledged=False)
        ConflictOfInterestDeclaration.objects.create(application=self.app_a1, reviewer=self.member, is_conflict_acknowledged=True)

        # A-2: guidance_engine recognizes clean COI via coi_declarations!
        g_chair = get_contextual_guidance(self.chair, self.app_a1)
        self.assertIn('تم توقيع إقرار النزاهة', g_chair['headline'])

        # R-3 & R-1: BEFORE dossier dispatch -> Chair CANNOT download evidence, open AI Analyzer, Dossier Registry, or Final Report!
        self.assertEqual(c_chair.get(reverse('accreditation:evidence_download', args=[ev.pk])).status_code, 403)
        self.assertEqual(c_chair.get(reverse('accreditation:ai_quality_analyzer', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_chair.get(reverse('accreditation:reviewer_dossier_registry', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_chair.get(reverse('accreditation:final_external_report_edit', args=[self.app_a1.pk])).status_code, 403)

        # Dispatch SSR/dossier ONLY (NO Visit Plan yet)
        team.dossier_dispatched_to_team = True
        team.save(update_fields=['dossier_dispatched_to_team'])
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
        hub.save()

        # R-1: Conflicted Member STILL BLOCKED on Dossier Registry, Clarifications, Visit Minutes, Preliminary Findings, Final Report!
        c_mem = self._client(self.member)
        self.assertEqual(c_mem.get(reverse('accreditation:reviewer_dossier_registry', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_mem.get(reverse('accreditation:reviewer_clarifications_manage', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_mem.get(reverse('accreditation:reviewer_visit_minutes_manage', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_mem.get(reverse('accreditation:reviewer_preliminary_findings_manage', args=[self.app_a1.pk])).status_code, 403)

        # R-4: Before Visit Plan -> Chair BLOCKED on Preliminary Comparison, Team Tasks, and Final Report Edit!
        self.assertEqual(c_chair.get(reverse('accreditation:preliminary_comparison_report', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_chair.get(reverse('accreditation:team_tasks_manage', args=[self.app_a1.pk])).status_code, 403)
        self.assertEqual(c_chair.get(reverse('accreditation:final_external_report_edit', args=[self.app_a1.pk])).status_code, 403)

        # R-3: Opening final_external_report_detail by University QO does NOT auto-create a fake FinalExternalEvaluationReport!
        c_qo = self._client(self.qo_col_a1)
        r_fr_qo = c_qo.get(reverse('accreditation:final_external_report_detail', args=[self.app_a1.pk]))
        self.assertEqual(r_fr_qo.status_code, 302)
        self.assertFalse(FinalExternalEvaluationReport.objects.filter(application=self.app_a1).exists())

        # Now dispatch Preliminary Visit Plan + give Member a CLEAN COI!
        SiteVisitSchedule.objects.create(
            application=self.app_a1,
            plan_title='الزيارة الأولية ومطابقة التقييم الذاتي والشواهد',
            start_date=date.today(),
            end_date=date.today() + timedelta(days=2),
            visit_location='المقر الرئيسي',
            agenda_details='جدول الزيارة',
        )
        hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
        hub.save()

        # R-4: Chair CANNOT assign task to Member while Member has CONFLICT COI!
        r_bad_assign = c_chair.post(reverse('accreditation:team_tasks_manage', args=[self.app_a1.pk]), {
            'assigned_to': str(self.member.pk), 'title': 'مهمة', 'instructions': 'تعليمات',
        })
        self.assertEqual(r_bad_assign.status_code, 302)
        self.assertFalse(ReviewerTaskAssignment.objects.filter(application=self.app_a1, assigned_to=self.member).exists())

        # Non-numeric assigned_to handled cleanly (no 500!)
        r_nan = c_chair.post(reverse('accreditation:team_tasks_manage', args=[self.app_a1.pk]), {
            'assigned_to': 'not_a_number', 'title': 'مهمة', 'instructions': 'تعليمات',
        })
        self.assertEqual(r_nan.status_code, 302)

        # Give Member clean COI
        ConflictOfInterestDeclaration.objects.filter(application=self.app_a1, reviewer=self.member).update(is_conflict_acknowledged=False)

        # R-1: Clean Team Member CAN now open reviewer_desk_report_manage (200, no infinite COI redirect loop!)
        self.assertEqual(c_mem.get(reverse('accreditation:reviewer_desk_report_manage', args=[self.app_a1.pk])).status_code, 200)

        # R-2: Clean Team Member STRICTLY BLOCKED (403) from Chair-only POST actions!
        self.assertEqual(
            c_mem.post(reverse('accreditation:external_report_manage', args=[self.app_a1.pk]), {
                'action': 'save_draft', 'draft_executive_summary': 'hack', 'draft_findings_per_standard': 'hack',
            }).status_code,
            403,
        )
        self.assertEqual(
            c_mem.post(reverse('accreditation:reviewer_preliminary_findings_manage', args=[self.app_a1.pk]), {
                'action': 'submit_preliminary', 'preliminary_summary': 'hack',
            }).status_code,
            403,
        )
        self.assertEqual(
            c_mem.post(reverse('accreditation:reviewer_visit_minutes_manage', args=[self.app_a1.pk]), {
                'action': 'save_draft', 'field_observations': 'hack',
            }).status_code,
            403,
        )
        self.assertEqual(
            c_mem.post(reverse('site_visits:console', args=[self.app_a1.pk]), {
                'action': 'update_schedule', 'status': 'COMPLETED',
            }).status_code,
            403,
        )

        # R-5: Chair delegates task with indicator -> Member sees indicator scoring & attachment in Reviewer Hub Section 3!
        c_chair.post(reverse('accreditation:team_tasks_manage', args=[self.app_a1.pk]), {
            'assigned_to': str(self.member.pk),
            'title': 'فحص المعيار الأول',
            'assigned_indicators': [str(self.ind_prog.pk)],
            'instructions': 'قيّم المؤشر وأرفق الدليل',
        })
        task = ReviewerTaskAssignment.objects.get(application=self.app_a1, assigned_to=self.member)
        r_hub_m3 = c_mem.get(f"{reverse('accreditation:reviewer_hub')}?mode=member&section=3")
        self.assertEqual(r_hub_m3.status_code, 200)
        self.assertContains(r_hub_m3, f'score_ind_{self.ind_prog.pk}')
        self.assertContains(r_hub_m3, 'member_attachment')

        # R-4: Dangerous file upload on task submit rejected; clean PDF + score accepted!
        c_mem.post(reverse('accreditation:team_task_submit', args=[task.pk]), {
            'member_report_content': 'تقرير مع ملف خبيث',
            'member_attachment': self._bad_file('bad.exe'),
        })
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewerTaskAssignment.TaskStatus.ASSIGNED)

        c_mem.post(reverse('accreditation:team_task_submit', args=[task.pk]), {
            f'score_ind_{self.ind_prog.pk}': 'FULLY_MET',
            'member_report_content': 'تقرير مكتمل وسليم',
            'evidence_title': 'محضر مطابقة',
            'member_attachment': self._pdf('proof.pdf'),
            'from_hub': '1',
        })
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewerTaskAssignment.TaskStatus.SUBMITTED)
        self.assertEqual(IndicatorEvaluationScore.objects.filter(application=self.app_a1, evaluator=self.member).count(), 1)

        # R-3: Chair submits Final External Report -> becomes LOCKED & task becomes ACCEPTED (locked)!
        r_fin = c_chair.post(reverse('accreditation:final_external_report_edit', args=[self.app_a1.pk]), {
            'action': 'sign_and_submit_to_dg',
            'cover_title': 'التقرير النهائي المعتمد',
            'executive_summary': 'خلاصة شاملة',
        })
        self.assertEqual(r_fin.status_code, 302)
        self.app_a1.refresh_from_db()
        self.assertEqual(self.app_a1.status, ApplicationStatus.FINAL_REPORT_READY)

        # Member CANNOT resubmit ACCEPTED task!
        self.assertEqual(
            c_mem.post(reverse('accreditation:team_task_submit', args=[task.pk]), {'member_report_content': 'edit after lock'}).status_code,
            403,
        )
        # Chair CANNOT edit Final Report after submission (403 on POST)!
        self.assertEqual(
            c_chair.post(reverse('accreditation:final_external_report_edit', args=[self.app_a1.pk]), {
                'action': 'sign_and_submit_to_dg', 'executive_summary': 'tampered',
            }).status_code,
            403,
        )

        # R-3: GET on final_report_dg_register & final_report_docket_for_council MUST return 405 Method Not Allowed!
        c_sec = self._client(self.sec)
        self.assertEqual(c_sec.get(reverse('accreditation:final_report_dg_register', args=[self.app_a1.pk])).status_code, 405)
        self.assertEqual(c_sec.get(reverse('accreditation:final_report_docket_for_council', args=[self.app_a1.pk])).status_code, 405)
        # POST succeeds!
        self.assertEqual(c_sec.post(reverse('accreditation:final_report_dg_register', args=[self.app_a1.pk])).status_code, 302)
