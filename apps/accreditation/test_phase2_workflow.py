from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardCategory, StandardIndicator, RubricEvaluationLevel
from apps.accreditation.models import (
    AccreditationApplication,
    ApplicationStatus,
    SelfStudyReport,
    SelfStudyIndicatorResponse,
    EvidenceDocument,
    DeskReviewEvaluation,
    ReviewerTaskAssignment,
    FinalExternalEvaluationReport,
)
from apps.operations.models import FeeSchedule, Invoice


class Phase2StrictEvaluationCycleTests(TestCase):
    def setUp(self):
        self.client = Client()

        # Standards & Indicator
        self.cat = StandardCategory.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            code='STD-P1',
            title='معيار الحوكمة والقيادة',
            order=1,
            is_active=True,
        )
        self.ind = StandardIndicator.objects.create(
            category=self.cat,
            code='P-1.1',
            title='توافر خطة استراتيجية معتمدة للبرنامج',
            order=1,
        )

        # Public Multi-College University
        self.uni = Institution.objects.create(
            name='جامعة صنعاء الحكومية',
            code='SU-P2',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='أمانة العاصمة',
            address='شارع الدائري الغربي',
            decree_number='DEC-SU-1970',
        )
        self.college = College.objects.create(institution=self.uni, name='كلية الهندسة')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس هندسة البرمجيات',
            code='SE-01',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        # University Stakeholders
        self.qo = User.objects.create_user(
            username='qo_p2', password='password123', first_name='مسؤول جودة الهندسة',
            role=User.Roles.COLLEGE_QUALITY_OFFICER, institution=self.uni, college=self.college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean = User.objects.create_user(
            username='dean_p2', password='password123', first_name='عميد كلية الهندسة',
            role=User.Roles.COLLEGE_DEAN, institution=self.uni, college=self.college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pres = User.objects.create_user(
            username='pres_p2', password='password123', first_name='رئيس جامعة صنعاء',
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=self.uni,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.college.dean_user = self.dean
        self.college.quality_officer_user = self.qo
        self.college.save()

        # CAQA Stakeholders
        self.dg_acc = User.objects.create_user(
            username='dg_acc_p2', password='password123', first_name='مدير عام الاعتماد',
            role=User.Roles.DG_ACCREDITATION, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dg_fin = User.objects.create_user(
            username='dg_fin_p2', password='password123', first_name='مدير عام الشؤون المالية',
            role=User.Roles.DG_FINANCE_ADMIN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.sec = User.objects.create_user(
            username='sec_p2', password='password123', first_name='سكرتيرة الأمانة',
            role=User.Roles.COUNCIL_SECRETARY, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dg_eval = User.objects.create_user(
            username='dg_eval_p2', password='password123', first_name='مدير عام التقييم والمراجعة',
            role=User.Roles.DG_EVALUATION, approval_status=User.ApprovalStatus.APPROVED,
        )

        # External Reviewers
        self.chair = User.objects.create_user(
            username='chair_p2', password='password123', first_name='أ.د. رئيس فريق المحكمين',
            specialization='هندسة برمجيات', phone='777111222',
            role=User.Roles.EXTERNAL_REVIEWER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.member1 = User.objects.create_user(
            username='mem1_p2', password='password123', first_name='د. خالد المحكم الأول',
            specialization='جودة أكاديمية', phone='777333444',
            role=User.Roles.EXTERNAL_REVIEWER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.member2 = User.objects.create_user(
            username='mem2_p2', password='password123', first_name='د. سارة المحكمة الثانية',
            specialization='مختبرات وبنية تحتية', phone='777555666',
            role=User.Roles.EXTERNAL_REVIEWER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.outsider_rev = User.objects.create_user(
            username='outsider_rev_p2', password='password123', first_name='محكم غير مكلف',
            role=User.Roles.EXTERNAL_REVIEWER, approval_status=User.ApprovalStatus.APPROVED,
        )

        # Application entering Phase 2 (after Phase 1 approval + cost determination)
        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-PROG-2026-9001',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.uni,
            college=self.college,
            program=self.program,
            applicant_user=self.qo,
            status=ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
            dean_endorsed=True,
            dean_endorsed_by=self.dean,
            president_endorsed=True,
            president_endorsed_by=self.pres,
            finance_cost_determined=True,
            cost_amount=Decimal('1200000.00'),
            cost_currency='YER',
        )
        self.ssr = SelfStudyReport.objects.create(
            application=self.app,
            executive_summary='مسودة أولية',
            internal_committee_names='لجنة الجودة',
            is_locked=False,
        )
        self.fee = FeeSchedule.objects.create(
            service_name='رسوم اعتماد برامجي',
            track=AccreditationTrackType.PROGRAMMATIC,
            regulatory_reference='اللائحة المالية',
            amount_yer=Decimal('1200000.00'),
        )
        self.invoice = Invoice.objects.create(
            invoice_number='INV-2026-9001',
            application=self.app,
            fee_schedule=self.fee,
            total_amount=Decimal('1200000.00'),
            status=Invoice.PaymentStatus.UNPAID,
        )

    def _clear_notifs(self):
        Notification.objects.all().delete()

    def _notif_usernames(self):
        return set(Notification.objects.values_list('recipient__username', flat=True))

    def test_complete_phase2_evaluation_cycle_and_strict_rbac(self):
        # ======================================================================
        # STEP 2.1: University President ONLY pays fees -> notifies DG_FINANCE ONLY
        # ======================================================================
        for unauth in [self.qo, self.dean, self.dg_acc, self.dg_fin, self.sec, self.dg_eval]:
            self.client.force_login(unauth)
            r = self.client.post(reverse('operations:invoice_detail', args=[self.invoice.pk]), {
                'upload_proof': '1', 'payment_reference': 'REF-UNAUTH',
            })
            self.assertEqual(r.status_code, 403, f"{unauth.username} must not pay fees")

        self._clear_notifs()
        self.client.force_login(self.pres)
        r = self.client.post(reverse('operations:invoice_detail', args=[self.invoice.pk]), {
            'upload_proof': '1', 'payment_reference': 'BANK-REC-2026-77',
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'dg_fin_p2'})

        # Non-Finance cannot confirm payment
        self.client.force_login(self.dg_acc)
        self.assertEqual(
            self.client.post(reverse('operations:invoice_detail', args=[self.invoice.pk]), {'confirm_payment': '1'}).status_code,
            403
        )
        # DG Finance confirms payment
        self._clear_notifs()
        self.client.force_login(self.dg_fin)
        r = self.client.post(reverse('operations:invoice_detail', args=[self.invoice.pk]), {'confirm_payment': '1'})
        self.assertEqual(r.status_code, 302)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.PaymentStatus.PAID)

        # ======================================================================
        # STEP 2.2: Quality Officer ONLY fills Self-Study + Evidences -> notifies DG_ACCREDITATION + COUNCIL_SECRETARY ONLY
        # ======================================================================
        for unauth in [self.pres, self.dean, self.sec, self.dg_acc, self.dg_eval, self.chair]:
            self.client.force_login(unauth)
            self.assertEqual(
                self.client.post(reverse('accreditation:self_study_edit', args=[self.app.pk]), {'executive_summary': 'x'}).status_code,
                403, f"{unauth.username} must not edit SSR"
            )
            self.assertEqual(
                self.client.post(reverse('accreditation:evidence_manage', args=[self.app.pk]), {'indicator': self.ind.pk, 'code': 'EV1', 'title': 'T'}).status_code,
                403, f"{unauth.username} must not upload evidence"
            )

        self._clear_notifs()
        self.client.force_login(self.qo)
        # Upload evidence & save indicator response
        r_ev = self.client.post(reverse('accreditation:evidence_manage', args=[self.app.pk]), {
            'indicator': self.ind.pk, 'code': 'EV-1.1', 'title': 'وثيقة الخطة الاستراتيجية',
        })
        self.assertEqual(r_ev.status_code, 302)
        self.assertEqual(EvidenceDocument.objects.filter(application=self.app).count(), 1)
        SelfStudyIndicatorResponse.objects.create(
            report=self.ssr, indicator=self.ind,
            compliance_level=SelfStudyIndicatorResponse.ComplianceLevel.MET,
            justification='الخطة الاستراتيجية معتمدة ومنفذة بالكامل',
        )
        # Submit SSR officially
        r_ssr = self.client.post(reverse('accreditation:self_study_edit', args=[self.app.pk]), {
            'executive_summary': 'ملخص الدراسة الذاتية المكتملة',
            'internal_committee_names': 'لجنة الجودة بكلية الهندسة',
            'submit_ssr_officially': '1',
        })
        self.assertEqual(r_ssr.status_code, 302)
        self.app.refresh_from_db()
        self.ssr.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.SELF_EVALUATION_SUBMITTED)
        self.assertTrue(self.ssr.is_locked)
        # EXCLUSIVELY DG_ACCREDITATION + COUNCIL_SECRETARY ONLY
        self.assertEqual(self._notif_usernames(), {'dg_acc_p2', 'sec_p2'})

        # ======================================================================
        # STEP 2.3: Secretariat (COUNCIL_SECRETARY) ONLY conducts Desk Review -> notifies DG_ACCREDITATION ONLY
        # ======================================================================
        for unauth in [self.dg_acc, self.dg_eval, self.pres, self.qo]:
            self.client.force_login(unauth)
            self.assertEqual(self.client.get(reverse('accreditation:desk_review_process', args=[self.app.pk])).status_code, 403)

        self._clear_notifs()
        self.client.force_login(self.sec)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        r_desk = self.client.post(reverse('accreditation:desk_review_process', args=[self.app.pk]), {
            'decision': DeskReviewEvaluation.DeskDecision.ACCEPTED,
            'completeness_percentage': 95,
            'formal_criteria_met': 'on',
            'technical_remarks': 'الملف والشواهد مستوفاة مكتبياً',
        })
        self.assertEqual(r_desk.status_code, 302)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.DESK_ACCEPTED)
        self.assertEqual(self._notif_usernames(), {'dg_acc_p2'})

        # ======================================================================
        # STEP 2.4: DG_ACCREDITATION ONLY refers App Report + SSR & Evidences -> DG_EVALUATION (2 SEPARATE NOTIFS)
        # ======================================================================
        for unauth in [self.sec, self.dg_eval, self.dg_fin, self.pres]:
            self.client.force_login(unauth)
            self.assertEqual(self.client.post(reverse('accreditation:dg_refer_to_evaluation', args=[self.app.pk])).status_code, 403)

        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        r_ref = self.client.post(reverse('accreditation:dg_refer_to_evaluation', args=[self.app.pk]), {
            'dg_evaluation_referral_notes': 'أطلعنا على التقييم الذاتي والشواهد، يُحال للتقييم الخارجي',
        })
        self.assertEqual(r_ref.status_code, 302)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.REFERRED_TO_EVALUATION)
        # Verify EXACTLY 2 SEPARATE notifications sent EXCLUSIVELY to DG_EVALUATION
        self.assertEqual(self._notif_usernames(), {'dg_eval_p2'})
        dg_eval_notifs = list(Notification.objects.filter(recipient=self.dg_eval))
        self.assertEqual(len(dg_eval_notifs), 2)
        notif_urls = {n.url for n in dg_eval_notifs}
        self.assertIn(f"/accreditation/{self.app.pk}/report/", notif_urls)
        self.assertIn(f"/accreditation/{self.app.pk}/self-study/report/", notif_urls)

        # ======================================================================
        # STEP 2.5: DG_EVALUATION ONLY selects Chairperson & Team Members
        # ======================================================================
        for unauth in [self.dg_acc, self.sec, self.pres, self.chair]:
            self.client.force_login(unauth)
            self.assertEqual(self.client.get(reverse('accreditation:assign_review_team', args=[self.app.pk])).status_code, 403)

        self._clear_notifs()
        self.client.force_login(self.dg_eval)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        r_team = self.client.post(reverse('accreditation:assign_review_team', args=[self.app.pk]), {
            'decree_number': 'قرار تشكيل فريق 2026/55',
            'chairperson': self.chair.pk,
            'member_ids': [self.member1.pk, self.member2.pk],
        })
        self.assertEqual(r_team.status_code, 302)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.PANEL_ASSIGNED)
        # Verify notifications sent EXCLUSIVELY to Chairperson + Member 1 + Member 2
        self.assertEqual(self._notif_usernames(), {'chair_p2', 'mem1_p2', 'mem2_p2'})
        # Verify Chairperson's notification includes institution, location, AND Member 1 & Member 2 names!
        chair_notif = Notification.objects.get(recipient=self.chair)
        self.assertIn('جامعة صنعاء الحكومية', chair_notif.message)
        self.assertIn('أمانة العاصمة', chair_notif.message)
        self.assertIn('د. خالد المحكم الأول', chair_notif.message)
        self.assertIn('د. سارة المحكمة الثانية', chair_notif.message)

        # Reviewers CANNOT view SSR or Rubrics BEFORE COI and BEFORE Visit Plan dispatch
        self.client.force_login(self.chair)
        self.assertEqual(self.client.get(reverse('accreditation:self_study_report_view', args=[self.app.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('accreditation:external_rubrics_evaluation', args=[self.app.pk])).status_code, 403)

        # ======================================================================
        # STEP 2.6: Assigned Chairperson & Members ONLY sign COI -> notifies DG_EVALUATION ONLY
        # ======================================================================
        self.client.force_login(self.outsider_rev)
        self.assertEqual(self.client.get(reverse('accreditation:coi_declare', args=[self.app.pk])).status_code, 403)

        for rev in [self.chair, self.member1, self.member2]:
            self._clear_notifs()
            self.client.force_login(rev)
            r_coi = self.client.post(reverse('accreditation:coi_declare', args=[self.app.pk]), {})
            self.assertEqual(r_coi.status_code, 302)
            # EXCLUSIVELY notifies DG_EVALUATION ONLY
            self.assertEqual(self._notif_usernames(), {'dg_eval_p2'})

        # Even AFTER COI, reviewers STILL cannot access SSR/Rubrics until DG Evaluation dispatches Visit Plan + Dossier!
        self.client.force_login(self.chair)
        self.assertEqual(self.client.get(reverse('accreditation:self_study_report_view', args=[self.app.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('accreditation:external_rubrics_evaluation', args=[self.app.pk])).status_code, 403)

        # ======================================================================
        # STEP 2.7: DG_EVALUATION ONLY creates Visit Plan & dispatches Plan + SSR/Evidences to Team
        # ======================================================================
        for unauth in [self.dg_acc, self.sec, self.chair]:
            self.client.force_login(unauth)
            self.assertEqual(self.client.post(reverse('accreditation:dg_dispatch_visit_plan', args=[self.app.pk])).status_code, 403)

        self._clear_notifs()
        self.client.force_login(self.dg_eval)
        r_disp = self.client.post(reverse('accreditation:dg_dispatch_visit_plan', args=[self.app.pk]), {
            'start_date': '2026-12-10',
            'end_date': '2026-12-13',
            'visit_location': 'جامعة صنعاء - كلية الهندسة',
            'agenda_details': 'خطة الزيارة الميدانية الكاملة لـ 4 أيام',
        })
        self.assertEqual(r_disp.status_code, 302)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.SITE_VISIT_SCHEDULED)
        self.assertTrue(self.app.review_team.dossier_dispatched_to_team)
        # EXCLUSIVELY notifies Chairperson + Member 1 + Member 2
        self.assertEqual(self._notif_usernames(), {'chair_p2', 'mem1_p2', 'mem2_p2'})

        # ======================================================================
        # STEP 2.8: Team inspects SSR/Evidences & fills External Rubrics Form (Mismatch: NOT_MET vs MET)
        # ======================================================================
        self.client.force_login(self.chair)
        self.assertEqual(self.client.get(reverse('accreditation:self_study_report_view', args=[self.app.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:external_rubrics_evaluation', args=[self.app.pk])).status_code, 200)
        r_rub = self.client.post(reverse('accreditation:external_rubrics_evaluation', args=[self.app.pk]), {
            f'score_{self.ind.pk}': RubricEvaluationLevel.NOT_MET,
            f'weaknesses_{self.ind.pk}': 'الخطة الاستراتيجية غير محدثة',
        })
        self.assertEqual(r_rub.status_code, 302)

        # ======================================================================
        # STEP 2.9: Chairperson ONLY submits Preliminary Comparison Report (-> DG_EVAL) & Discrepancy Note (-> University)
        # ======================================================================
        # Regular team member CANNOT submit preliminary report or send discrepancy note
        self.client.force_login(self.member1)
        self.assertEqual(self.client.get(reverse('accreditation:preliminary_comparison_report', args=[self.app.pk])).status_code, 403)

        self._clear_notifs()
        self.client.force_login(self.chair)
        self.assertEqual(self.client.get(reverse('accreditation:preliminary_comparison_report', args=[self.app.pk])).status_code, 200)
        # (a) Submit Preliminary Analytical Report -> notifies DG_EVALUATION ONLY
        r_pre = self.client.post(reverse('accreditation:preliminary_comparison_report', args=[self.app.pk]), {
            'action': 'submit_preliminary_report',
            'desk_findings': 'يوجد عدم تطابق في مؤشر P-1.1 بين التقييم الذاتي والخارجي',
        })
        self.assertEqual(r_pre.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'dg_eval_p2'})

        # (b) Send Discrepancy Note to University -> unlocks SSR & notifies University Trio
        self._clear_notifs()
        r_note = self.client.post(reverse('accreditation:preliminary_comparison_report', args=[self.app.pk]), {
            'action': 'send_discrepancy_note',
            'note_subject': 'عدم تطابق المؤشر P-1.1',
            'note_details': 'يرجى مراجعة وتحديث التقييم الذاتي للمؤشر P-1.1 إذا رغبتم بذلك',
        })
        self.assertEqual(r_note.status_code, 302)
        self.ssr.refresh_from_db()
        self.assertFalse(self.ssr.is_locked)  # Unlocked for optional modification!
        self.assertEqual(self._notif_usernames(), {'pres_p2', 'dean_p2', 'qo_p2'})

        # Quality Officer modifies & re-submits SSR -> notifies Chairperson
        self._clear_notifs()
        self.client.force_login(self.qo)
        r_mod = self.client.post(reverse('accreditation:self_study_edit', args=[self.app.pk]), {
            'executive_summary': 'تم تعديل التقييم الذاتي بناءً على ملاحظة المقيم الخارجي',
            'submit_ssr_officially': '1',
        })
        self.assertEqual(r_mod.status_code, 302)
        self.ssr.refresh_from_db()
        self.assertTrue(self.ssr.is_locked)
        self.assertEqual(self._notif_usernames(), {'chair_p2'})

        # ======================================================================
        # STEP 2.10: Chairperson assigns tasks to Team Members -> Members complete & submit back to Chairperson
        # ======================================================================
        # Member CANNOT assign tasks
        self.client.force_login(self.member1)
        self.assertEqual(
            self.client.post(reverse('accreditation:team_tasks_manage', args=[self.app.pk]), {
                'assigned_to': self.member2.pk, 'title': 'T', 'instructions': 'I',
            }).status_code,
            403
        )

        # Chairperson assigns Task 1 -> Member 1 ONLY
        self._clear_notifs()
        self.client.force_login(self.chair)
        r_t1 = self.client.post(reverse('accreditation:team_tasks_manage', args=[self.app.pk]), {
            'assigned_to': self.member1.pk,
            'standard_category': self.cat.pk,
            'title': 'فحص الحوكمة والقيادة',
            'instructions': 'مراجعة محاضر مجالس الكلية والخطة الاستراتيجية',
        })
        self.assertEqual(r_t1.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'mem1_p2'})
        task1 = ReviewerTaskAssignment.objects.get(assigned_to=self.member1)

        # Chairperson assigns Task 2 -> Member 2 ONLY
        self._clear_notifs()
        r_t2 = self.client.post(reverse('accreditation:team_tasks_manage', args=[self.app.pk]), {
            'assigned_to': self.member2.pk,
            'title': 'فحص المختبرات والبنية التحتية',
            'instructions': 'معاينة معامل الحاسوب والشبكات وتوثيق التقرير',
        })
        self.assertEqual(r_t2.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'mem2_p2'})
        task2 = ReviewerTaskAssignment.objects.get(assigned_to=self.member2)

        # Member 2 CANNOT submit Member 1's task!
        self.client.force_login(self.member2)
        self.assertEqual(
            self.client.post(reverse('accreditation:team_task_submit', args=[task1.pk]), {'member_report_content': 'hack'}).status_code,
            403
        )

        # Member 1 submits Task 1 -> notifies Chairperson ONLY
        self._clear_notifs()
        self.client.force_login(self.member1)
        self.assertEqual(self.client.get(reverse('accreditation:team_tasks_manage', args=[self.app.pk])).status_code, 200)
        r_s1 = self.client.post(reverse('accreditation:team_task_submit', args=[task1.pk]), {
            'member_report_content': 'تقرير الحوكمة: محاضر المجالس منتظمة والخطة الاستراتيجية محدثة.',
            'member_findings': 'نقطة قوة في التوثيق الإداري',
        })
        self.assertEqual(r_s1.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'chair_p2'})

        # Member 2 submits Task 2 -> notifies Chairperson ONLY
        self._clear_notifs()
        self.client.force_login(self.member2)
        r_s2 = self.client.post(reverse('accreditation:team_task_submit', args=[task2.pk]), {
            'member_report_content': 'تقرير المختبرات: المعامل مجهزة وتغطي احتياجات الطلبة.',
            'member_findings': 'تحديث أجهزة معمل الشبكات مطلوب',
        })
        self.assertEqual(r_s2.status_code, 302)
        self.assertEqual(self._notif_usernames(), {'chair_p2'})

        # ======================================================================
        # STEP 2.11: Chairperson ONLY aggregates Member Reports + Evidences + Rubrics into Final Report -> DG_EVALUATION ONLY
        # ======================================================================
        self.client.force_login(self.member1)
        self.assertEqual(self.client.get(reverse('accreditation:final_external_report_edit', args=[self.app.pk])).status_code, 403)

        self.client.force_login(self.chair)
        self.assertEqual(self.client.get(reverse('accreditation:final_external_report_edit', args=[self.app.pk])).status_code, 200)
        # Auto-aggregate all team reports + evidences + external rubrics
        r_agg = self.client.post(reverse('accreditation:final_external_report_edit', args=[self.app.pk]), {
            'action': 'auto_aggregate',
        })
        self.assertEqual(r_agg.status_code, 302)
        final_rep = FinalExternalEvaluationReport.objects.get(application=self.app)
        self.assertIn('تقرير الحوكمة', final_rep.evidence_analysis)
        self.assertIn('تقرير المختبرات', final_rep.evidence_analysis)
        self.assertIn('P-1.1', final_rep.standards_evaluation_results)
        self.assertIn('EV-1.1', final_rep.evidence_analysis)

        # Submit Final External Evaluation Report -> notifies DG_EVALUATION ONLY
        self._clear_notifs()
        r_fin = self.client.post(reverse('accreditation:final_external_report_edit', args=[self.app.pk]), {
            'action': 'sign_and_submit_to_dg',
            'cover_title': final_rep.cover_title,
            'academic_year': '2025/2026',
            'executive_summary': 'التقرير النهائي المجمع من كافة أعضاء الفريق',
            'team_composition_and_expertise': final_rep.team_composition_and_expertise,
            'evaluation_methodology': final_rep.evaluation_methodology,
            'standards_evaluation_results': final_rep.standards_evaluation_results,
            'evidence_analysis': final_rep.evidence_analysis,
            'key_strengths': 'كفاءة الهيئة التدريسية وتجهيز المعامل',
            'deficiencies_and_gaps': final_rep.deficiencies_and_gaps,
            'actionable_recommendations': 'تحديث معمل الشبكات',
            'technical_opinion': 'يوصي الفريق بمنح الاعتماد الكامل',
            'final_recommendation': FinalExternalEvaluationReport.RecommendationType.FULL_ACCREDITATION,
            'attachments_index': 'كافة التقارير والشواهد والمحاضر',
        })
        self.assertEqual(r_fin.status_code, 302)
        self.app.refresh_from_db()
        task1.refresh_from_db()
        task2.refresh_from_db()
        self.assertEqual(self.app.status, ApplicationStatus.FINAL_REPORT_READY)
        self.assertEqual(task1.status, ReviewerTaskAssignment.TaskStatus.ACCEPTED)
        self.assertEqual(task2.status, ReviewerTaskAssignment.TaskStatus.ACCEPTED)
        # EXCLUSIVELY notifies DG_EVALUATION ONLY!
        self.assertEqual(self._notif_usernames(), {'dg_eval_p2'})
