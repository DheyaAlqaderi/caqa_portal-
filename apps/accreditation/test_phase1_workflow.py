from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.standards.models import AccreditationTrackType
from apps.operations.models import Invoice


class Phase1StrictWorkflowTests(TestCase):
    def setUp(self):
        self.client = Client()

        # 1. Public Multi-College University with 2 colleges
        self.pub_uni = Institution.objects.create(
            name='جامعة صنعاء الحكومية',
            code='SU-TEST',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='أمانة العاصمة',
            decree_number='DEC-SU-1970',
        )
        self.med_college = College.objects.create(
            institution=self.pub_uni,
            name='كلية الطب والعلوم الصحية',
        )
        self.eng_college = College.objects.create(
            institution=self.pub_uni,
            name='كلية الهندسة',
        )
        self.med_program = AcademicProgram.objects.create(
            college=self.med_college,
            name='بكالوريوس الطب والجراحة',
            code='MED-01',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        # 2. Private Single-College University
        self.priv_single_uni = Institution.objects.create(
            name='كلية الأفق التخصصية الخاصة',
            code='OFQ-TEST',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.SINGLE_COLLEGE,
            governorate='صنعاء',
            decree_number='DEC-OFQ-2020',
        )
        self.ofooq_college = College.objects.create(
            institution=self.priv_single_uni,
            name='الكلية التخصصية للعلوم الطبية',
        )
        self.ofooq_program = AcademicProgram.objects.create(
            college=self.ofooq_college,
            name='بكالوريوس الصيدلة السريرية',
            code='PHARM-OFQ-01',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        # 3. Users for Public Multi-College University
        self.qo_med = User.objects.create_user(
            username='qo_med_p1', password='password123', first_name='مسؤول جودة الطب',
            role=User.Roles.COLLEGE_QUALITY_OFFICER, institution=self.pub_uni, college=self.med_college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean_med = User.objects.create_user(
            username='dean_med_p1', password='password123', first_name='عميد كلية الطب',
            role=User.Roles.COLLEGE_DEAN, institution=self.pub_uni, college=self.med_college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean_eng = User.objects.create_user(
            username='dean_eng_p1', password='password123', first_name='عميد كلية الهندسة',
            role=User.Roles.COLLEGE_DEAN, institution=self.pub_uni, college=self.eng_college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pres_su = User.objects.create_user(
            username='pres_su_p1', password='password123', first_name='رئيس جامعة صنعاء',
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=self.pub_uni,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.med_college.dean_user = self.dean_med
        self.med_college.quality_officer_user = self.qo_med
        self.med_college.save()

        # 4. Users for Private Single-College University
        self.qo_ofooq = User.objects.create_user(
            username='qo_ofooq_p1', password='password123', first_name='مسؤول جودة الأفق',
            role=User.Roles.COLLEGE_QUALITY_OFFICER, institution=self.priv_single_uni, college=self.ofooq_college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pres_ofooq = User.objects.create_user(
            username='pres_ofooq_p1', password='password123', first_name='رئيس كلية الأفق',
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=self.priv_single_uni,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        # 5. CAQA Users
        self.dg_acc = User.objects.create_user(
            username='dg_acc_p1', password='password123', first_name='مدير عام الاعتماد',
            role=User.Roles.DG_ACCREDITATION, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dg_fin = User.objects.create_user(
            username='dg_fin_p1', password='password123', first_name='مدير عام الشؤون المالية',
            role=User.Roles.DG_FINANCE_ADMIN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.sec_gen = User.objects.create_user(
            username='sec_gen_p1', password='password123', first_name='الأمين العام',
            role=User.Roles.COUNCIL_SECRETARY_GENERAL, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.board_member = User.objects.create_user(
            username='board_p1', password='password123', first_name='عضو مجلس',
            role=User.Roles.BOARD_MEMBER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.admin_user = User.objects.create_user(
            username='admin_p1', password='password123', first_name='مدير النظام',
            role=User.Roles.ADMIN, is_superuser=True, is_staff=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def _clear_notifs(self):
        Notification.objects.all().delete()

    def _notif_usernames(self):
        return set(Notification.objects.values_list('recipient__username', flat=True))

    def test_public_multi_college_full_approval_cycle_and_strict_rbac(self):
        # 0. Strict RBAC on creation: unauthorized roles CANNOT create applications
        for unauth_user in [self.dean_med, self.pres_su, self.dg_acc, self.dg_fin, self.sec_gen, self.board_member, self.admin_user]:
            self.client.force_login(unauth_user)
            resp = self.client.get(reverse('accreditation:application_create'))
            self.assertEqual(resp.status_code, 403, f"{unauth_user.username} ({unauth_user.role}) must be forbidden from creating app")

        # 1. Step 1: College Quality Officer creates & submits programmatic application
        self._clear_notifs()
        self.client.force_login(self.qo_med)
        resp = self.client.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': self.med_program.pk,
            'academic_year': '2025/2026',
            'notes': 'طلب اعتماد برنامج الطب البشري',
            'submit_official': '1',
        })
        self.assertEqual(resp.status_code, 302)
        app = AccreditationApplication.objects.latest('id')
        self.assertEqual(app.status, ApplicationStatus.PENDING_DEAN_APPROVAL)
        self.assertEqual(app.college_id, self.med_college.id)
        self.assertTrue(app.requires_dean_approval)
        # EXCLUSIVELY notified College Dean of Medicine ONLY
        self.assertEqual(self._notif_usernames(), {'dean_med_p1'})

        # Verify unauthorized users cannot view or act at PENDING_DEAN_APPROVAL
        for unauth_user in [self.dean_eng, self.pres_su, self.dg_acc, self.dg_fin, self.sec_gen, self.board_member]:
            self.client.force_login(unauth_user)
            r_view = self.client.get(reverse('accreditation:application_report', args=[app.pk]))
            self.assertEqual(r_view.status_code, 403, f"{unauth_user.username} should not view report at PENDING_DEAN_APPROVAL")
            r_dean = self.client.post(reverse('accreditation:college_dean_endorse', args=[app.pk]), {'confirm_dean_signature': '1'})
            self.assertEqual(r_dean.status_code, 403, f"{unauth_user.username} must not dean-sign")

        # 2. Step 2: College Dean opens report, signs & forwards to University President
        self._clear_notifs()
        self.client.force_login(self.dean_med)
        self.assertEqual(self.client.get(reverse('portal:college_dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:application_report', args=[app.pk])).status_code, 200)
        resp = self.client.post(reverse('accreditation:college_dean_endorse', args=[app.pk]), {
            'dean_decree_ref': 'مذكرة عميد الطب 101',
            'dean_notes': 'موافق ويُرفع لرئيس الجامعة',
            'confirm_dean_signature': '1',
        })
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertTrue(app.dean_endorsed)
        self.assertEqual(app.dean_endorsed_by, self.dean_med)
        self.assertEqual(app.status, ApplicationStatus.PENDING_PRESIDENT_APPROVAL)
        # EXCLUSIVELY notified University President ONLY
        self.assertEqual(self._notif_usernames(), {'pres_su_p1'})

        # Verify DG Accreditation, Finance, other President, Dean cannot president-sign
        for unauth_user in [self.dean_med, self.qo_med, self.pres_ofooq, self.dg_acc, self.dg_fin, self.sec_gen]:
            self.client.force_login(unauth_user)
            r_pres = self.client.post(reverse('accreditation:president_endorse', args=[app.pk]), {'confirm_president_signature': '1'})
            self.assertEqual(r_pres.status_code, 403, f"{unauth_user.username} must not president-sign")

        # 3. Step 3: University President opens report, signs & submits officially to DG Accreditation ONLY
        self._clear_notifs()
        self.client.force_login(self.pres_su)
        self.assertEqual(self.client.get(reverse('portal:president_dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:application_report', args=[app.pk])).status_code, 200)
        resp = self.client.post(reverse('accreditation:president_endorse', args=[app.pk]), {
            'president_decree_ref': 'قرار رئيس الجامعة 202',
            'president_notes': 'نعتمد الطلب ونرسله لمدير عام الاعتماد',
            'confirm_president_signature': '1',
        })
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertTrue(app.president_endorsed)
        self.assertEqual(app.president_endorsed_by, self.pres_su)
        self.assertEqual(app.status, ApplicationStatus.PENDING_REVIEW)
        # CRITICAL RULE: EXCLUSIVELY DG_ACCREDITATION ONLY!
        self.assertEqual(self._notif_usernames(), {'dg_acc_p1'})

        # Verify Finance, SecGen, Board cannot view or refer at PENDING_REVIEW
        for unauth_user in [self.dg_fin, self.sec_gen, self.board_member, self.pres_su, self.dean_med]:
            self.client.force_login(unauth_user)
            r_ref = self.client.post(reverse('accreditation:dg_refer_to_finance', args=[app.pk]), {
                'verified_signatures': '1', 'verified_completeness': '1',
            })
            self.assertEqual(r_ref.status_code, 403, f"{unauth_user.username} must not refer to finance")
        self.client.force_login(self.dg_fin)
        self.assertEqual(self.client.get(reverse('accreditation:application_report', args=[app.pk])).status_code, 403)

        # 4. Step 4: DG Accreditation checks signatures & refers to DG Finance ONLY
        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:application_report', args=[app.pk])).status_code, 200)
        # Ensure DG Accreditation cannot approve before Finance determines cost
        self.client.post(reverse('accreditation:dg_initial_decision', args=[app.pk]), {'decision': 'approve'})
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.PENDING_REVIEW)

        resp = self.client.post(reverse('accreditation:dg_refer_to_finance', args=[app.pk]), {
            'verified_signatures': '1',
            'verified_completeness': '1',
            'dg_finance_referral_notes': 'التوقيعات مكتملة، يرجى تحديد التكلفة',
        })
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertTrue(app.dg_verified_signatures)
        self.assertEqual(app.status, ApplicationStatus.PENDING_FINANCE_ESTIMATION)
        # EXCLUSIVELY DG_FINANCE_ADMIN ONLY
        self.assertEqual(self._notif_usernames(), {'dg_fin_p1'})

        # Verify DG Accreditation cannot determine cost
        self.client.force_login(self.dg_acc)
        r_cost_unauth = self.client.post(reverse('accreditation:dg_finance_determine_cost', args=[app.pk]), {'cost_amount': '1000000'})
        self.assertEqual(r_cost_unauth.status_code, 403)

        # 5. Step 5: DG Finance determines cost & returns to DG Accreditation ONLY
        self._clear_notifs()
        self.client.force_login(self.dg_fin)
        self.assertEqual(self.client.get(reverse('operations:invoices_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accreditation:application_report', args=[app.pk])).status_code, 200)
        resp = self.client.post(reverse('accreditation:dg_finance_determine_cost', args=[app.pk]), {
            'cost_amount': '1500000',
            'cost_currency': 'YER',
            'cost_breakdown_notes': 'رسوم التقييم والزيارة الميدانية وفق اللائحة المالية',
        })
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertTrue(app.finance_cost_determined)
        self.assertEqual(app.cost_amount, Decimal('1500000.00'))
        self.assertEqual(app.finance_estimated_by, self.dg_fin)
        self.assertEqual(app.status, ApplicationStatus.PENDING_DG_FINAL_DECISION)
        # EXCLUSIVELY DG_ACCREDITATION ONLY
        self.assertEqual(self._notif_usernames(), {'dg_acc_p1'})

        # Verify Finance cannot approve/reject
        r_dec_unauth = self.client.post(reverse('accreditation:dg_initial_decision', args=[app.pk]), {'decision': 'approve'})
        self.assertEqual(r_dec_unauth.status_code, 403)

        # 6. Step 6: DG Accreditation approves -> notifies President + College Dean + Quality Officer ONLY!
        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        resp = self.client.post(reverse('accreditation:dg_initial_decision', args=[app.pk]), {
            'decision': 'approve',
            'council_approval_notes': 'تمت الموافقة مع التكلفة المعتمدة',
        })
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION)
        self.assertTrue(Invoice.objects.filter(application=app, total_amount=Decimal('1500000.00')).exists())
        # CRITICAL RULE: EXCLUSIVELY THE 3 UNIVERSITY STAKEHOLDERS
        self.assertEqual(self._notif_usernames(), {'pres_su_p1', 'dean_med_p1', 'qo_med_p1'})

    def test_private_single_college_direct_to_president_and_rejection_report(self):
        # 1. Single-college Quality Officer creates & submits -> SKIPS Dean -> goes directly to President!
        self._clear_notifs()
        self.client.force_login(self.qo_ofooq)
        resp = self.client.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': self.ofooq_program.pk,
            'academic_year': '2025/2026',
            'submit_official': '1',
        })
        self.assertEqual(resp.status_code, 302)
        app = AccreditationApplication.objects.latest('id')
        self.assertFalse(app.requires_dean_approval)
        self.assertEqual(app.status, ApplicationStatus.PENDING_PRESIDENT_APPROVAL)
        # Notified ONLY President of Ofooq directly!
        self.assertEqual(self._notif_usernames(), {'pres_ofooq_p1'})

        # 2. President signs & sends to DG Accreditation ONLY
        self._clear_notifs()
        self.client.force_login(self.pres_ofooq)
        self.client.post(reverse('accreditation:president_endorse', args=[app.pk]), {
            'president_decree_ref': 'قرار الأفق 50',
            'confirm_president_signature': '1',
        })
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.PENDING_REVIEW)
        self.assertEqual(self._notif_usernames(), {'dg_acc_p1'})

        # 3. DG Accreditation refers to Finance -> Finance determines cost -> DG Accreditation REJECTS with report
        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        self.client.post(reverse('accreditation:dg_refer_to_finance', args=[app.pk]), {
            'verified_signatures': '1', 'verified_completeness': '1',
        })
        self.assertEqual(self._notif_usernames(), {'dg_fin_p1'})

        self._clear_notifs()
        self.client.force_login(self.dg_fin)
        self.client.post(reverse('accreditation:dg_finance_determine_cost', args=[app.pk]), {
            'cost_amount': '900000', 'cost_currency': 'YER', 'cost_breakdown_notes': 'رسوم كلية خاصة',
        })
        self.assertEqual(self._notif_usernames(), {'dg_acc_p1'})

        self._clear_notifs()
        self.client.force_login(self.dg_acc)
        self.client.post(reverse('accreditation:dg_initial_decision', args=[app.pk]), {
            'decision': 'reject',
            'rejection_reason': 'نقص في وثائق الترخيص الوزاري للبرنامج',
        })
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.REJECTED)
        self.assertIn('نقص في وثائق الترخيص', app.rejection_reason)
        # Rejection report notification sent ONLY to President + Quality Officer of Ofooq
        self.assertEqual(self._notif_usernames(), {'pres_ofooq_p1', 'qo_ofooq_p1'})

        # 4. Quality Officer resubmits -> goes straight back to President (single college)
        self._clear_notifs()
        self.client.force_login(self.qo_ofooq)
        self.client.post(reverse('accreditation:application_resubmit', args=[app.pk]), {
            'notes': 'تم استيفاء وثيقة الترخيص الوزاري',
        })
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.PENDING_PRESIDENT_APPROVAL)
        self.assertFalse(app.president_endorsed)
        self.assertEqual(self._notif_usernames(), {'pres_ofooq_p1'})
