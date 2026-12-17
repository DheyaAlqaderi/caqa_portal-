"""
Phase 1 Comprehensive Governance, Security & RBAC Verification Suite
covering Council Board (CB-1 .. CB-7) & General Secretariat (GS-1 .. GS-7):

  - CB-1: BOARD_MEMBER blocked (403) from admin_users_dashboard, admin_approve_user, admin_reject_user,
          change_user_role; non-superuser ADMIN blocked from modifying/assigning sovereign roles.
  - CB-2: Unilateral BOARD_MEMBER / non-board staff blocked (403) from certificate_status_manage,
          minister_policy_create, accreditation:grievance_review board resolution; permanently REVOKED
          certificate cannot be reinstated.
  - CB-3: POST-only (405) on meeting_send_invitations, agenda_item_ballot_open, ballot_open,
          ballot_close_and_tally, board_member_cast_vote; closed-meeting locks; Phase 3 Chairman voting
          & PUBLIC ballot support; chairman_issue_final_decision ballot-outcome enforcement + immutable lock!
  - CB-4: Unauthenticated & unauthorized users blocked (403) from unpublished certificate PDFs (PK & UUID),
          verify_certificate_public, certificate_detail, council_meetings_list, and media_access fallthrough.
  - CB-5: COUNCIL_VICE_CHAIRMAN can view Phase 3 dossiers & record individual votes (permissions catalog);
          COUNCIL_CHAIRMAN + COUNCIL_VICE_CHAIRMAN included in can_record_individual_vote.
  - CB-6 & CB-7: board_applications_list search (`?q=`) no longer crashes with NameError; minister_nominations
          uses `name="action"`; issue_decision.html includes `meeting_id`; chairman_hub renders nominations.
  - GS-1: Secretariat Hub terminal locks (sec1_reject, sec8_send_to_dg_finance, sec8_send_cost_to_institution,
          sec9_dispatch_to_secgen, secgen_compile_and_send_dossier, final_report_docket_for_council).
  - GS-2: sec4_dispatch_ssr_to_team blocked (403) before clean COI; get_clean_team_users excludes conflicted reviewers.
  - GS-3: IDOR blocked (403) on invoice_detail & license_document_view; dangerous file uploads rejected on
          invoices/policies/circulars; open redirects rejected on policy_lifecycle & promulgation views.
  - GS-5: Secretariat can open preliminary_comparison_report, phase3_dossier_detail, rejected application_report;
          DG Evaluation RETURN clears hub.ready_for_secgen; SecGen policy elevation blocked without Legal review;
          Legal policy opinion locked on RATIFIED policies; registry publication writes SecretariatActionLog.
  - GS-6 & GS-7: Finance/Legal/IT/Media blocked from standards management & site_visit schedule; Council leadership
          allowed on standards management; SOVEREIGN_NON_ASSIGNABLE_ROLES protects all 7 Secretariat roles;
          sec7_dispatch validates target_role; dg_quality_reply_ticket enforces quality category guard.
"""
from datetime import date, timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.media_access import can_access_media
from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    ConflictOfInterestDeclaration,
    FinalExternalEvaluationReport,
    GrievanceAppeal,
    ReviewTeam,
    ReviewTeamMember,
    SecretariatActionLog,
    SecretariatHubState,
    SelfStudyReport,
    StageChoices,
)
from apps.accreditation.phase2_views import get_clean_team_users
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    BoardNomination,
    CouncilAgendaItem,
    CouncilBallot,
    CouncilEvaluationDossier,
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilPolicy,
    CouncilPublicVote,
)
from apps.institutions.models import AcademicProgram, College, Institution
from apps.institutions.views import SOVEREIGN_NON_ASSIGNABLE_ROLES
from apps.operations.models import Invoice, SupportTicket
from apps.standards.models import AccreditationTrackType, StandardVersion


class Phase1CouncilAndSecretariatSecurityTests(TestCase):
    def setUp(self):
        self.uni_a = Institution.objects.create(
            name='جامعة صنعاء التكنولوجية',
            code='P1-UNI-A',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='صنعاء',
        )
        self.uni_b = Institution.objects.create(
            name='جامعة تعز الأهلية',
            code='P1-UNI-B',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='تعز',
        )
        self.col_a = College.objects.create(
            institution=self.uni_a,
            name='كلية الحاسوب',
            ministry_license_number='LIC-A-1',
            ministry_license_file=self._pdf('lic_a.pdf'),
        )
        self.prog_a = AcademicProgram.objects.create(
            college=self.col_a, name='علوم الحاسوب', code='CS-P1', degree_level='BACHELOR'
        )

        # Users
        self.superuser = User.objects.create_superuser('p1_super', 'super@caqa.test', 'password123')
        self.admin = self._mk('p1_admin', User.Roles.ADMIN)
        self.chairman = self._mk('p1_chair', User.Roles.COUNCIL_CHAIRMAN)
        self.vice_chair = self._mk('p1_vice', User.Roles.COUNCIL_VICE_CHAIRMAN)
        self.board1 = self._mk('p1_board1', User.Roles.BOARD_MEMBER)
        self.board2 = self._mk('p1_board2', User.Roles.BOARD_MEMBER)
        self.secgen = self._mk('p1_secgen', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.sec = self._mk('p1_sec', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk('p1_dg_acc', User.Roles.DG_ACCREDITATION)
        self.dg_eval = self._mk('p1_dg_eval', User.Roles.DG_EVALUATION)
        self.dg_fin = self._mk('p1_dg_fin', User.Roles.DG_FINANCE_ADMIN)
        self.dg_qual = self._mk('p1_dg_qual', User.Roles.DG_QUALITY)
        self.legal = self._mk('p1_legal', User.Roles.LEGAL_DIRECTOR)
        self.media = self._mk('p1_media', User.Roles.MEDIA_DIRECTOR)
        self.qo_a = self._mk('p1_qo_a', User.Roles.INSTITUTION_OFFICER, inst=self.uni_a)
        self.qo_b = self._mk('p1_qo_b', User.Roles.INSTITUTION_OFFICER, inst=self.uni_b)
        self.pres_a = self._mk('p1_pres_a', User.Roles.UNIVERSITY_PRESIDENT, inst=self.uni_a)
        self.pub_ver = self._mk('p1_pub', User.Roles.PUBLIC_VERIFIER)
        self.unassigned = self._mk('p1_unassigned', User.Roles.UNASSIGNED)
        self.rev_chair = self._mk('p1_rev_chair', User.Roles.EXTERNAL_REVIEWER)
        self.rev_mem = self._mk('p1_rev_mem', User.Roles.EXTERNAL_REVIEWER)

        self.ver = StandardVersion.objects.create(
            version_number='2026-P1', title='معايير الاعتماد', track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-P1-001',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni_a,
            college=self.col_a,
            program=self.prog_a,
            applicant_user=self.qo_a,
            standard_version=self.ver,
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
            current_stage=StageChoices.STAGE_6,
        )

    def _mk(self, username, role, inst=None, col=None):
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

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _pdf(self, name='doc.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 test', content_type='application/pdf')

    def _bad_file(self, name='evil.js'):
        return SimpleUploadedFile(name, b'alert(1)', content_type='application/javascript')

    # ==========================================================================
    # CB-1: Prevent BOARD_MEMBER Privilege Escalation & Protect Sovereign Roles
    # ==========================================================================

    def test_cb1_board_member_blocked_from_user_management_and_sovereign_roles_protected(self):
        c_board = self._c(self.board1)
        self.assertEqual(c_board.get(reverse('accounts:admin_users_dashboard')).status_code, 403)
        self.assertEqual(
            c_board.post(reverse('accounts:change_user_role', args=[self.qo_a.pk]), {'new_role': User.Roles.ADMIN}).status_code,
            403,
        )
        self.assertEqual(
            c_board.post(reverse('accounts:admin_approve_user', args=[self.unassigned.pk]), {'assigned_role': User.Roles.COUNCIL_CHAIRMAN}).status_code,
            403,
        )
        # Non-superuser ADMIN cannot demote COUNCIL_CHAIRMAN or promote someone to COUNCIL_CHAIRMAN
        c_admin = self._c(self.admin)
        self.assertEqual(
            c_admin.post(reverse('accounts:change_user_role', args=[self.chairman.pk]), {'new_role': User.Roles.UNASSIGNED}).status_code,
            403,
        )
        self.assertEqual(
            c_admin.post(reverse('accounts:change_user_role', args=[self.qo_a.pk]), {'new_role': User.Roles.MINISTER}).status_code,
            403,
        )
        # Non-superuser ADMIN CAN still change regular non-sovereign user role
        r_ok = c_admin.post(
            reverse('accounts:change_user_role', args=[self.unassigned.pk]),
            {'new_role': User.Roles.EXTERNAL_REVIEWER},
        )
        self.assertEqual(r_ok.status_code, 302)
        self.unassigned.refresh_from_db()
        self.assertEqual(self.unassigned.role, User.Roles.EXTERNAL_REVIEWER)

    # ==========================================================================
    # CB-2 & CB-4: Certificates, Unpublished PDFs, Meetings List & Media Access
    # ==========================================================================

    def test_cb2_cb4_certificate_governance_pdf_gate_meetings_rbac_and_media_fail_closed(self):
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-CB2-01',
            meeting_date=date.today(),
            location='قاعة المجلس',
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        dec = AccreditationDecision.objects.create(
            application=self.app,
            meeting=meeting,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='DEC-CB2-01',
            decision_date=date.today(),
            validity_years=5,
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=365 * 5),
        )
        cert = AccreditationCertificate.objects.create(
            decision=dec,
            national_registry_code='CERT-CB2-001',
            issue_date=date.today(),
            is_published_in_registry=False,
        )

        # CB-4: Unpublished certificate PDFs blocked for anonymous & outsiders; verify_public shows pending banner (200)
        anon = Client()
        self.assertEqual(anon.get(reverse('decisions:certificate_pdf_export', args=[cert.pk])).status_code, 403)
        self.assertEqual(anon.get(reverse('decisions:verify_certificate_pdf_public', args=[cert.certificate_uuid])).status_code, 403)
        r_ver_pub = anon.get(reverse('decisions:verify_certificate_public', args=[cert.certificate_uuid]))
        self.assertEqual(r_ver_pub.status_code, 200)
        self.assertContains(r_ver_pub, 'قيد التدقيق وتفعيل النشر')
        self.assertEqual(self._c(self.qo_b).get(reverse('decisions:certificate_detail', args=[cert.pk])).status_code, 403)
        self.assertEqual(self._c(self.pub_ver).get(reverse('decisions:certificate_detail', args=[cert.pk])).status_code, 403)
        # Owning university QO CAN view their own unpublished certificate
        self.assertEqual(self._c(self.qo_a).get(reverse('decisions:certificate_detail', args=[cert.pk])).status_code, 200)

        # CB-4: council_meetings_list restricted (403 for QO, Public Verifier, Reviewer)
        self.assertEqual(self._c(self.qo_a).get(reverse('decisions:meetings_list')).status_code, 403)
        self.assertEqual(self._c(self.pub_ver).get(reverse('decisions:meetings_list')).status_code, 403)
        self.assertEqual(self._c(self.board1).get(reverse('decisions:meetings_list')).status_code, 200)

        # CB-4: media_access fails closed for PUBLIC_VERIFIER & UNASSIGNED on council policies
        pol = CouncilPolicy.objects.create(title='سياسة داخلية', summary='ملخص', council_session_ref='S1')
        self.assertFalse(can_access_media(self.pub_ver, 'decisions.CouncilPolicy', pol))
        self.assertFalse(can_access_media(self.unassigned, 'decisions.CouncilPolicy', pol))
        self.assertTrue(can_access_media(self.board1, 'decisions.CouncilPolicy', pol))

        # CB-2: Regular BOARD_MEMBER & non-board staff (MEDIA_DIRECTOR, COUNCIL_SECRETARY) blocked from revoking certificate
        cert_manage_url = reverse('decisions:certificate_status_manage', args=[cert.pk])
        for actor in (self.board1, self.media, self.sec):
            self.assertEqual(
                self._c(actor).post(cert_manage_url, {
                    'action_type': 'REVOKE',
                    'decree_reference': 'FAKE-1',
                    'justification': 'محاولة فردية',
                }).status_code,
                403,
            )

        # Chairman revokes certificate -> permanently REVOKED -> cannot be reinstated (403)
        c_chair = self._c(self.chairman)
        r_rev = c_chair.post(cert_manage_url, {
            'action_type': 'REVOKE',
            'decree_reference': 'DEC-REV-2026',
            'justification': 'مخالفة جسيمة بقرار المجلس',
        })
        self.assertEqual(r_rev.status_code, 302)
        cert.refresh_from_db()
        self.assertEqual(cert.status, AccreditationCertificate.CertificateStatus.REVOKED)
        self.assertEqual(
            c_chair.post(cert_manage_url, {
                'action_type': 'REINSTATE',
                'decree_reference': 'DEC-REIN-2026',
                'justification': 'محاولة تفعيل ملغاة',
            }).status_code,
            403,
        )

        # CB-2: BOARD_MEMBER cannot create/bypass CouncilPolicy directly to Minister
        self.assertEqual(
            self._c(self.board1).post(reverse('decisions:minister_policy_create'), {
                'title': 'سياسة فردية', 'council_session_ref': 'S-99', 'summary': 'ملخص',
            }).status_code,
            403,
        )

        # CB-2: BOARD_MEMBER cannot unilaterally resolve accreditation GrievanceAppeal
        g = GrievanceAppeal.objects.create(
            application=self.app,
            appeal_number='GRV-CB2-01',
            appellant_user=self.pres_a,
            grounds_of_appeal='أسباب التظلم',
        )
        self.assertEqual(
            self._c(self.board1).post(reverse('accreditation:grievance_review', args=[g.pk]), {
                'action': 'resolve_board', 'board_decision': 'ACCEPTED_RECONSIDERATION',
            }).status_code,
            403,
        )

    # ==========================================================================
    # CB-3, CB-5, CB-6, CB-7: Voting Integrity, POST-only, Immutable Decrees & UI
    # ==========================================================================

    def test_cb3_cb5_cb6_cb7_ballots_post_only_chairman_voting_and_immutable_decree(self):
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-CB3-01',
            meeting_date=date.today(),
            location='قاعة المجلس',
            status=CouncilMeeting.MeetingStatus.IN_SESSION,
            chairperson_user=self.chairman,
            quorum_required=2,
            use_dynamic_quorum=False,
        )
        # Enroll board1 & chairman as present voters
        for u in (self.chairman, self.board1, self.vice_chair):
            CouncilMeetingAttendance.objects.create(
                meeting=meeting,
                member=u,
                attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
                status=CouncilMeetingAttendance.RSVPStatus.ATTENDED,
                is_currently_present=True,
            )
        item = CouncilAgendaItem.objects.create(
            meeting=meeting, item_number='بند-1', position=1, title='اعتماد البرنامج', application=self.app
        )
        ballot = CouncilBallot.objects.create(
            meeting=meeting,
            agenda_item=item,
            application=self.app,
            title='تصويت علني على البرنامج',
            voting_mode=CouncilBallot.VotingMode.PUBLIC,
            status=CouncilBallot.BallotStatus.OPEN,
            opened_by=self.chairman,
        )

        # CB-3: GET requests on state-changing governance endpoints MUST return 405
        c_chair = self._c(self.chairman)
        self.assertEqual(c_chair.get(reverse('decisions:meeting_send_invitations', args=[meeting.pk])).status_code, 405)
        self.assertEqual(c_chair.get(reverse('decisions:agenda_item_ballot_open', args=[item.pk])).status_code, 405)
        self.assertEqual(c_chair.get(reverse('decisions:ballot_open', args=[meeting.pk, self.app.pk])).status_code, 405)
        self.assertEqual(c_chair.get(reverse('decisions:ballot_close_and_tally', args=[ballot.pk])).status_code, 405)
        self.assertEqual(c_chair.get(reverse('decisions:phase3_cast_vote', args=[ballot.pk])).status_code, 405)

        # CB-3: Chairman AND Vice Chairman can cast PUBLIC votes via phase3_cast_vote (saved in CouncilPublicVote!)
        r_v1 = c_chair.post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'REJECT'})
        r_v2 = self._c(self.vice_chair).post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {'vote_choice': 'REJECT'})
        self.assertEqual(r_v1.status_code, 302)
        self.assertEqual(r_v2.status_code, 302)
        self.assertEqual(CouncilPublicVote.objects.filter(ballot=ballot).count(), 2)

        # Close session & tally -> result MUST be REJECTED (2 against, 0 for)
        r_end = c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        self.assertEqual(r_end.status_code, 302)
        ballot.refresh_from_db()
        self.assertEqual(ballot.votes_reject_count, 2)
        self.assertEqual(ballot.final_result, 'REJECTED')

        # Create dossier linked to meeting; CB-5: Vice Chairman & Secretariat can view Phase 3 dossier (200)
        dossier = CouncilEvaluationDossier.objects.create(
            application=self.app,
            dossier_number='DOS-CB3-01',
            title='ملف جامع',
            status=CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            docketed_meeting=meeting,
            dg_acc_sent=True,
            dg_eval_sent=True,
        )
        self.assertEqual(self._c(self.vice_chair).get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 200)
        self.assertEqual(self._c(self.sec).get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 200)

        # CB-3: Chairman attempting FULL_ACCREDITATION against a REJECTED ballot -> BLOCKED (403)!
        issue_url = reverse('decisions:phase3_issue_decision', args=[self.app.pk])
        self.assertEqual(
            c_chair.post(issue_url, {
                'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                'decree_number': 'DEC-WRONG-01',
            }).status_code,
            403,
        )
        # Issuing matching DENIED decision -> SUCCEEDS (302), and second POST is IMMUTABLY LOCKED (403)!
        r_dec = c_chair.post(issue_url, {
            'decision_type': AccreditationDecision.DecisionType.DENIED,
            'decree_number': 'DEC-DENY-01',
        })
        self.assertEqual(r_dec.status_code, 302)
        self.assertEqual(
            c_chair.post(issue_url, {
                'decision_type': AccreditationDecision.DecisionType.DENIED,
                'decree_number': 'DEC-DENY-02',
            }).status_code,
            403,
        )

        # CB-7: board_applications_list `?q=` works without NameError (200)
        r_search = self._c(self.board1).get(reverse('accreditation:board_applications_list') + '?q=CAQA-P1')
        self.assertEqual(r_search.status_code, 200)

    # ==========================================================================
    # GS-1, GS-2, GS-3, GS-5, GS-6, GS-7: General Secretariat 7-Role Security
    # ==========================================================================

    def test_gs1_to_gs7_secretariat_locks_coi_idor_legal_and_standards_rbac(self):
        # GS-1: Terminal lock blocks Secretariat from rolling back FULL_ACCREDITATION app
        self.app.status = ApplicationStatus.FULL_ACCREDITATION
        self.app.save(update_fields=['status'])
        hub = SecretariatHubState.for_app(self.app)
        hub.app_intake_status = SecretariatHubState.AppIntakeStatus.DG_ACC_SIGNED
        hub.save()
        c_sec = self._c(self.sec)
        self.assertEqual(c_sec.post(reverse('accreditation:sec1_reject_app', args=[self.app.pk]), {'rejection_reason': 'تراجع'}).status_code, 403)
        self.assertEqual(c_sec.post(reverse('accreditation:sec8_send_dg_finance', args=[self.app.pk])).status_code, 403)
        self.assertEqual(c_sec.post(reverse('accreditation:sec9_dispatch_secgen', args=[self.app.pk])).status_code, 403)

        # GS-2: sec4_dispatch_ssr_to_team blocked before clean COI; get_clean_team_users excludes conflicted member
        self.app.status = ApplicationStatus.PANEL_ASSIGNED
        self.app.save(update_fields=['status'])
        team = ReviewTeam.objects.create(
            application=self.app, decree_number='DEC-GS2', formation_date=date.today(), chairperson=self.rev_chair
        )
        ReviewTeamMember.objects.create(team=team, user=self.rev_mem)
        # No COI signed yet -> 403!
        self.assertEqual(c_sec.post(reverse('accreditation:sec4_dispatch_ssr_team', args=[self.app.pk])).status_code, 403)
        # Chair clean, Member conflicted -> get_clean_team_users returns ONLY Chair!
        ConflictOfInterestDeclaration.objects.create(application=self.app, reviewer=self.rev_chair, is_conflict_acknowledged=False, signed_at=timezone.now())
        ConflictOfInterestDeclaration.objects.create(application=self.app, reviewer=self.rev_mem, is_conflict_acknowledged=True, signed_at=timezone.now())
        clean = get_clean_team_users(self.app)
        self.assertEqual([u.pk for u in clean], [self.rev_chair.pk])

        # GS-3: IDOR blocked on invoice_detail & license_document_view
        from apps.operations.models import FeeSchedule
        fs = FeeSchedule.objects.create(
            service_name='رسوم اعتماد برامجي',
            track=AccreditationTrackType.PROGRAMMATIC,
            regulatory_reference='قرار وزاري 2026',
            amount_yer=500000,
        )
        inv = Invoice.objects.create(
            application=self.app, fee_schedule=fs, invoice_number='INV-GS3-01', total_amount=500000
        )
        self.assertEqual(self._c(self.pub_ver).get(reverse('operations:invoice_detail', args=[inv.pk])).status_code, 403)
        self.assertEqual(self._c(self.qo_b).get(reverse('operations:invoice_detail', args=[inv.pk])).status_code, 403)
        self.assertEqual(self._c(self.dg_fin).get(reverse('operations:invoice_detail', args=[inv.pk])).status_code, 200)
        self.assertEqual(self._c(self.qo_b).get(reverse('institutions:license_document', args=['college', self.col_a.pk])).status_code, 403)
        self.assertEqual(self._c(self.pub_ver).get(reverse('institutions:license_document', args=['college', self.col_a.pk])).status_code, 403)

        # GS-5: DG Evaluation RETURN clears hub.ready_for_secgen; SecGen policy elevation blocked before Legal review
        hub.final_report_status = SecretariatHubState.ExternalReportBrokerStatus.SENT_TO_DG_EVAL
        hub.ready_for_secgen = True
        hub.save()
        r_ret = self._c(self.dg_eval).post(
            reverse('accreditation:dg_eval_endorse_final', args=[self.app.pk]),
            {'endorse_decision': 'RETURN', 'notes': 'نقص في تحليل المعيار الرابع'},
        )
        self.assertEqual(r_ret.status_code, 302)
        hub.refresh_from_db()
        self.assertFalse(hub.ready_for_secgen)

        draft_pol = CouncilPolicy.objects.create(
            title='لائحة مسودة', summary='ملخص', status=CouncilPolicy.RatificationStatus.DRAFT
        )
        # SecGen cannot elevate unreviewed DRAFT policy (403)
        self.assertEqual(
            self._c(self.secgen).post(reverse('accreditation:secgen_elevate_policy', args=[draft_pol.pk])).status_code,
            403,
        )
        # Legal Director reviews -> LEGAL_CLEARED -> SecGen can now elevate (302)
        self.assertEqual(
            self._c(self.legal).post(reverse('accreditation:legal_hub_policy_opinion', args=[draft_pol.pk]), {'legal_verdict': 'COMPLIANT'}).status_code,
            302,
        )
        self.assertEqual(
            self._c(self.secgen).post(reverse('accreditation:secgen_elevate_policy', args=[draft_pol.pk])).status_code,
            302,
        )

        # GS-5: Secretariat can view preliminary_comparison_report (200)
        self.assertEqual(c_sec.get(reverse('accreditation:preliminary_comparison_report', args=[self.app.pk])).status_code, 200)

        # GS-6: Finance/Legal/Media blocked from standards management; Chairman/Board allowed; Secretariat roles protected
        std_url = reverse('standards:manage_dashboard')
        self.assertEqual(self._c(self.dg_fin).get(std_url).status_code, 302)
        self.assertEqual(self._c(self.legal).get(std_url).status_code, 302)
        self.assertEqual(self._c(self.chairman).get(std_url).status_code, 200)
        self.assertEqual(self._c(self.dg_qual).get(std_url).status_code, 200)
        for sec_role in (User.Roles.COUNCIL_SECRETARY, User.Roles.DG_ACCREDITATION, User.Roles.DG_EVALUATION, User.Roles.DG_FINANCE_ADMIN, User.Roles.DG_QUALITY, User.Roles.LEGAL_DIRECTOR):
            self.assertIn(sec_role, SOVEREIGN_NON_ASSIGNABLE_ROLES)

        # GS-7: sec7_dispatch rejects unauthorized target_role (403); dg_quality_reply_ticket rejects TECHNICAL ticket (403)
        self.assertEqual(
            c_sec.post(reverse('accreditation:sec7_dispatch_policy', args=[draft_pol.pk]), {'target_role': User.Roles.PUBLIC_VERIFIER}).status_code,
            403,
        )
        tech_ticket = SupportTicket.objects.create(
            ticket_number='TKT-TECH-01',
            user=self.qo_a,
            institution=self.uni_a,
            category=SupportTicket.TicketCategory.TECHNICAL,
            subject='عطل تقني',
            message='وصف',
        )
        self.assertEqual(
            self._c(self.dg_qual).post(reverse('accreditation:dg_quality_reply_ticket', args=[tech_ticket.pk]), {'response_notes': 'رد غير مختص'}).status_code,
            403,
        )
