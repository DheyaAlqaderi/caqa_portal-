"""
Comprehensive Cross-Stakeholder Verification Test Suite for External Evaluation
Dossier Registry & 7 Deliverables Audit Fixes (DR-1 through DR-5):

  - DR-1: Comprehensive Dossier Registry & 7-Deliverable Roadmap Alignment
      * Role-safe back navigation & role badges (Chair, Member, Secretariat, DG Evaluation, Board Member) — clicking back_url returns 200 (never 403).
      * Council/DG/Secretariat sees panel COI completion counter (`coi_clean_count / team_total_members`) rather than personal "لم يوقع بعد".
      * Step 7 recognizes 12-section `FinalExternalEvaluationReport` submission.
      * Inbound Vault displays Visit Plan; Internal Working Papers display Team Tasks, Preliminary Comparison Report, and live counts for Interviews/Facilities/Audits linked to `site_visits:console`.
      * Rubrics button locked before Visit Plan dispatch and unlocked after Visit Plan dispatch.
      * Outbound Vault differentiates Chairperson edit controls vs Member/Council read-only labels.

  - DR-2 / DR-3: Full Cross-Stakeholder Lifecycle & Unified Secretariat Hub (Sections 2 & 3) Sync
      * Deliverable 2 (Desk Review Report): Member drafts, Chair submits -> updates `hub.prelim_report_status = RECEIVED_FROM_CHAIR`, notifies `COUNCIL_SECRETARY` exclusively, and locks POST (`403`) afterwards.
      * Deliverable 3 (Clarification Requests):
          - Member/Chair creates -> notifies `COUNCIL_SECRETARY`.
          - Non-Secretariat blocked (`403`) on `forward`; `GET` returns `405`.
          - Secretariat forwards (`POST`) -> `FORWARDED_TO_INSTITUTION` + notifies University.
          - University QO sees clarifications link on `application_detail` and submits reply -> syncs Secretariat Section 2 (`hub.uni_reply_received_at`) + notifies Secretariat & Chairperson.
          - Non-Chair blocked (`403`) on `close`; `GET` returns `405`.
          - Chair closes (`POST`) -> `SATISFIED` + AuditLog; University blocked (`403`) from editing after `SATISFIED`.
      * Deliverable 4 (Site Visit Minutes): Chair signs -> updates `hub.site_visit_evidence_status = RECEIVED_FROM_CHAIR`, notifies `COUNCIL_SECRETARY`, and locks POST (`403`) afterwards.
      * Deliverable 5 (Preliminary Findings): Chair submits -> creates `PRELIMINARY_FINDINGS_SUBMITTED` AuditLog, syncs `hub.prelim_report_status`, notifies `COUNCIL_SECRETARY`, and locks POST (`403`) afterwards.
      * Deliverables 6 & 7 (`external_report_manage`):
          - `save_draft`: notifies `COUNCIL_SECRETARY` (Section 3) instead of bypassing directly to DGs.
          - `submit_institution_reply`: syncs `hub.uni_reply_received_at` & notifies `COUNCIL_SECRETARY` (Section 2) + panel.
          - `finalize_report`: auto-syncs 12-section `FinalExternalEvaluationReport` AND sets `hub.final_report_status = RECEIVED_FROM_CHAIR` + notifies `COUNCIL_SECRETARY` (Section 3).

  - DR-4: Strict UI vs Backend Separation
      * `reviewer_clarifications.html` hides creation form from Secretariat, DG Evaluation, and Board Member.
      * `reviewer_desk_report.html`, `reviewer_visit_minutes.html`, and `reviewer_preliminary_findings.html` render read-only views (no edit `<form>`) for non-editors and when locked; `reviewer_visit_minutes.html` displays `schedule.agenda_details`.
      * `final_external_report.html` renders role-safe `back_url` for DG Evaluation / Board / Secretariat.

  - DR-5: Secure RBAC / COI / Audit-Logged Deliverable Attachment Downloads (`reviewer_deliverable_download`)
      * Authorized Chair, Secretariat, DG Evaluation get `200` + `DELIVERABLE_FILE_DOWNLOADED` AuditLog.
      * University QO allowed on `clarification`, `institution_reply`, `final_report`, but blocked (`403`) on internal `desk_report`, `visit_minutes`, `preliminary_findings`, `task_attachment`.
      * Cross-tenant University B QO blocked (`403`) on all downloads.
      * Unassigned outsider reviewer & conflicted reviewer blocked (`403`).
      * Member 2 blocked (`403`) from downloading Member 1's `task_attachment`, while Chair and Member 1 get `200`.
"""
from datetime import date, timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AuditLog, Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ConflictOfInterestDeclaration,
    ExternalReviewReport,
    FinalExternalEvaluationReport,
    ReviewTeam,
    ReviewTeamMember,
    ReviewerClarificationRequest,
    ReviewerDeskReport,
    ReviewerTaskAssignment,
    ReviewerVisitMinutes,
    SecretariatHubState,
    SelfStudyReport,
    StageChoices,
)
from apps.institutions.models import AcademicProgram, College, Institution
from apps.site_visits.models import (
    AcademicAuditRecord,
    FacilityInspection,
    SiteVisitSchedule,
    StakeholderInterview,
)
from apps.standards.models import AccreditationTrackType, StandardCategory, StandardIndicator, StandardVersion


class DossierRegistryAndDeliverablesTests(TestCase):
    def setUp(self):
        # Institutions & Programs
        self.uni_a = Institution.objects.create(
            name='جامعة سبأ الوطنية',
            code='UNI-DR-A',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='صنعاء',
        )
        self.uni_b = Institution.objects.create(
            name='جامعة عدن الأهلية',
            code='UNI-DR-B',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='عدن',
        )
        self.col_a = College.objects.create(institution=self.uni_a, name='كلية الهندسة وتقنية المعلومات')
        self.prog_a = AcademicProgram.objects.create(
            college=self.col_a, name='هندسة البرمجيات', code='SE-DR-1', degree_level='BACHELOR'
        )

        # Users across ALL stakeholders
        self.chair = self._mk_user('dr_chair', User.Roles.EXTERNAL_REVIEWER)
        self.member1 = self._mk_user('dr_member1', User.Roles.EXTERNAL_REVIEWER)
        self.member2 = self._mk_user('dr_member2', User.Roles.EXTERNAL_REVIEWER)
        self.outsider = self._mk_user('dr_outsider', User.Roles.EXTERNAL_REVIEWER)
        self.sec = self._mk_user('dr_sec', User.Roles.COUNCIL_SECRETARY)
        self.dg_eval = self._mk_user('dr_dg_eval', User.Roles.DG_EVALUATION)
        self.board = self._mk_user('dr_board', User.Roles.BOARD_MEMBER)
        self.qo_a = self._mk_user('dr_qo_a', User.Roles.INSTITUTION_OFFICER, inst=self.uni_a)
        self.pres_a = self._mk_user('dr_pres_a', User.Roles.UNIVERSITY_PRESIDENT, inst=self.uni_a)
        self.qo_b = self._mk_user('dr_qo_b', User.Roles.INSTITUTION_OFFICER, inst=self.uni_b)

        # Standards
        self.ver = StandardVersion.objects.create(
            version_number='2026-DR',
            title='معايير البرامج الأكاديمية',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.cat = StandardCategory.objects.create(
            version=self.ver,
            track=AccreditationTrackType.PROGRAMMATIC,
            code='S1',
            title='الرسالة والأهداف',
            order=1,
            is_active=True,
        )
        self.ind = StandardIndicator.objects.create(
            category=self.cat,
            code='S1.1',
            title='وضوح رسالة البرنامج',
            order=1,
        )

        # Application
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-DR-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni_a,
            college=self.col_a,
            program=self.prog_a,
            applicant_user=self.qo_a,
            standard_version=self.ver,
            status=ApplicationStatus.SITE_VISIT_SCHEDULED,
            current_stage=StageChoices.STAGE_5,
        )
        self.ssr = SelfStudyReport.objects.create(
            application=self.app,
            executive_summary='ملخص تنفيذي لدراسة التقييم الذاتي',
            internal_committee_names='لجنة الجودة الداخلية',
            is_locked=True,
        )
        self.hub = SecretariatHubState.for_app(self.app)
        self.hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.SSR_SENT_TO_TEAM
        self.hub.save()

        # Review Team (Chair + 2 Members, dossier dispatched)
        self.team = ReviewTeam.objects.create(
            application=self.app,
            decree_number='DEC-DR-2026-01',
            formation_date=date.today(),
            chairperson=self.chair,
            dossier_dispatched_to_team=True,
        )
        ReviewTeamMember.objects.create(team=self.team, user=self.member1)
        ReviewTeamMember.objects.create(team=self.team, user=self.member2)

        # Clean COI signed for Chair, Member 1, Member 2
        for u in (self.chair, self.member1, self.member2):
            ConflictOfInterestDeclaration.objects.create(
                application=self.app,
                reviewer=u,
                is_conflict_acknowledged=False,
                signed_at=timezone.now(),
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

    def _pdf(self, name='file.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 dr-test-content', content_type='application/pdf')

    def _dispatch_visit_plan(self):
        self.hub.desk_status = SecretariatHubState.DeskReviewFlowStatus.VISIT_PLAN_SENT_TO_CHAIR
        self.hub.visit_plan_sent_to_chair_at = timezone.now()
        self.hub.save(update_fields=['desk_status', 'visit_plan_sent_to_chair_at', 'updated_at'])
        return SiteVisitSchedule.objects.create(
            application=self.app,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            visit_location='الحرم الجامعي الرئيسي - كلية الهندسة',
            agenda_details='جدول زيارة ميدانية تفصيلي للمختبرات والقاعات والمقابلات',
        )

    # ==========================================================================
    # DR-1 & DR-2: Dossier Registry, Role-Safe Navigation, Live Counts & Gates
    # ==========================================================================

    def test_dr1_registry_role_safe_nav_coi_summary_and_vaults(self):
        registry_url = reverse('accreditation:reviewer_dossier_registry', args=[self.app.pk])

        # Before Visit Plan dispatch: Rubrics should be locked in registry for Chair
        c_chair = self._client(self.chair)
        r_before = c_chair.get(registry_url)
        self.assertEqual(r_before.status_code, 200)
        self.assertFalse(r_before.context['visit_plan_ready'])
        self.assertContains(r_before, 'بانتظار خطة الزيارة الأولية')

        # Dispatch Visit Plan + add live site visit records + team task
        schedule = self._dispatch_visit_plan()
        FacilityInspection.objects.create(
            visit=schedule,
            category=FacilityInspection.FacilityCategory.LABS,
            facility_name='مختبر الشبكات',
            inspector=self.chair,
            adequacy_rating=FacilityInspection.AdequacyLevel.EXCELLENT,
            detailed_observations='مجهز بالكامل',
        )
        StakeholderInterview.objects.create(
            visit=schedule,
            target_group=StakeholderInterview.StakeholderGroup.CURRENT_STUDENTS,
            conducted_by=self.chair,
            attendees_count=15,
            interview_date=timezone.now(),
            key_themes_discussed='جودة المختبرات والتدريس',
            feedback_summary='رضا طلابي مرتفع',
        )
        AcademicAuditRecord.objects.create(
            visit=schedule,
            audit_type=AcademicAuditRecord.AuditType.EXAM_PAPERS,
            course_or_subject='هندسة البرمجيات 1',
            sampling_details='20 ورقة اختبار',
            auditor=self.chair,
            compliance_rating=AcademicAuditRecord.ComplianceLevel.FULLY_COMPLIANT,
            findings_and_evidence='مطابق لنواتج التعلم',
        )
        ReviewerTaskAssignment.objects.create(
            application=self.app,
            review_team=self.team,
            assigned_by=self.chair,
            assigned_to=self.member1,
            title='تدقيق معيار المناهج',
            instructions='مراجعة توصيف المقررات',
            status=ReviewerTaskAssignment.TaskStatus.SUBMITTED,
        )

        # Verify role-safe back_url (each stakeholder gets 200 on registry AND 200 on back_url!)
        stakeholder_expectations = [
            (self.chair, 'رئيس فريق التقييم الخارجي', reverse('accreditation:reviewer_hub')),
            (self.member1, 'عضو فريق التقييم الخارجي', reverse('accreditation:reviewer_hub')),
            (self.sec, 'سكرتارية الأمانة العامة', '/accreditation/secretariat-hub/?section=3'),
            (self.dg_eval, 'مدير عام التقييم والمراجعة الخارجية', '/accreditation/dg-evaluation-hub/?section=3'),
            (self.board, self.board.get_role_display(), reverse('portal:council_dashboard')),
        ]
        for user, expected_badge, expected_back in stakeholder_expectations:
            c = self._client(user)
            resp = c.get(registry_url)
            self.assertEqual(resp.status_code, 200, f'Registry failed for {user.username}')
            self.assertEqual(resp.context['back_url'], expected_back)
            self.assertEqual(resp.context['viewer_role_badge'], expected_badge)
            self.assertContains(resp, expected_badge)
            # Clicking back_url must NEVER return 403!
            back_resp = c.get(expected_back)
            self.assertIn(back_resp.status_code, (200, 302), f'Back URL 403 for {user.username}')
            self.assertNotEqual(back_resp.status_code, 403)

        # Chair sees unlocked Rubrics, Visit Plan in Inbound, live counts, and Chair edit button
        r_chair = c_chair.get(registry_url)
        self.assertTrue(r_chair.context['visit_plan_ready'])
        self.assertEqual(r_chair.context['facilities_count'], 1)
        self.assertEqual(r_chair.context['interviews_count'], 1)
        self.assertEqual(r_chair.context['audits_count'], 1)
        self.assertEqual(r_chair.context['team_tasks_count'], 1)
        self.assertEqual(r_chair.context['submitted_tasks_count'], 1)
        self.assertContains(r_chair, reverse('site_visits:console', args=[self.app.pk]))
        self.assertContains(r_chair, reverse('accreditation:team_tasks_manage', args=[self.app.pk]))
        self.assertContains(r_chair, reverse('accreditation:preliminary_comparison_report', args=[self.app.pk]))
        self.assertContains(r_chair, 'إدارة وتوقيع محضر الزيارة')

        # Member sees read-only labels for Chair-only deliverables in Outbound Vault
        r_member = self._client(self.member1).get(registry_url)
        self.assertContains(r_member, 'استعراض محضر الزيارة (للقراءة)')
        self.assertNotContains(r_member, 'إدارة وتوقيع محضر الزيارة')

        # Council/DG/Secretariat sees panel COI summary (3/3) instead of personal "لم يوقع بعد"
        r_dg = self._client(self.dg_eval).get(registry_url)
        self.assertTrue(r_dg.context['is_council_viewer'])
        self.assertEqual(r_dg.context['coi_clean_count'], 3)
        self.assertEqual(r_dg.context['team_total_members'], 3)
        self.assertContains(r_dg, '3 / 3')

        # Step 7 completion detection when 12-section FinalExternalEvaluationReport is submitted
        self.assertFalse(r_chair.context['is_final_report_submitted'])
        FinalExternalEvaluationReport.objects.create(
            application=self.app,
            cover_title='التقرير النهائي المعتمد',
            academic_year='2025/2026',
            executive_summary='ملخص تنفيذي نهائي',
            team_composition_and_expertise='فريق التقييم',
            evaluation_methodology='منهجية',
            standards_evaluation_results='نتائج',
            evidence_analysis='شواهد',
            key_strengths='قوة',
            deficiencies_and_gaps='فجوات',
            actionable_recommendations='توصيات',
            technical_opinion='رأي فني',
            workflow_stage=FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG,
        )
        r_chair_after = c_chair.get(registry_url)
        self.assertTrue(r_chair_after.context['is_final_report_submitted'])

        # Final external report detail renders role-safe back_url for DG Evaluation
        r_final_dg = self._client(self.dg_eval).get(
            reverse('accreditation:final_external_report_detail', args=[self.app.pk])
        )
        self.assertEqual(r_final_dg.status_code, 200)
        self.assertEqual(r_final_dg.context['back_url'], '/accreditation/dg-evaluation-hub/?section=3')
        self.assertContains(r_final_dg, '/accreditation/dg-evaluation-hub/?section=3')

    # ==========================================================================
    # DR-3 & DR-4: Deliverable 2 (Desk Report) Sync + Post-Submit Lock + UI
    # ==========================================================================

    def test_dr3_dr4_desk_report_sync_lock_and_readonly_ui(self):
        url = reverse('accreditation:reviewer_desk_report_manage', args=[self.app.pk])

        # Secretariat / DG can view (200) but see NO edit form and cannot POST (403)
        r_sec_get = self._client(self.sec).get(url)
        self.assertEqual(r_sec_get.status_code, 200)
        self.assertFalse(r_sec_get.context['can_edit_desk_report'])
        self.assertNotContains(r_sec_get, 'action="submit_to_secretariat"')
        self.assertEqual(self._client(self.sec).post(url, {'action': 'save_draft'}).status_code, 403)

        # Member can save draft, CANNOT submit_to_secretariat (403)
        c_mem = self._client(self.member1)
        r_mem_draft = c_mem.post(url, {
            'action': 'save_draft',
            'scope_and_basic_data': 'نطاق محدث من العضو',
            'received_documents_analysis': 'تحليل محدث',
            'desk_findings': 'نتائج مكتبية أولية',
        })
        self.assertEqual(r_mem_draft.status_code, 302)
        self.assertEqual(c_mem.post(url, {'action': 'submit_to_secretariat'}).status_code, 403)

        # Chair submits officially -> updates Secretariat Hub Section 3 + notifies Secretariat + locks!
        Notification.objects.all().delete()
        c_chair = self._client(self.chair)
        r_sub = c_chair.post(url, {
            'action': 'submit_to_secretariat',
            'scope_and_basic_data': 'نطاق معتمد من رئيس الفريق',
            'received_documents_analysis': 'تحليل معتمد',
            'desk_findings': 'نتائج مكتبية معتمدة',
            'report_file': self._pdf('desk_report_signed.pdf'),
        })
        self.assertEqual(r_sub.status_code, 302)

        desk = ReviewerDeskReport.objects.get(application=self.app)
        self.assertEqual(desk.status, ReviewerDeskReport.ReportStatus.SUBMITTED)
        self.hub.refresh_from_db()
        self.assertEqual(
            self.hub.prelim_report_status,
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
        )
        # Exclusive notification to Secretariat (not directly bypassing to DG Evaluation)
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=3').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.dg_eval).exists())

        # Post-submit lock: Chair & Member BOTH get 403 on subsequent POST, and UI shows read-only
        self.assertEqual(c_chair.post(url, {'action': 'save_draft', 'desk_findings': 'تعديل غير مصرح'}).status_code, 403)
        self.assertEqual(c_mem.post(url, {'action': 'save_draft'}).status_code, 403)
        r_locked_get = c_chair.get(url)
        self.assertTrue(r_locked_get.context['is_locked'])
        self.assertFalse(r_locked_get.context['can_edit_desk_report'])
        self.assertNotContains(r_locked_get, 'name="scope_and_basic_data"')

    # ==========================================================================
    # DR-3 & DR-4: Deliverable 3 (Clarifications) Full 4-Actor Lifecycle
    # ==========================================================================

    def test_dr3_dr4_clarifications_full_lifecycle_and_ui_isolation(self):
        manage_url = reverse('accreditation:reviewer_clarifications_manage', args=[self.app.pk])
        create_url = reverse('accreditation:reviewer_clarification_create', args=[self.app.pk])

        # Secretariat / DG / Board can view, MUST NOT see creation form, and get 403 on create
        for non_rev in (self.sec, self.dg_eval, self.board):
            c = self._client(non_rev)
            r = c.get(manage_url)
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.context['can_create_clarification'])
            self.assertNotContains(r, create_url)
            self.assertEqual(c.post(create_url, {
                'document_name': 'محضر غير مصرح',
                'request_reason': 'سبب',
                'inquiry_text': 'نص',
            }).status_code, 403)

        # 1) Member creates clarification -> notifies Secretariat
        Notification.objects.all().delete()
        c_mem = self._client(self.member1)
        r_create = c_mem.post(create_url, {
            'document_name': 'محضر مجلس الكلية لتحديث الخطة',
            'request_reason': 'عدم وضوح تاريخ اعتماد الخطة',
            'inquiry_text': 'يرجى إرفاق محضر مجلس الكلية المصادق عليه',
            'responsible_department': 'عمادة كلية الهندسة',
            'deadline': (date.today() + timedelta(days=5)).isoformat(),
        })
        self.assertEqual(r_create.status_code, 302)
        clar = ReviewerClarificationRequest.objects.get(application=self.app)
        self.assertEqual(clar.status, ReviewerClarificationRequest.RequestStatus.SUBMITTED_TO_COUNCIL)
        self.assertTrue(Notification.objects.filter(recipient=self.sec).exists())

        forward_url = reverse('accreditation:reviewer_clarification_forward', args=[clar.pk])
        respond_url = reverse('accreditation:reviewer_clarification_respond', args=[clar.pk])
        close_url = reverse('accreditation:reviewer_clarification_close', args=[clar.pk])

        # 2) Forward to Uni: GET -> 405; non-Secretariat -> 403; Secretariat POST -> FORWARDED_TO_INSTITUTION + notifies Uni
        self.assertEqual(self._client(self.sec).get(forward_url).status_code, 405)
        self.assertEqual(self._client(self.chair).post(forward_url).status_code, 403)
        self.assertEqual(self._client(self.dg_eval).post(forward_url).status_code, 403)

        Notification.objects.all().delete()
        r_fwd = self._client(self.sec).post(forward_url)
        self.assertEqual(r_fwd.status_code, 302)
        clar.refresh_from_db()
        self.assertEqual(clar.status, ReviewerClarificationRequest.RequestStatus.FORWARDED_TO_INSTITUTION)
        self.assertTrue(Notification.objects.filter(recipient=self.qo_a).exists())

        # 3) University QO sees clarifications link on application_detail (Stage 5) & submits reply
        c_qo = self._client(self.qo_a)
        r_app_detail = c_qo.get(reverse('accreditation:application_detail', args=[self.app.pk]))
        self.assertEqual(r_app_detail.status_code, 200)
        self.assertContains(r_app_detail, manage_url)

        # Cross-tenant Uni B blocked (403)
        self.assertEqual(self._client(self.qo_b).post(respond_url, {'institution_response_text': 'اختراق'}).status_code, 403)

        Notification.objects.all().delete()
        r_reply = c_qo.post(respond_url, {
            'institution_response_text': 'تم إرفاق محضر مجلس الكلية المعتمد رسمياً.',
            'response_attachment': self._pdf('council_minutes.pdf'),
        })
        self.assertEqual(r_reply.status_code, 302)
        clar.refresh_from_db()
        self.assertEqual(clar.status, ReviewerClarificationRequest.RequestStatus.REPLIED)
        self.hub.refresh_from_db()
        self.assertIsNotNone(self.hub.uni_reply_received_at)
        self.assertIn('محضر مجلس الكلية', self.hub.uni_reply_notes)
        # Notifies Secretariat (Section 2) AND Chairperson
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=2').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.chair).exists())

        # 4) Close as SATISFIED: GET -> 405; Member & Secretariat -> 403; Chair POST -> SATISFIED
        self.assertEqual(self._client(self.chair).get(close_url).status_code, 405)
        self.assertEqual(c_mem.post(close_url).status_code, 403)
        self.assertEqual(self._client(self.sec).post(close_url).status_code, 403)

        r_close = self._client(self.chair).post(close_url)
        self.assertEqual(r_close.status_code, 302)
        clar.refresh_from_db()
        self.assertEqual(clar.status, ReviewerClarificationRequest.RequestStatus.SATISFIED)
        self.assertTrue(AuditLog.objects.filter(action='CLARIFICATION_SATISFIED_CLOSED', target_id=clar.pk).exists())

        # After SATISFIED, University cannot overwrite response (403)
        self.assertEqual(c_qo.post(respond_url, {'institution_response_text': 'تعديل بعد الإغلاق'}).status_code, 403)

    # ==========================================================================
    # DR-3 & DR-4: Deliverables 4 & 5 (Visit Minutes & Preliminary Findings)
    # ==========================================================================

    def test_dr3_dr4_visit_minutes_and_preliminary_findings_sync_and_locks(self):
        schedule = self._dispatch_visit_plan()
        minutes_url = reverse('accreditation:reviewer_visit_minutes_manage', args=[self.app.pk])
        prelim_url = reverse('accreditation:reviewer_preliminary_findings_manage', args=[self.app.pk])

        c_chair = self._client(self.chair)
        c_mem = self._client(self.member1)

        # Deliverable 4: Visit Minutes shows schedule.agenda_details (bug fix!), member cannot POST (403)
        r_min_get = c_chair.get(minutes_url)
        self.assertEqual(r_min_get.status_code, 200)
        self.assertContains(r_min_get, schedule.agenda_details)
        self.assertTrue(r_min_get.context['can_edit_minutes'])
        self.assertEqual(c_mem.post(minutes_url, {'action': 'save_draft'}).status_code, 403)
        self.assertNotContains(c_mem.get(minutes_url), 'name="interviews_summary"')

        # Chair signs & submits Visit Minutes -> updates Secretariat Hub Section 3 + notifies Secretariat + locks
        Notification.objects.all().delete()
        r_sign = c_chair.post(minutes_url, {
            'action': 'sign_and_submit',
            'interviews_summary': 'تمت مقابلة 40 طالباً و12 عضو هيئة تدريس',
            'facilities_inspected_summary': 'المعامل والمكتبة مطابقة',
            'audited_records_summary': 'تدقيق 30 ملف مقرر',
            'field_observations': 'بيئة تعليمية متميزة',
            'minutes_document_file': self._pdf('visit_minutes_signed.pdf'),
        })
        self.assertEqual(r_sign.status_code, 302)
        vm = ReviewerVisitMinutes.objects.get(application=self.app)
        self.assertTrue(vm.is_signed_by_chair)
        self.hub.refresh_from_db()
        self.assertEqual(
            self.hub.site_visit_evidence_status,
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=3').exists())
        # Post-sign lock -> 403 + read-only UI
        self.assertEqual(c_chair.post(minutes_url, {'action': 'save_draft'}).status_code, 403)
        self.assertFalse(c_chair.get(minutes_url).context['can_edit_minutes'])

        # Deliverable 5: Preliminary Findings -> Chair submits -> AuditLog + Secretariat Hub Section 3 + Lock
        Notification.objects.all().delete()
        self.assertEqual(c_mem.post(prelim_url, {'action': 'submit_preliminary'}).status_code, 403)
        r_pre = c_chair.post(prelim_url, {
            'action': 'submit_preliminary',
            'preliminary_summary': 'ملخص النتائج الأولية بعد الزيارة الميدانية',
            'preliminary_strengths': 'كادر تدريسي مؤهل',
            'preliminary_gaps': 'تحديث خطط التدريب الميداني',
            'preliminary_critical_issues': 'لا توجد قضايا حرجة',
            'preliminary_report_file': self._pdf('preliminary_findings.pdf'),
        })
        self.assertEqual(r_pre.status_code, 302)
        ext_rep = ExternalReviewReport.objects.get(application=self.app)
        self.assertIsNotNone(ext_rep.preliminary_submitted_date)
        self.assertTrue(AuditLog.objects.filter(action='PRELIMINARY_FINDINGS_SUBMITTED', target_id=ext_rep.pk).exists())
        self.hub.refresh_from_db()
        self.assertEqual(
            self.hub.prelim_report_status,
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=3').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.dg_eval).exists())
        # Post-submit lock -> 403 + read-only UI
        self.assertEqual(c_chair.post(prelim_url, {'action': 'save_draft'}).status_code, 403)
        self.assertFalse(c_chair.get(prelim_url).context['can_edit_preliminary'])

    # ==========================================================================
    # DR-3: Deliverables 6 & 7 (`external_report_manage`) Sync with Secretariat & 12-Section Model
    # ==========================================================================

    def test_dr3_external_report_manage_syncs_secretariat_and_12section_final_report(self):
        self._dispatch_visit_plan()
        ext_url = reverse('accreditation:external_report_manage', args=[self.app.pk])
        c_chair = self._client(self.chair)
        c_qo = self._client(self.qo_a)

        # 1) Chair sends draft / modification report -> routes Council notification strictly to Secretariat Section 3
        Notification.objects.all().delete()
        r_draft = c_chair.post(ext_url, {
            'action': 'save_draft',
            'draft_executive_summary': 'مسودة التقرير الخارجي الشامل للجامعة',
            'draft_findings_per_standard': 'تفصيل المعايير من 1 إلى 8',
            'response_deadline_days': '10',
        })
        self.assertEqual(r_draft.status_code, 302)
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=3').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.dg_eval).exists())

        # 2) University QO exercises Right-to-Reply -> syncs Secretariat Section 2 (`uni_reply_received_at`)
        Notification.objects.all().delete()
        r_reply = c_qo.post(ext_url, {
            'action': 'submit_institution_reply',
            'institution_reply_text': 'رد الجامعة الرسمي وتوضيح استكمال جميع الملاحظات الفنية.',
            'institution_reply_file': self._pdf('uni_official_reply.pdf'),
        })
        self.assertEqual(r_reply.status_code, 302)
        self.hub.refresh_from_db()
        self.assertIsNotNone(self.hub.uni_reply_received_at)
        self.assertIn('حق الرد الرسمي', self.hub.uni_reply_notes)
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=2').exists())

        # 3) Chair finalizes report -> auto-syncs 12-section FinalExternalEvaluationReport + Secretariat Section 3!
        Notification.objects.all().delete()
        r_fin = c_chair.post(ext_url, {
            'action': 'finalize_report',
            'team_response_to_reply': 'تم قبول جميع إيضاحات الجامعة وتحديث النتائج.',
            'final_report_text': 'التقرير النهائي المعتمد للتقييم الخارجي بتوصية الاعتماد الكامل.',
            'final_recommendation': ExternalReviewReport.FinalRecommendation.FULL_ACCREDITATION,
        })
        self.assertEqual(r_fin.status_code, 302)

        final_12 = FinalExternalEvaluationReport.objects.filter(application=self.app).first()
        self.assertIsNotNone(final_12)
        self.assertEqual(final_12.workflow_stage, FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG)
        self.assertTrue(final_12.is_signed_by_chair)
        self.assertEqual(final_12.final_recommendation, FinalExternalEvaluationReport.RecommendationType.FULL_ACCREDITATION)

        self.hub.refresh_from_db()
        self.assertEqual(
            self.hub.final_report_status,
            SecretariatHubState.ExternalReportBrokerStatus.RECEIVED_FROM_CHAIR,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=3').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.dg_eval).exists())

    # ==========================================================================
    # DR-5: Secure RBAC / COI / Audit-Logged Deliverable Attachment Downloads
    # ==========================================================================

    def test_dr5_secure_deliverable_attachment_downloads_rbac_and_audit(self):
        # Seed attachments across deliverable types
        desk = ReviewerDeskReport.objects.create(
            application=self.app,
            author=self.chair,
            scope_and_basic_data='نطاق',
            received_documents_analysis='تحليل',
            desk_findings='نتائج',
            report_file=self._pdf('sec_desk.pdf'),
        )
        clar = ReviewerClarificationRequest.objects.create(
            application=self.app,
            requested_by=self.member1,
            document_name='دليل المختبر',
            request_reason='توثيق',
            inquiry_text='يرجى الإرفاق',
            response_attachment=self._pdf('sec_clar.pdf'),
        )
        task_m1 = ReviewerTaskAssignment.objects.create(
            application=self.app,
            review_team=self.team,
            assigned_by=self.chair,
            assigned_to=self.member1,
            title='مهمة العضو 1',
            instructions='تفاصيل',
            member_attachment=self._pdf('sec_task_m1.pdf'),
        )

        desk_dl = reverse('accreditation:reviewer_deliverable_download', args=['desk_report', desk.pk])
        clar_dl = reverse('accreditation:reviewer_deliverable_download', args=['clarification', clar.pk])
        task_dl = reverse('accreditation:reviewer_deliverable_download', args=['task_attachment', task_m1.pk])

        # Authorized downloads: Chair, Secretariat, DG Evaluation -> 200 + AuditLog
        for u in (self.chair, self.sec, self.dg_eval):
            r = self._client(u).get(desk_dl)
            self.assertEqual(r.status_code, 200, f'{u.username} should download desk_report')
            r.close()
        self.assertEqual(
            AuditLog.objects.filter(action='DELIVERABLE_FILE_DOWNLOADED', target_model='ReviewerDeskReport').count(),
            3,
        )

        # University A QO: allowed on clarification (200), BLOCKED on internal desk_report (403) and task_attachment (403)
        r_qo_clar = self._client(self.qo_a).get(clar_dl)
        self.assertEqual(r_qo_clar.status_code, 200)
        r_qo_clar.close()
        self.assertEqual(self._client(self.qo_a).get(desk_dl).status_code, 403)
        self.assertEqual(self._client(self.qo_a).get(task_dl).status_code, 403)

        # Cross-tenant University B QO: blocked on clarification too (403)
        self.assertEqual(self._client(self.qo_b).get(clar_dl).status_code, 403)

        # Unassigned outsider reviewer: blocked (403)
        self.assertEqual(self._client(self.outsider).get(desk_dl).status_code, 403)

        # Member 1 vs Member 2 task_attachment isolation:
        # Member 1 and Chair get 200; Member 2 gets 403!
        r_m1 = self._client(self.member1).get(task_dl)
        self.assertEqual(r_m1.status_code, 200)
        r_m1.close()
        r_ch = self._client(self.chair).get(task_dl)
        self.assertEqual(r_ch.status_code, 200)
        r_ch.close()
        self.assertEqual(self._client(self.member2).get(task_dl).status_code, 403)

        # Conflicted reviewer loses download access immediately (403)
        ConflictOfInterestDeclaration.objects.filter(application=self.app, reviewer=self.member1).update(
            is_conflict_acknowledged=True
        )
        self.assertEqual(self._client(self.member1).get(desk_dl).status_code, 403)
        self.assertEqual(self._client(self.member1).get(task_dl).status_code, 403)
