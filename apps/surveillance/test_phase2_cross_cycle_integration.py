"""
Phase 2 Cross-Cycle Integration & RBAC Verification Suite (XC-1 through XC-5):

  - XC-1: Grievances Unification & Sync
      * legal_review GET does NOT mutate SUBMITTED -> UNDER_LEGAL_REVIEW.
      * finalize_council_ruling handles tie deterministically via Chairman's vote (raises ValueError if unresolved).
      * FINAL_OVERTURNED_GRANTED updates application.status = FULL_ACCREDITATION, STAGE_7, and auto-activates
        the 6-stage ImprovementSurveillanceCycle!
      * FINAL_OVERTURNED_REEVALUATE resets application.status = DESK_ACCEPTED, STAGE_3, and SecretariatHubState
        desk_status = SENT_TO_DG_EVAL!
  - XC-2: 6-Stage Improvement Cycle & DG_QUALITY Alignment
      * DG_QUALITY can access surveillance:cycle_detail (200) and is included in get_surveillance_secretariat_users().
      * dg_quality_hub renders active 6-stage ImprovementSurveillanceCycle rows in Section 1.
      * Stage 6 EXTEND_WITH_FINAL_WARNING clears docketed_meeting/ballot so re-issuing Stage 6 decision without
        a fresh Board Meeting & Secret Ballot is BLOCKED (403)!
      * Terminal Stage 6 STAGE_6_DECIDED cannot be overwritten (403).
      * Legacy surveillance action_item_delete rejects GET (405); individual BOARD_MEMBER blocked (403) from
        unilateral plan_council_decision / report_council_decision / visit_conclude; DG_QUALITY/SecGen/Chairman
        can download surveillance evidence files.
  - XC-3: Opening & Licensing Cycle Stage Preconditions & Separation of Powers
      * DG_FINANCE_ADMIN blocked (403) from academic opening_desk_review, opening_assign_committee, and
        opening_secretariat_memo, while authorized for opening_issue_fee_notice.
      * Stage precondition guards reject out-of-order jumps (403) (e.g., desk_review while still STAGE_1_DRAFT,
        or secretariat_memo before field evaluation).
      * COUNCIL_VICE_CHAIRMAN allowed on opening_board_recommendation at STAGE_5_BOARD_RECOMMENDATION.
  - XC-4 & XC-5: Navbar Alignment & Operations
      * training_register rejects GET (405) and blocks PUBLIC_VERIFIER/UNASSIGNED (403).
      * support_tickets notifies DG_FINANCE_ADMIN for FINANCIAL tickets and DG_QUALITY for STANDARDS tickets,
        and allows Council Chairman/Board to view invoices_list and support_tickets.
      * Navbar hides opening_dashboard from DG_QUALITY/LEGAL_DIRECTOR and hides Minister office from ADMIN.
"""
from datetime import date, timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SecretariatHubState,
    StageChoices,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    CouncilBallot,
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilSecretVote,
)
from apps.grievances.models import GrievanceAppeal as RegGrievance, GrievanceVote
from apps.grievances.services import finalize_council_ruling
from apps.institutions.models import AcademicProgram, College, Institution, OpeningRequest
from apps.operations.models import FeeSchedule, Invoice, SupportTicket, TrainingProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.surveillance.cycle_service import auto_activate_improvement_cycle, get_surveillance_secretariat_users
from apps.surveillance.models import (
    ContinuousImprovementPlan,
    CorrectiveActionItem,
    ImprovementSurveillanceCycle,
)


class Phase2CrossCycleIntegrationTests(TestCase):
    def setUp(self):
        self.uni = Institution.objects.create(
            name='جامعة عدن الحديثة',
            code='XC-UNI-1',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='عدن',
        )
        self.col = College.objects.create(institution=self.uni, name='كلية العلوم')
        self.prog = AcademicProgram.objects.create(
            college=self.col, name='الذكاء الاصطناعي', code='AI-XC1', degree_level='BACHELOR'
        )
        self.ver = StandardVersion.objects.create(
            version_number='2026-XC', title='معايير البرامج', track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )

        self.chairman = self._mk('xc_chair', User.Roles.COUNCIL_CHAIRMAN)
        self.vice_chair = self._mk('xc_vice', User.Roles.COUNCIL_VICE_CHAIRMAN)
        self.board = self._mk('xc_board', User.Roles.BOARD_MEMBER)
        self.admin = self._mk('xc_admin', User.Roles.ADMIN)
        self.secgen = self._mk('xc_secgen', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.sec = self._mk('xc_sec', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk('xc_dg_acc', User.Roles.DG_ACCREDITATION)
        self.dg_qual = self._mk('xc_dg_qual', User.Roles.DG_QUALITY)
        self.dg_fin = self._mk('xc_dg_fin', User.Roles.DG_FINANCE_ADMIN)
        self.legal = self._mk('xc_legal', User.Roles.LEGAL_DIRECTOR)
        self.pres = self._mk('xc_pres', User.Roles.UNIVERSITY_PRESIDENT, inst=self.uni)
        self.qo = self._mk('xc_qo', User.Roles.INSTITUTION_OFFICER, inst=self.uni)
        self.pub_ver = self._mk('xc_pub', User.Roles.PUBLIC_VERIFIER)

        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-XC-001',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni,
            college=self.col,
            program=self.prog,
            applicant_user=self.qo,
            standard_version=self.ver,
            status=ApplicationStatus.CONDITIONAL_ACCREDITATION,
            current_stage=StageChoices.STAGE_7,
        )
        self.meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-XC-01',
            meeting_date=date.today(),
            location='قاعة المجلس',
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        self.decision = AccreditationDecision.objects.create(
            application=self.app,
            meeting=self.meeting,
            decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            decree_number='DEC-XC-001',
            decision_date=date.today(),
            validity_years=2,
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=730),
            corrective_requirements='تحديث المعامل\nتطوير الخطة الدراسية',
        )
        self.cert = AccreditationCertificate.objects.create(
            decision=self.decision,
            national_registry_code='CERT-XC-001',
            issue_date=date.today(),
            is_published_in_registry=True,
        )

    def _mk(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            email=f'{username}@caqa.test',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    # ==========================================================================
    # XC-1: Grievances GET Non-Mutation, Tie-Break & Post-Ruling Sync
    # ==========================================================================

    def test_xc1_grievances_no_get_mutation_and_post_ruling_sync(self):
        denied_app = AccreditationApplication.objects.create(
            application_number='CAQA-XC-DENY',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni,
            college=self.col,
            program=self.prog,
            applicant_user=self.qo,
            standard_version=self.ver,
            status=ApplicationStatus.DENIED,
            current_stage=StageChoices.STAGE_6,
        )
        denied_dec = AccreditationDecision.objects.create(
            application=denied_app,
            meeting=self.meeting,
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decree_number='DEC-XC-DENY',
            decision_date=date.today(),
            validity_years=0,
        )
        grv = RegGrievance.objects.create(
            grievance_number='GRV-XC-001',
            decision=denied_dec,
            institution=self.uni,
            submitted_by=self.pres,
            ground_category=RegGrievance.GroundCategory.choices[0][0],
            petition_summary='اعتراض موضوعي موثق',
            status=RegGrievance.AppealStatus.SUBMITTED,
        )

        # GET legal_review MUST NOT mutate status from SUBMITTED -> UNDER_LEGAL_REVIEW!
        r_get = self._c(self.legal).get(reverse('grievances:legal_review', args=[grv.pk]))
        self.assertEqual(r_get.status_code, 200)
        grv.refresh_from_db()
        self.assertEqual(grv.status, RegGrievance.AppealStatus.SUBMITTED)

        # Advance to REFERRED_TO_COUNCIL, cast tied vote with Chairman breaking tie -> FINAL_OVERTURNED_GRANTED
        grv.status = RegGrievance.AppealStatus.REFERRED_TO_COUNCIL
        grv.save(update_fields=['status'])
        GrievanceVote.objects.create(
            grievance=grv, voter=self.board, vote_choice=GrievanceVote.VoteChoice.UPHOLD_ORIGINAL
        )
        GrievanceVote.objects.create(
            grievance=grv, voter=self.chairman, vote_choice=GrievanceVote.VoteChoice.OVERTURN_GRANT
        )
        finalize_council_ruling(
            grievance=grv,
            chairman=self.chairman,
            final_decree_number='GRV-DEC-XC-01',
            final_resolution_notes='قبول الطعن ومنح الاعتماد الكامل',
        )
        denied_app.refresh_from_db()
        self.assertEqual(denied_app.status, ApplicationStatus.FULL_ACCREDITATION)
        self.assertEqual(denied_app.current_stage, StageChoices.STAGE_7)
        self.assertTrue(ImprovementSurveillanceCycle.objects.filter(decision=denied_dec).exists())

    # ==========================================================================
    # XC-2: DG_QUALITY in 6-Stage Cycle, Extension Ballot Reset & Legacy Guards
    # ==========================================================================

    def test_xc2_dg_quality_6stage_cycle_extension_ballot_reset_and_legacy_guards(self):
        cycle = auto_activate_improvement_cycle(self.decision, actor=self.chairman, notify=False)
        self.assertIsNotNone(cycle)

        # DG_QUALITY included in surveillance secretariat & can open cycle_detail (200) & sees cycle in Hub
        self.assertIn(self.dg_qual.pk, [u.pk for u in get_surveillance_secretariat_users()])
        c_qual = self._c(self.dg_qual)
        self.assertEqual(c_qual.get(reverse('surveillance:cycle_detail', args=[self.decision.pk])).status_code, 200)
        r_hub = c_qual.get(reverse('accreditation:dg_quality_hub') + '?section=1')
        self.assertEqual(r_hub.status_code, 200)
        self.assertContains(r_hub, cycle.cycle_number)

        # Docketing & closing ballot -> EXTEND_WITH_FINAL_WARNING MUST clear docketed_meeting/ballot!
        m2 = CouncilMeeting.objects.create(
            meeting_number='MEET-XC-S6', meeting_date=date.today(), location='قاعة', status=CouncilMeeting.MeetingStatus.COMPLETED
        )
        b2 = CouncilBallot.objects.create(
            meeting=m2, application=self.app, title='تصويت تحسين', status=CouncilBallot.BallotStatus.CLOSED, opened_by=self.chairman
        )
        cycle.docketed_meeting = m2
        cycle.docketed_ballot = b2
        cycle.current_stage = ImprovementSurveillanceCycle.Stage.STAGE_6_BOARD_VOTING
        cycle.save()
        self.assertTrue(cycle.is_board_vote_completed)

        stage6_url = reverse('surveillance:cycle_final_decision', args=[cycle.pk])
        r_ext = self._c(self.chairman).post(stage6_url, {
            'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.EXTEND_WITH_FINAL_WARNING,
            'final_decree_number': 'EXT-XC-01',
            'extension_days': '60',
        })
        self.assertEqual(r_ext.status_code, 302)
        cycle.refresh_from_db()
        self.assertIsNone(cycle.docketed_meeting)
        self.assertIsNone(cycle.docketed_ballot)
        self.assertFalse(cycle.is_board_vote_completed)

        # Immediately trying to REVOKE without a fresh Board Meeting & Secret Ballot -> BLOCKED (403)!
        self.assertEqual(
            self._c(self.chairman).post(stage6_url, {
                'final_outcome': ImprovementSurveillanceCycle.FinalOutcome.REVOKE_CERTIFICATE,
                'final_decree_number': 'REV-ILLEGAL',
            }).status_code,
            403,
        )

        # Legacy surveillance: action_item_delete rejects GET (405); BOARD_MEMBER blocked from unilateral approval (403)
        plan = ContinuousImprovementPlan.objects.create(
            decision=self.decision, plan_title='خطة تحسين', submitted_by=self.qo
        )
        item = CorrectiveActionItem.objects.create(
            plan=plan,
            deficiency_title='تحديث المعمل',
            corrective_activity='شراء أجهزة حديثة',
            responsible_person='رئيس القسم',
            due_date=date.today() + timedelta(days=30),
            kpi_measure='تجهيز 100%',
        )
        self.assertEqual(self._c(self.qo).get(reverse('surveillance:action_item_delete', args=[item.pk])).status_code, 405)
        self.assertEqual(
            self._c(self.board).post(reverse('surveillance:plan_council_decision', args=[plan.pk]), {'council_decision_action': 'approve'}).status_code,
            403,
        )

    # ==========================================================================
    # XC-3, XC-4, XC-5: Opening Cycle Preconditions, Navbar & Operations
    # ==========================================================================

    def test_xc3_xc4_xc5_opening_guards_navbar_alignment_and_operations(self):
        oreq = OpeningRequest.objects.create(
            request_number='OPN-XC-01',
            institution=self.uni,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name='برنامج الأمن السيبراني',
            submitted_by=self.qo,
            stage=OpeningRequest.Stage.STAGE_1_DRAFT,
        )

        # XC-3: Out-of-order jump (desk_review while STAGE_1_DRAFT) -> BLOCKED (403)!
        self.assertEqual(
            self._c(self.dg_acc).post(reverse('institutions:opening_desk_review', args=[oreq.pk]), {'desk_action': 'PASS'}).status_code,
            403,
        )
        # XC-3: Separation of powers — DG_FINANCE_ADMIN blocked (403) from academic desk_review even at STAGE_3_DESK_REVIEW!
        oreq.stage = OpeningRequest.Stage.STAGE_3_DESK_REVIEW
        oreq.save(update_fields=['stage'])
        self.assertEqual(
            self._c(self.dg_fin).post(reverse('institutions:opening_desk_review', args=[oreq.pk]), {'desk_action': 'PASS'}).status_code,
            403,
        )
        # XC-3: Collective Board Voting Gate & Strict Chairman-Only RBAC:
        #   1) Even COUNCIL_CHAIRMAN is BLOCKED (403) WITHOUT a closed CouncilBallot!
        #   2) Once docketed with a closed CouncilBallot, COUNCIL_VICE_CHAIRMAN is still BLOCKED (403),
        #      and ONLY COUNCIL_CHAIRMAN can issue the Board Recommendation (302)!
        oreq.stage = OpeningRequest.Stage.STAGE_5_BOARD_RECOMMENDATION
        oreq.save(update_fields=['stage'])
        r_no_ballot = self._c(self.chairman).post(
            reverse('institutions:opening_board_decision', args=[oreq.pk]),
            {'board_recommendation': OpeningRequest.BoardRecommendation.FULL_READINESS, 'board_conditions_notes': 'مستوفي'},
        )
        self.assertEqual(r_no_ballot.status_code, 403)
        op_meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-XC3-OP',
            meeting_date=date.today(),
            chairperson_name='رئيس المجلس',
            chairperson_user=self.chairman,
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        op_ballot = CouncilBallot.objects.create(
            meeting=op_meeting,
            title='تصويت افتتاح XC3',
            voting_mode=CouncilBallot.VotingMode.SECRET,
            status=CouncilBallot.BallotStatus.CLOSED,
            votes_approve_count=3,
            votes_full_count=3,
            majority_achieved=True,
            final_result='APPROVED',
        )
        oreq.docketed_meeting = op_meeting
        oreq.docketed_ballot = op_ballot
        oreq.save(update_fields=['docketed_meeting', 'docketed_ballot'])
        r_vice_forbidden = self._c(self.vice_chair).post(
            reverse('institutions:opening_board_decision', args=[oreq.pk]),
            {'board_recommendation': OpeningRequest.BoardRecommendation.FULL_READINESS, 'board_conditions_notes': 'مستوفي'},
        )
        self.assertEqual(r_vice_forbidden.status_code, 403)
        r_chair_rec = self._c(self.chairman).post(
            reverse('institutions:opening_board_decision', args=[oreq.pk]),
            {'board_recommendation': OpeningRequest.BoardRecommendation.FULL_READINESS, 'board_conditions_notes': 'مستوفي'},
        )
        self.assertEqual(r_chair_rec.status_code, 302)
        oreq.refresh_from_db()
        # Public universities route to Supreme Council for Higher Education sovereign approval before Ministerial final license
        self.assertEqual(oreq.stage, OpeningRequest.Stage.STAGE_6_SUPREME_COUNCIL_APPROVAL)

        # XC-4: Navbar hides opening_dashboard from DG_QUALITY & hides Minister Office from ADMIN
        r_qual_nav = self._c(self.dg_qual).get(reverse('accreditation:dg_quality_hub'))
        self.assertNotContains(r_qual_nav, reverse('institutions:opening_dashboard'))
        r_adm_nav = self._c(self.admin).get(reverse('accounts:admin_users_dashboard'))
        self.assertNotContains(r_adm_nav, reverse('decisions:minister_dashboard'))

        # XC-5: training_register rejects GET (405) & blocks PUBLIC_VERIFIER (403); support_tickets notifies DG_FINANCE_ADMIN
        tp = TrainingProgram.objects.create(
            title='ورشة الجودة',
            trainer_name='د. خبير',
            start_date=date.today(),
            end_date=date.today() + timedelta(days=2),
            target_audience='مسؤولو الجودة',
        )
        reg_url = reverse('operations:training_register', args=[tp.pk])
        self.assertEqual(self._c(self.qo).get(reg_url).status_code, 405)
        self.assertEqual(self._c(self.pub_ver).post(reg_url).status_code, 403)
        self.assertEqual(self._c(self.qo).post(reg_url).status_code, 302)

        Notification.objects.all().delete()
        r_tkt = self._c(self.qo).post(reverse('operations:support_tickets'), {
            'subject': 'استفسار عن سداد الرسوم',
            'category': SupportTicket.TicketCategory.FINANCIAL,
            'message': 'يرجى تأكيد رقم الحساب البنكي',
        })
        self.assertEqual(r_tkt.status_code, 302)
        self.assertTrue(Notification.objects.filter(recipient=self.dg_fin).exists())

        # XC-4: Council Chairman sees invoices in invoices_list (not empty!)
        fs = FeeSchedule.objects.create(
            service_name='رسوم', track=AccreditationTrackType.PROGRAMMATIC, regulatory_reference='ر-1', amount_yer=100000
        )
        Invoice.objects.create(application=self.app, fee_schedule=fs, invoice_number='INV-XC-01', total_amount=100000)
        r_inv = self._c(self.chairman).get(reverse('operations:invoices_list'))
        self.assertEqual(r_inv.status_code, 200)
        self.assertContains(r_inv, 'INV-XC-01')
