from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SelfStudyReport,
    FinalExternalEvaluationReport,
)
from apps.operations.models import FeeSchedule, Invoice
from apps.decisions.models import (
    CouncilEvaluationDossier,
    CouncilMeeting,
    CouncilBallot,
    AccreditationDecision,
    AccreditationCertificate,
)


class Phase3StrictCouncilDecisionCycleTests(TestCase):
    def setUp(self):
        self.client = Client()

        # University & Application ready at end of Phase 2 (FINAL_REPORT_READY)
        self.uni = Institution.objects.create(
            name='جامعة تعز الحكومية',
            code='TU-P3',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='تعز',
            decree_number='DEC-TU-1993',
        )
        self.college = College.objects.create(institution=self.uni, name='كلية العلوم الإدارية')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس المحاسبة',
            code='ACC-01',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        self.qo = User.objects.create_user(
            username='qo_p3', password='password123', first_name='مسؤول جودة الإدارة',
            role=User.Roles.COLLEGE_QUALITY_OFFICER, institution=self.uni, college=self.college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean = User.objects.create_user(
            username='dean_p3', password='password123', first_name='عميد كلية الإدارة',
            role=User.Roles.COLLEGE_DEAN, institution=self.uni, college=self.college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pres = User.objects.create_user(
            username='pres_p3', password='password123', first_name='رئيس جامعة تعز',
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=self.uni,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.college.dean_user = self.dean
        self.college.quality_officer_user = self.qo
        self.college.save()

        # CAQA Leadership & Board
        self.dg_acc = User.objects.create_user(
            username='dg_acc_p3', password='password123', first_name='مدير عام الاعتماد',
            role=User.Roles.DG_ACCREDITATION, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dg_eval = User.objects.create_user(
            username='dg_eval_p3', password='password123', first_name='مدير عام التقييم',
            role=User.Roles.DG_EVALUATION, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.secgen = User.objects.create_user(
            username='secgen_p3', password='password123', first_name='أمين عام المجلس',
            role=User.Roles.COUNCIL_SECRETARY_GENERAL, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='chairman_p3', password='password123', first_name='رئيس مجلس الاعتماد',
            role=User.Roles.COUNCIL_CHAIRMAN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm1 = User.objects.create_user(
            username='bm1_p3', password='password123', first_name='د. عضو مجلس 1',
            role=User.Roles.BOARD_MEMBER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm2 = User.objects.create_user(
            username='bm2_p3', password='password123', first_name='د. عضو مجلس 2',
            role=User.Roles.BOARD_MEMBER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm3 = User.objects.create_user(
            username='bm3_p3', password='password123', first_name='د. نائب رئيس المجلس',
            role=User.Roles.COUNCIL_VICE_CHAIRMAN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.bm_uninvited = User.objects.create_user(
            username='bm_out_p3', password='password123', first_name='عضو غير مدعو',
            role=User.Roles.BOARD_MEMBER, approval_status=User.ApprovalStatus.APPROVED,
        )

        # Application + SSR + Paid Invoice + Final External Report
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-PROG-2026-3001',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni,
            college=self.college,
            program=self.program,
            applicant_user=self.qo,
            status=ApplicationStatus.FINAL_REPORT_READY,
            dean_endorsed=True,
            dean_endorsed_by=self.dean,
            president_endorsed=True,
            president_endorsed_by=self.pres,
            finance_cost_determined=True,
            cost_amount=Decimal('1400000.00'),
            cost_currency='YER',
        )
        self.ssr = SelfStudyReport.objects.create(
            application=self.app,
            executive_summary='التقييم الذاتي المحدث والنهائي للجامعة',
            internal_committee_names='لجنة الجودة',
            is_locked=True,
        )
        self.fee = FeeSchedule.objects.create(
            service_name='رسوم اعتماد برامجي',
            track=AccreditationTrackType.PROGRAMMATIC,
            regulatory_reference='اللائحة المالية',
            amount_yer=Decimal('1400000.00'),
        )
        self.invoice = Invoice.objects.create(
            invoice_number='INV-2026-3001',
            application=self.app,
            fee_schedule=self.fee,
            total_amount=Decimal('1400000.00'),
            payment_reference='REC-TAIZ-999',
            status=Invoice.PaymentStatus.PAID,
        )
        self.final_report = FinalExternalEvaluationReport.objects.create(
            application=self.app,
            cover_title='التقرير النهائي للتقييم الخارجي لبرنامج المحاسبة',
            academic_year='2025/2026',
            executive_summary='خلاصة التقييم الخارجي النهائي الشامل',
            team_composition_and_expertise='فريق المحكمين الخارجيين',
            evaluation_methodology='منهجية المراجعة الميدانية والمكتبية',
            standards_evaluation_results='استيفاء مرتفع لكافة المعايير',
            evidence_analysis='تم تدقيق الشواهد بالكامل',
            key_strengths='جودة المناهج والكادر',
            deficiencies_and_gaps='نواقص طفيفة',
            actionable_recommendations='تعزيز التدريب الميداني',
            technical_opinion='يوصي الفريق بمنح الاعتماد الكامل',
            final_recommendation=FinalExternalEvaluationReport.RecommendationType.FULL_ACCREDITATION,
            workflow_stage=FinalExternalEvaluationReport.WorkflowStep.SUBMITTED_TO_DG,
        )

    def _clear_notifs(self):
        Notification.objects.all().delete()

    def _notif_usernames(self):
        return set(Notification.objects.values_list('recipient__username', flat=True))

    def test_complete_phase3_council_governance_cycle_and_strict_rbac(self):
        # ======================================================================
        # STEP 3.1: DG_EVALUATION ONLY sends Final External Report -> SECGEN ONLY
        # ======================================================================
        for unauth in [self.dg_acc, self.secgen, self.chairman, self.bm1, self.pres]:
            self.client.force_login(unauth)
            self.assertEqual(
                self.client.post(reverse('decisions:phase3_dg_eval_send_secgen', args=[self.app.pk])).status_code,
                403, f"{unauth.username} must not send final report as DG_EVALUATION"
            )

        self._clear_notifs()
        self.client.force_login(self.dg_eval)
        r = self.client.post(reverse('decisions:phase3_dg_eval_send_secgen', args=[self.app.pk]), {
            'dg_eval_notes': 'نرفع التقرير النهائي للتقييم الخارجي للأمين العام',
        })
        self.assertEqual(r.status_code, 302)
        dossier = CouncilEvaluationDossier.objects.get(application=self.app)
        self.assertTrue(dossier.dg_eval_sent)
        self.assertFalse(dossier.dg_acc_sent)
        self.assertEqual(self._notif_usernames(), {'secgen_p3'})

        # Verify Secretary General CANNOT compile before DG Accreditation also sends their reports!
        self.client.force_login(self.secgen)
        self.client.post(reverse('decisions:phase3_secgen_compile_dossier', args=[self.app.pk]), {'secgen_executive_memo': 'مبكر'})
        dossier.refresh_from_db()
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.COLLECTING_REPORTS)

        # ======================================================================
        # STEP 3.2: DG_ACCREDITATION ONLY sends App Report + SSR & Evidences -> SECGEN (2 SEPARATE NOTIFS)
        # ======================================================================
        for unauth in [self.dg_eval, self.secgen, self.chairman, self.bm1]:
            self.client.force_login(unauth)
            self.assertEqual(
                self.client.post(reverse('decisions:phase3_dg_acc_send_secgen', args=[self.app.pk])).status_code,
                403
            )

        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        r = self.client.post(reverse('decisions:phase3_dg_acc_send_secgen', args=[self.app.pk]), {
            'dg_acc_notes': 'مرفق تقرير الطلب بالتوقيعات والتكلفة والتقييم الذاتي والشواهد',
        })
        self.assertEqual(r.status_code, 302)
        dossier.refresh_from_db()
        self.assertTrue(dossier.dg_acc_sent)
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION)
        self.assertEqual(self._notif_usernames(), {'secgen_p3'})
        sg_notifs = list(Notification.objects.filter(recipient=self.secgen))
        self.assertEqual(len(sg_notifs), 2)
        sg_urls = {n.url for n in sg_notifs}
        self.assertIn(f"/accreditation/{self.app.pk}/report/", sg_urls)
        self.assertIn(f"/accreditation/{self.app.pk}/self-study/report/", sg_urls)

        # ======================================================================
        # STEP 3.3: COUNCIL_SECRETARY_GENERAL ONLY compiles Dossier (+ Financial Clearance) -> CHAIRMAN ONLY
        # ======================================================================
        for unauth in [self.dg_acc, self.dg_eval, self.chairman, self.bm1]:
            self.client.force_login(unauth)
            self.assertEqual(
                self.client.post(reverse('decisions:phase3_secgen_compile_dossier', args=[self.app.pk])).status_code,
                403
            )

        self._clear_notifs()
        self.client.force_login(self.secgen)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 200)
        r = self.client.post(reverse('decisions:phase3_secgen_compile_dossier', args=[self.app.pk]), {
            'secgen_executive_memo': 'ملف التقييم الجامع المكتمل مع الإخلاء المالي جاهز للعرض على المجلس',
        })
        self.assertEqual(r.status_code, 302)
        dossier.refresh_from_db()
        self.app.refresh_from_db()
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN)
        self.assertEqual(self.app.status, ApplicationStatus.IN_COUNCIL_REVIEW)
        self.assertIn('INV-2026-3001', dossier.financial_clearance_summary)
        self.assertEqual(self._notif_usernames(), {'chairman_p3'})

        # ======================================================================
        # STEP 3.4: COUNCIL_CHAIRMAN ONLY creates Session & embeds Dossier (+ extra voting report)
        # ======================================================================
        for unauth in [self.secgen, self.bm1, self.dg_acc, self.dg_eval]:
            self.client.force_login(unauth)
            self.assertEqual(self.client.get(reverse('decisions:phase3_meeting_create')).status_code, 403)

        self.client.force_login(self.chairman)
        self.assertEqual(self.client.get(reverse('portal:council_dashboard')).status_code, 200)
        r_m = self.client.post(reverse('decisions:phase3_meeting_create'), {
            'meeting_number': 'جلسة-2026-09',
            'meeting_type': CouncilMeeting.MeetingType.ORDINARY,
            'meeting_date': '2026-12-20',
            'location': 'قاعة مجلس الاعتماد الرئيسية',
            'quorum_required': '3',
            'meeting_agenda': 'مناقشة ملف التقييم الجامع لجامعة تعز واعتماد اللائحة التنفيذية',
            'dossier_ids': [dossier.pk],
            'extra_item_title': 'تقرير لجنة التعديلات اللائحية (يحتاج تصويت)',
            'extra_item_description': 'تقرير إضافي مدرج في نفس الجلسة للتصويت',
        })
        self.assertEqual(r_m.status_code, 302)
        meeting = CouncilMeeting.objects.latest('id')
        dossier.refresh_from_db()
        self.assertEqual(dossier.docketed_meeting_id, meeting.id)
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING)
        # Meeting preserved BOTH the comprehensive dossier AND the extra voting report
        self.assertEqual(meeting.agenda_items.count(), 2)
        self.assertEqual(meeting.attachments.count(), 1)

        # ======================================================================
        # STEP 3.5: COUNCIL_CHAIRMAN ONLY invites selected Board Members (bm1, bm2, bm3)
        # ======================================================================
        self.client.force_login(self.secgen)
        self.assertEqual(
            self.client.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {'member_ids': [self.bm1.pk]}).status_code,
            403
        )

        self._clear_notifs()
        self.client.force_login(self.chairman)
        r_inv = self.client.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {
            'member_ids': [self.bm1.pk, self.bm2.pk, self.bm3.pk],
        })
        self.assertEqual(r_inv.status_code, 302)
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.INVITATIONS_SENT)
        # EXCLUSIVELY notified invited members ONLY (NOT bm_uninvited)
        self.assertEqual(self._notif_usernames(), {'bm1_p3', 'bm2_p3', 'bm3_p3'})

        # Uninvited Board Member CANNOT view meeting or docketed dossier!
        self.client.force_login(self.bm_uninvited)
        self.assertEqual(self.client.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk])).status_code, 403)

        # ======================================================================
        # STEP 3.6 & 3.7: Invited Members review Dossier & accept until Quorum -> Chairman starts Session
        # ======================================================================
        # First 1 member accepts -> Chairman (auto-enrolled=1) + bm1 (1) = 2/3, Quorum NOT met yet!
        self._clear_notifs()
        self.client.force_login(self.bm1)
        self.assertEqual(self.client.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 200)
        r_acc = self.client.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        self.assertEqual(r_acc.status_code, 302)
        # EXCLUSIVELY notifies Chairman ONLY!
        self.assertEqual(self._notif_usernames(), {'chairman_p3'})

        # Chairman CANNOT start session yet because quorum is 2/3!
        self.client.force_login(self.chairman)
        self.client.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.INVITATIONS_SENT)

        # 2nd & 3rd members accept -> Quorum (3/3 and 4/3) reached!
        for bm in [self.bm2, self.bm3]:
            self._clear_notifs()
            self.client.force_login(bm)
            self.assertEqual(self.client.get(reverse('decisions:phase3_meeting_room', args=[meeting.pk])).status_code, 200)
            self.assertEqual(self.client.get(reverse('decisions:phase3_dossier_detail', args=[self.app.pk])).status_code, 200)
            r_acc = self.client.post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
            self.assertEqual(r_acc.status_code, 302)
            self.assertEqual(self._notif_usernames(), {'chairman_p3'})
        self.assertTrue(meeting.is_quorum_met())

        # Non-Chairman CANNOT start session
        self.client.force_login(self.bm1)
        self.assertEqual(self.client.post(reverse('decisions:phase3_start_session', args=[meeting.pk])).status_code, 403)

        # Chairman starts session -> notifies invited Board Members ONLY & opens Ballots!
        self._clear_notifs()
        self.client.force_login(self.chairman)
        r_start = self.client.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))
        self.assertEqual(r_start.status_code, 302)
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.IN_SESSION)
        self.assertEqual(self._notif_usernames(), {'bm1_p3', 'bm2_p3', 'bm3_p3'})
        app_ballot = CouncilBallot.objects.get(meeting=meeting, application=self.app)
        self.assertEqual(app_ballot.status, CouncilBallot.BallotStatus.OPEN)

        # ======================================================================
        # STEP 3.8: Invited Members vote -> Chairman ends session & tallies votes
        # ======================================================================
        # Uninvited member CANNOT vote!
        self.client.force_login(self.bm_uninvited)
        self.assertEqual(
            self.client.post(reverse('decisions:phase3_cast_vote', args=[app_ballot.pk]), {'vote_choice': 'FULL'}).status_code,
            403
        )

        # Invited members cast votes: 2 FULL + 1 CONDITIONAL
        for bm, choice in [(self.bm1, 'FULL'), (self.bm2, 'FULL'), (self.bm3, 'CONDITIONAL')]:
            self.client.force_login(bm)
            r_v = self.client.post(reverse('decisions:phase3_cast_vote', args=[app_ballot.pk]), {'vote_choice': choice})
            self.assertEqual(r_v.status_code, 302)

        # Non-Chairman CANNOT end session
        self.client.force_login(self.bm1)
        self.assertEqual(self.client.post(reverse('decisions:phase3_end_session', args=[meeting.pk])).status_code, 403)

        # Chairman ends session & tallies votes
        self.client.force_login(self.chairman)
        r_end = self.client.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))
        self.assertEqual(r_end.status_code, 302)
        meeting.refresh_from_db()
        app_ballot.refresh_from_db()
        self.assertEqual(meeting.status, CouncilMeeting.MeetingStatus.COMPLETED)
        self.assertEqual(app_ballot.status, CouncilBallot.BallotStatus.CLOSED)
        self.assertEqual(app_ballot.votes_full_count, 2)
        self.assertEqual(app_ballot.votes_conditional_count, 1)
        self.assertEqual(app_ballot.votes_approve_count, 3)

        # ======================================================================
        # STEP 3.9: COUNCIL_CHAIRMAN ONLY issues Final Accreditation Decision
        # ======================================================================
        for unauth in [self.secgen, self.bm1, self.dg_eval, self.dg_acc]:
            self.client.force_login(unauth)
            self.assertEqual(
                self.client.post(reverse('decisions:phase3_issue_decision', args=[self.app.pk]), {
                    'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                }).status_code,
                403
            )

        self._clear_notifs()
        self.client.force_login(self.chairman)
        r_dec = self.client.post(reverse('decisions:phase3_issue_decision', args=[self.app.pk]), {
            'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            'decree_number': 'قرار-مجلس-2026-88',
            'validity_years': '5',
            'legal_justifications': 'بناءً على ملف التقييم الجامع وموافقة أغلبية أعضاء المجلس في الجلسة',
        })
        self.assertEqual(r_dec.status_code, 302)
        self.app.refresh_from_db()
        dossier.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.FULL_ACCREDITATION)
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.DECIDED)
        decision = AccreditationDecision.objects.get(application=self.app)
        self.assertEqual(decision.decree_number, 'قرار-مجلس-2026-88')
        self.assertEqual(decision.votes_in_favor, 3)
        self.assertTrue(AccreditationCertificate.objects.filter(decision=decision).exists())
        # Official decision notifications delivered to University Trio + General Secretariat (SecGen & DG Accreditation for Execution & Promulgation)
        self.assertEqual(self._notif_usernames(), {'pres_p3', 'dean_p3', 'qo_p3', 'secgen_p3', 'dg_acc_p3'})
