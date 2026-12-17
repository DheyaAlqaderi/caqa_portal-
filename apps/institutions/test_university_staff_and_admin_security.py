"""
Comprehensive Security, RBAC, Multi-Tenant Isolation & Workflow Verification Suite:
  1. Admin User Management security (NameError fixes, sovereign protection, UNASSIGNED reg, reviewer non-auto-cert, stale college pointer cleanup)
  2. University President Independent Management Hub (/institutions/university-management/)
  3. College Dean Empowerment & Strict College-Scoped Isolation (/portal/college/)
"""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.institutions.models import (
    Institution,
    College,
    Department,
    AcademicProgram,
    HigherEducationLicense,
)


class AdminUserManagementSecurityTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.superuser = User.objects.create_superuser(
            username='najeebADMIN_test',
            email='najeeb_test@caqa.gov.ye',
            password='Password123!',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.non_super_admin = User.objects.create_user(
            username='sub_admin',
            email='sub_admin@caqa.gov.ye',
            password='Password123!',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.it_director = User.objects.create_user(
            username='it_dir_test',
            email='it_dir_test@caqa.gov.ye',
            password='Password123!',
            role=User.Roles.IT_DIRECTOR,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.minister = User.objects.create_user(
            username='minister_test',
            email='minister_test@mohe.gov.ye',
            password='Password123!',
            role=User.Roles.MINISTER,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='chairman_test',
            email='chairman_test@caqa.gov.ye',
            password='Password123!',
            role=User.Roles.COUNCIL_CHAIRMAN,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.inst = Institution.objects.create(
            name='جامعة صنعاء التجريبية',
            code='SU-TEST-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='أمانة العاصمة',
            official_email='info@su-test.edu.ye',
            official_phone='770000001',
            president_name='أ.د. رئيس صنعاء',
        )
        self.col1 = College.objects.create(institution=self.inst, name='كلية الطب')
        self.col2 = College.objects.create(institution=self.inst, name='كلية الهندسة')

    def test_self_registration_assigns_unassigned_and_select_role_college_no_nameerror(self):
        resp = self.client.post(reverse('accounts:register'), {
            'full_name': 'أحمد العميد',
            'username': 'new_dean_reg',
            'email': 'new_dean_reg@uni.edu.ye',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
        })
        self.assertEqual(resp.status_code, 302)
        u = User.objects.get(username='new_dean_reg')
        self.assertEqual(u.role, User.Roles.UNASSIGNED)
        self.assertEqual(u.approval_status, User.ApprovalStatus.PENDING_APPROVAL)

        # Now select COLLEGE_DEAN + college_id — previously crashed with NameError: College not defined
        resp2 = self.client.post(reverse('accounts:select_role'), {
            'requested_role': User.Roles.COLLEGE_DEAN,
            'institution_id': str(self.inst.pk),
            'college_id': str(self.col1.pk),
        })
        self.assertEqual(resp2.status_code, 302)
        u.refresh_from_db()
        self.assertEqual(u.role_requested, User.Roles.COLLEGE_DEAN)
        self.assertEqual(u.college_id, self.col1.pk)
        self.assertEqual(u.approval_status, User.ApprovalStatus.PENDING_APPROVAL)

        # Admin approves with college_id — previously crashed with NameError: College not defined
        self.client.force_login(self.superuser)
        resp3 = self.client.post(reverse('accounts:admin_approve_user', args=[u.pk]), {
            'approved_role': User.Roles.COLLEGE_DEAN,
            'institution_id': str(self.inst.pk),
            'college_id': str(self.col1.pk),
        })
        self.assertEqual(resp3.status_code, 302)
        u.refresh_from_db()
        self.col1.refresh_from_db()
        self.assertEqual(u.role, User.Roles.COLLEGE_DEAN)
        self.assertEqual(u.college_id, self.col1.pk)
        self.assertEqual(self.col1.dean_user_id, u.pk)

    def test_reviewer_self_registration_does_not_auto_certify(self):
        u = User.objects.create_user(
            username='rev_applicant',
            email='rev_applicant@caqa.local',
            password='Password123!',
            role=User.Roles.UNASSIGNED,
            approval_status=User.ApprovalStatus.PENDING_APPROVAL,
        )
        self.client.force_login(u)
        resp = self.client.post(reverse('accounts:select_role'), {
            'requested_role': User.Roles.EXTERNAL_REVIEWER,
            'reviewer_specialty': 'هندسة برمجيات',
        })
        self.assertEqual(resp.status_code, 302)
        u.refresh_from_db()
        self.assertFalse(u.is_certified_evaluator)
        self.assertEqual(u.approval_status, User.ApprovalStatus.PENDING_APPROVAL)

    def test_it_director_and_non_superuser_admin_cannot_escalate_or_touch_sovereign_accounts(self):
        for actor in [self.it_director, self.non_super_admin]:
            self.client.force_login(actor)

            # 1. Blocked from creating MINISTER / COUNCIL_CHAIRMAN / ADMIN
            for target_role in [User.Roles.MINISTER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.ADMIN]:
                r = self.client.post(reverse('accounts:admin_create_user'), {
                    'username': f'escalate_{actor.username}_{target_role}',
                    'email': f'esc_{actor.username}_{target_role}@caqa.local',
                    'password': 'Password123!',
                    'role': target_role,
                })
                self.assertEqual(r.status_code, 403, f"{actor.username} must not create {target_role}")

            # 2. Blocked from editing / deactivating / locking / resetting password of superuser or minister or chairman
            for protected_target in [self.superuser, self.minister, self.chairman]:
                r_edit = self.client.post(reverse('accounts:admin_edit_user', args=[protected_target.pk]), {
                    'first_name': 'Hacked',
                    'email': protected_target.email,
                })
                self.assertEqual(r_edit.status_code, 403)

                r_active = self.client.post(reverse('accounts:admin_toggle_user_active', args=[protected_target.pk]))
                self.assertEqual(r_active.status_code, 403)

                r_lock = self.client.post(reverse('accounts:admin_toggle_user_lock', args=[protected_target.pk]))
                self.assertEqual(r_lock.status_code, 403)

                r_pwd = self.client.post(reverse('accounts:admin_reset_user_password', args=[protected_target.pk]), {
                    'new_password': 'HackedPassword123!',
                })
                self.assertEqual(r_pwd.status_code, 403)

                protected_target.refresh_from_db()
                self.assertTrue(protected_target.is_active)
                self.assertFalse(protected_target.is_locked)
                self.assertTrue(protected_target.check_password('Password123!'))

    def test_change_user_role_detaches_old_college_dean_pointer(self):
        dean = User.objects.create_user(
            username='dean_move',
            email='dean_move@uni.edu.ye',
            password='Password123!',
            role=User.Roles.COLLEGE_DEAN,
            institution=self.inst,
            college=self.col1,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.col1.dean_user = dean
        self.col1.save()

        self.client.force_login(self.superuser)
        resp = self.client.post(reverse('accounts:change_user_role', args=[dean.pk]), {
            'new_role': User.Roles.COLLEGE_DEAN,
            'institution_id': str(self.inst.pk),
            'college_id': str(self.col2.pk),
        })
        self.assertEqual(resp.status_code, 302)
        self.col1.refresh_from_db()
        self.col2.refresh_from_db()
        dean.refresh_from_db()
        self.assertIsNone(self.col1.dean_user_id)
        self.assertEqual(self.col2.dean_user_id, dean.pk)
        self.assertEqual(dean.college_id, self.col2.pk)


class UniversityPresidentAndCollegeDeanWorkflowTests(TestCase):
    def setUp(self):
        self.client = Client()
        # University A
        self.uni_a = Institution.objects.create(
            name='جامعة سبأ الحديثة',
            code='SABA-TEST-A',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
            official_email='info@saba.edu.ye',
            official_phone='770000002',
            president_name='أ.د. رئيس سبأ',
        )
        self.col_a1 = College.objects.create(institution=self.uni_a, name='كلية الحاسوب')
        self.col_a2 = College.objects.create(institution=self.uni_a, name='كلية العلوم الإدارية')
        self.dept_a1 = Department.objects.create(college=self.col_a1, name='علوم الحاسوب', head_name='د. علي')
        self.dept_a2 = Department.objects.create(college=self.col_a2, name='المحاسبة', head_name='د. سالم')
        self.prog_a1 = AcademicProgram.objects.create(
            college=self.col_a1,
            department=self.dept_a1,
            name='بكالوريوس الأمن السيبراني',
            code='CS-CYB-01',
        )
        self.prog_a2 = AcademicProgram.objects.create(
            college=self.col_a2,
            department=self.dept_a2,
            name='بكالوريوس المحاسبة',
            code='BUS-ACC-01',
        )

        # Final usable license for Uni A to create a new college
        self.final_lic_a = HigherEducationLicense.objects.create(
            institution=self.uni_a,
            entity_type='COLLEGE',
            entity_name='كلية طب الأسنان',
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            license_number='MOHE-FINAL-2026-901',
            issue_date=timezone.now().date(),
        )

        # University B (Tenant Isolation target)
        self.uni_b = Institution.objects.create(
            name='جامعة عدن الأخرى',
            code='ADEN-TEST-B',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='عدن',
            official_email='info@aden-b.edu.ye',
            official_phone='770000003',
            president_name='أ.د. رئيس عدن',
        )
        self.col_b1 = College.objects.create(institution=self.uni_b, name='كلية الصيدلة - عدن')

        # Users
        self.president_a = User.objects.create_user(
            username='pres_a',
            email='pres_a@saba.edu.ye',
            password='Password123!',
            first_name='أ.د. رئيس',
            last_name='سبأ',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.uni_a,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean_a1 = User.objects.create_user(
            username='dean_a1',
            email='dean_a1@saba.edu.ye',
            password='Password123!',
            first_name='د. عميد',
            last_name='الحاسوب',
            role=User.Roles.COLLEGE_DEAN,
            institution=self.uni_a,
            college=self.col_a1,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.col_a1.dean_user = self.dean_a1
        self.col_a1.save()

        self.dean_a2 = User.objects.create_user(
            username='dean_a2',
            email='dean_a2@saba.edu.ye',
            password='Password123!',
            first_name='د. عميد',
            last_name='الإدارة',
            role=User.Roles.COLLEGE_DEAN,
            institution=self.uni_a,
            college=self.col_a2,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.col_a2.dean_user = self.dean_a2
        self.col_a2.save()

        self.qo_a1 = User.objects.create_user(
            username='qo_a1',
            email='qo_a1@saba.edu.ye',
            password='Password123!',
            first_name='م. جودة',
            last_name='الحاسوب',
            role=User.Roles.COLLEGE_QUALITY_OFFICER,
            institution=self.uni_a,
            college=self.col_a1,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.col_a1.quality_officer_user = self.qo_a1
        self.col_a1.save()

        self.inst_officer_a = User.objects.create_user(
            username='io_a',
            email='io_a@saba.edu.ye',
            password='Password123!',
            role=User.Roles.INSTITUTION_OFFICER,
            institution=self.uni_a,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.unassigned_pending = User.objects.create_user(
            username='unassigned_cand',
            email='unassigned_cand@caqa.local',
            password='Password123!',
            first_name='د. مرشح',
            last_name='غير معين',
            role=User.Roles.UNASSIGNED,
            approval_status=User.ApprovalStatus.PENDING_APPROVAL,
        )
        self.registered_qo_free = User.objects.create_user(
            username='free_qo_cand',
            email='free_qo_cand@caqa.local',
            password='Password123!',
            first_name='أ. مرشح',
            last_name='جودة',
            role=User.Roles.COLLEGE_QUALITY_OFFICER,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.uni_b_user = User.objects.create_user(
            username='staff_uni_b',
            email='staff_b@aden.edu.ye',
            password='Password123!',
            role=User.Roles.UNASSIGNED,
            institution=self.uni_b,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.reviewer = User.objects.create_user(
            username='ext_rev_test',
            email='ext_rev_test@caqa.gov.ye',
            password='Password123!',
            role=User.Roles.EXTERNAL_REVIEWER,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def test_university_management_hub_rbac(self):
        hub_url = reverse('institutions:university_management')

        # President gets 200
        self.client.force_login(self.president_a)
        resp = self.client.get(hub_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.uni_a.name)

        # College Dean, College QO, Institution Officer, Reviewer MUST get 403
        for unauthorized in [self.dean_a1, self.qo_a1, self.inst_officer_a, self.reviewer]:
            self.client.force_login(unauthorized)
            r = self.client.get(hub_url)
            self.assertEqual(r.status_code, 403, f"{unauthorized.role} must be denied university management hub")

    def test_president_updates_university_info(self):
        self.client.force_login(self.president_a)
        resp = self.client.post(reverse('institutions:university_update_info', args=[self.uni_a.pk]), {
            'name': 'جامعة سبأ الحديثة',
            'official_email': 'presidency@saba.edu.ye',
            'official_phone': '+967-1-555999',
            'address': 'صنعاء - شارع الستين',
            'website': 'https://saba.edu.ye',
            'structure_type': Institution.StructureType.MULTI_COLLEGE,
            'president_name': 'أ.د. رئيس سبأ الجديد',
        })
        self.assertEqual(resp.status_code, 302)
        self.uni_a.refresh_from_db()
        self.assertEqual(self.uni_a.official_email, 'presidency@saba.edu.ye')
        self.assertEqual(self.uni_a.official_phone, '+967-1-555999')
        self.assertEqual(self.uni_a.president_name, 'أ.د. رئيس سبأ الجديد')

        # Cross-university update MUST be blocked (403)
        resp_b = self.client.post(reverse('institutions:university_update_info', args=[self.uni_b.pk]), {
            'official_email': 'hacked@aden.edu.ye',
        })
        self.assertEqual(resp_b.status_code, 403)

    def test_president_appoints_unassigned_at_new_college_creation_and_replaces_existing_dean(self):
        self.client.force_login(self.president_a)

        # 1. Create a NEW college assigning unassigned_pending as Dean & registered_qo_free as QO
        resp = self.client.post(reverse('institutions:college_create', args=[self.uni_a.pk]), {
            'name': 'كلية طب الأسنان',
            'selected_license_id': str(self.final_lic_a.pk),
            'dean_mode': 'EXISTING',
            'dean_user_id': str(self.unassigned_pending.pk),
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': str(self.registered_qo_free.pk),
            'next': reverse('institutions:university_management') + '?tab=colleges',
        })
        self.assertEqual(resp.status_code, 302)
        new_col = College.objects.get(institution=self.uni_a, name='كلية طب الأسنان')
        self.unassigned_pending.refresh_from_db()
        self.registered_qo_free.refresh_from_db()

        self.assertEqual(new_col.dean_user_id, self.unassigned_pending.pk)
        self.assertEqual(self.unassigned_pending.role, User.Roles.COLLEGE_DEAN)
        self.assertEqual(self.unassigned_pending.institution_id, self.uni_a.pk)
        self.assertEqual(self.unassigned_pending.college_id, new_col.pk)
        self.assertEqual(self.unassigned_pending.approval_status, User.ApprovalStatus.APPROVED)

        self.assertEqual(new_col.quality_officer_user_id, self.registered_qo_free.pk)
        self.assertEqual(self.registered_qo_free.college_id, new_col.pk)

        # 2. Replace dean_a1 on col_a1 with a newly created Dean — verify old dean_a1 is cleanly detached!
        resp2 = self.client.post(reverse('institutions:college_assign_leaders', args=[self.col_a1.pk]), {
            'dean_mode': 'CREATE_NEW',
            'dean_new_username': 'new_dean_a1_rep',
            'dean_new_full_name': 'د. العميد البديل',
            'dean_new_email': 'new_dean_a1_rep@saba.edu.ye',
            'dean_new_password': 'Password123!',
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': '',
        })
        self.assertEqual(resp2.status_code, 302)
        self.col_a1.refresh_from_db()
        self.dean_a1.refresh_from_db()
        replacement = User.objects.get(username='new_dean_a1_rep')
        self.assertEqual(self.col_a1.dean_user_id, replacement.pk)
        self.assertIsNone(self.dean_a1.college_id)
        self.assertEqual(self.dean_a1.role, User.Roles.UNASSIGNED)

    def test_president_staff_creation_and_security_boundaries(self):
        self.client.force_login(self.president_a)

        # Allowed: Create COLLEGE_QUALITY_OFFICER assigned to col_a2
        r_ok = self.client.post(reverse('institutions:university_staff_create', args=[self.uni_a.pk]), {
            'full_name': 'أ. موظف جودة الإدارة',
            'username': 'qo_a2_new',
            'email': 'qo_a2_new@saba.edu.ye',
            'password': 'Password123!',
            'role': User.Roles.COLLEGE_QUALITY_OFFICER,
            'college_id': str(self.col_a2.pk),
        })
        self.assertEqual(r_ok.status_code, 302)
        qo_a2 = User.objects.get(username='qo_a2_new')
        self.col_a2.refresh_from_db()
        self.assertEqual(qo_a2.institution_id, self.uni_a.pk)
        self.assertEqual(qo_a2.college_id, self.col_a2.pk)
        self.assertEqual(self.col_a2.quality_officer_user_id, qo_a2.pk)

        # Blocked (403): Create staff in University B
        r_cross_inst = self.client.post(reverse('institutions:university_staff_create', args=[self.uni_b.pk]), {
            'full_name': 'تطفل',
            'username': 'intruder_b',
            'email': 'intruder_b@aden.edu.ye',
            'password': 'Password123!',
            'role': User.Roles.COLLEGE_DEAN,
        })
        self.assertEqual(r_cross_inst.status_code, 403)

        # Blocked (403): Create ADMIN or MINISTER
        for forbidden_role in [User.Roles.ADMIN, User.Roles.MINISTER, User.Roles.UNIVERSITY_PRESIDENT]:
            r_forb = self.client.post(reverse('institutions:university_staff_create', args=[self.uni_a.pk]), {
                'full_name': 'حساب محظور',
                'username': f'forb_{forbidden_role}',
                'email': f'forb_{forbidden_role}@saba.edu.ye',
                'password': 'Password123!',
                'role': forbidden_role,
            })
            self.assertEqual(r_forb.status_code, 403)

        # Blocked (403): Assign user from University B
        r_cross = self.client.post(reverse('institutions:university_staff_assign', args=[self.uni_a.pk]), {
            'user_id': str(self.uni_b_user.pk),
            'new_role': User.Roles.COLLEGE_DEAN,
            'college_id': str(self.col_a1.pk),
        })
        self.assertEqual(r_cross.status_code, 403)

        # Blocked (403): Hijack an EXTERNAL_REVIEWER
        r_rev = self.client.post(reverse('institutions:university_staff_assign', args=[self.uni_a.pk]), {
            'user_id': str(self.reviewer.pk),
            'new_role': User.Roles.COLLEGE_DEAN,
            'college_id': str(self.col_a1.pk),
        })
        self.assertEqual(r_rev.status_code, 403)

        # Blocked (403): Modify own President account
        r_self = self.client.post(reverse('institutions:university_staff_assign', args=[self.uni_a.pk]), {
            'user_id': str(self.president_a.pk),
            'new_role': User.Roles.COLLEGE_DEAN,
            'college_id': str(self.col_a1.pk),
        })
        self.assertEqual(r_self.status_code, 403)

    def test_college_dean_manages_own_college_dept_program_and_appoints_quality_officer(self):
        self.client.force_login(self.dean_a1)

        # 1. Own dashboard loads cleanly with Dean management buttons
        dash = self.client.get(reverse('portal:college_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'تعديل بيانات الكلية')
        self.assertContains(dash, 'تعيين مسؤول الجودة')

        # 2. Edit own college info
        r_col = self.client.post(reverse('institutions:college_update', args=[self.col_a1.pk]), {
            'name': 'كلية علوم الحاسوب وتقنية المعلومات',
            'email': 'cs@saba.edu.ye',
            'phone': '777111222',
            'establishment_year': '2018',
        })
        self.assertEqual(r_col.status_code, 302)
        self.col_a1.refresh_from_db()
        self.assertEqual(self.col_a1.name, 'كلية علوم الحاسوب وتقنية المعلومات')
        self.assertEqual(self.col_a1.email, 'cs@saba.edu.ye')

        # 3. Edit own department
        r_dept = self.client.post(reverse('institutions:department_update', args=[self.dept_a1.pk]), {
            'name': 'قسم الذكاء الاصطناعي وعلوم الحاسوب',
            'head_name': 'أ.د. محمد الصالح',
            'establishment_year': '2019',
        })
        self.assertEqual(r_dept.status_code, 302)
        self.dept_a1.refresh_from_db()
        self.assertEqual(self.dept_a1.name, 'قسم الذكاء الاصطناعي وعلوم الحاسوب')
        self.assertEqual(self.dept_a1.head_name, 'أ.د. محمد الصالح')

        # 4. Edit own academic program
        r_prog = self.client.post(reverse('institutions:program_update', args=[self.prog_a1.pk]), {
            'name': 'بكالوريوس الأمن السيبراني والشبكات',
            'code': 'CS-CYB-2026',
            'department_id': str(self.dept_a1.pk),
            'degree_level': AcademicProgram.DegreeLevel.BACHELOR,
            'study_system': AcademicProgram.StudySystem.CREDIT_HOURS,
            'study_duration_years': '4.0',
            'total_credit_hours': '136',
            'active_students_count': '240',
        })
        self.assertEqual(r_prog.status_code, 302)
        self.prog_a1.refresh_from_db()
        self.assertEqual(self.prog_a1.name, 'بكالوريوس الأمن السيبراني والشبكات')
        self.assertEqual(self.prog_a1.total_credit_hours, 136)
        self.assertEqual(self.prog_a1.active_students_count, 240)

        # 5. Dean appoints UNASSIGNED pending user as Quality Officer — old qo_a1 is cleanly detached!
        r_qo1 = self.client.post(reverse('institutions:college_dean_assign_qo', args=[self.col_a1.pk]), {
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': str(self.unassigned_pending.pk),
        })
        self.assertEqual(r_qo1.status_code, 302)
        self.col_a1.refresh_from_db()
        self.unassigned_pending.refresh_from_db()
        self.qo_a1.refresh_from_db()

        self.assertEqual(self.col_a1.quality_officer_user_id, self.unassigned_pending.pk)
        self.assertEqual(self.unassigned_pending.role, User.Roles.COLLEGE_QUALITY_OFFICER)
        self.assertEqual(self.unassigned_pending.institution_id, self.uni_a.pk)
        self.assertEqual(self.unassigned_pending.college_id, self.col_a1.pk)
        self.assertEqual(self.unassigned_pending.approval_status, User.ApprovalStatus.APPROVED)
        # Old QO detached!
        self.assertIsNone(self.qo_a1.college_id)
        self.assertEqual(self.qo_a1.role, User.Roles.UNASSIGNED)

        # 6. Dean replaces QO by creating a new QO account directly
        r_qo2 = self.client.post(reverse('institutions:college_dean_assign_qo', args=[self.col_a1.pk]), {
            'qo_mode': 'CREATE_NEW',
            'qo_new_username': 'brand_new_qo_a1',
            'qo_new_full_name': 'د. مسؤول الجودة الجديد',
            'qo_new_email': 'brand_new_qo_a1@saba.edu.ye',
            'qo_new_password': 'Password123!',
        })
        self.assertEqual(r_qo2.status_code, 302)
        self.col_a1.refresh_from_db()
        new_qo = User.objects.get(username='brand_new_qo_a1')
        self.assertEqual(self.col_a1.quality_officer_user_id, new_qo.pk)
        self.assertEqual(new_qo.role, User.Roles.COLLEGE_QUALITY_OFFICER)
        self.assertEqual(new_qo.college_id, self.col_a1.pk)

    def test_college_dean_cross_college_isolation_and_qo_restrictions(self):
        # 1. Dean of College 1 MUST get 403 trying to view/edit/appoint on College 2 of SAME university
        self.client.force_login(self.dean_a1)

        r_idor = self.client.get(reverse('portal:college_dashboard') + f'?college_id={self.col_a2.pk}')
        self.assertEqual(r_idor.status_code, 403)

        r_col2 = self.client.post(reverse('institutions:college_update', args=[self.col_a2.pk]), {'name': 'اختراق'})
        self.assertEqual(r_col2.status_code, 403)

        r_dept2 = self.client.post(reverse('institutions:department_update', args=[self.dept_a2.pk]), {'name': 'اختراق'})
        self.assertEqual(r_dept2.status_code, 403)

        r_prog2 = self.client.post(reverse('institutions:program_update', args=[self.prog_a2.pk]), {'name': 'اختراق'})
        self.assertEqual(r_prog2.status_code, 403)

        r_qo2 = self.client.post(reverse('institutions:college_dean_assign_qo', args=[self.col_a2.pk]), {
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': str(self.unassigned_pending.pk),
        })
        self.assertEqual(r_qo2.status_code, 403)

        # 2. Dean of College 1 MUST NOT be able to demote Dean of College 2 into College 1's Quality Officer!
        r_demote_peer = self.client.post(reverse('institutions:college_dean_assign_qo', args=[self.col_a1.pk]), {
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': str(self.dean_a2.pk),
        })
        self.assertEqual(r_demote_peer.status_code, 302)
        self.dean_a2.refresh_from_db()
        self.col_a1.refresh_from_db()
        self.assertEqual(self.dean_a2.role, User.Roles.COLLEGE_DEAN)
        self.assertEqual(self.dean_a2.college_id, self.col_a2.pk)
        self.assertNotEqual(self.col_a1.quality_officer_user_id, self.dean_a2.pk)

        # 3. College Quality Officer MUST get 403 trying to edit college info or appoint Quality Officer!
        self.client.force_login(self.qo_a1)
        r_qo_edit_col = self.client.post(reverse('institutions:college_update', args=[self.col_a1.pk]), {'name': 'تغيير من مسؤول الجودة'})
        self.assertEqual(r_qo_edit_col.status_code, 403)

        r_qo_appoint = self.client.post(reverse('institutions:college_dean_assign_qo', args=[self.col_a1.pk]), {
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': str(self.unassigned_pending.pk),
        })
        self.assertEqual(r_qo_appoint.status_code, 403)

        # 4. Unassigned Dean (user.college=None and not linked to any College) MUST NOT see unrelated college!
        orphan_dean = User.objects.create_user(
            username='orphan_dean',
            email='orphan_dean@saba.edu.ye',
            password='Password123!',
            role=User.Roles.COLLEGE_DEAN,
            institution=self.uni_a,
            college=None,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.client.force_login(orphan_dean)
        r_orphan = self.client.get(reverse('portal:college_dashboard'))
        self.assertEqual(r_orphan.status_code, 302)
        self.assertIn(reverse('core_dashboard'), r_orphan.url)

    def test_dynamic_login_page_lists_all_roles_hides_master_root_and_auto_moves_unassigned(self):
        # Create Master Root Admin account 'najeebADMIN' and verify it is STRICTLY HIDDEN on login page
        User.objects.create_superuser(
            username='najeebADMIN',
            email='najeeb@caqa.gov.ye',
            password='Password123!',
            first_name='م. نجيب يحيى',
            last_name='(المشرف العام)',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        # Create a brand new UNASSIGNED user and verify immediate appearance in demo_unassigned
        fresh_unassigned = User.objects.create_user(
            username='fresh_wait_1',
            email='fresh_wait_1@caqa.local',
            password='password123',
            first_name='د. مرشح',
            last_name='جديد',
            role=User.Roles.UNASSIGNED,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        self.client.logout()
        resp = self.client.get(reverse('accounts:login'))
        self.assertEqual(resp.status_code, 200)
        # Master Root Admin MUST NOT appear anywhere on login page!
        self.assertNotContains(resp, 'najeebADMIN')
        self.assertNotContains(resp, '776678620')
        self.assertNotContains(resp, 'Master Root Admin')

        # Unassigned user MUST appear in demo_unassigned section
        unassigned_usernames = [a['username'] for a in resp.context['demo_unassigned']]
        self.assertIn('fresh_wait_1', unassigned_usernames)
        self.assertContains(resp, 'fresh_wait_1')

        # Now University President appoints fresh_wait_1 as College Dean of col_a2!
        self.client.force_login(self.president_a)
        self.client.post(reverse('institutions:college_assign_leaders', args=[self.col_a2.pk]), {
            'dean_mode': 'EXISTING',
            'dean_user_id': str(fresh_unassigned.pk),
            'qo_mode': 'EXISTING',
            'quality_officer_user_id': '',
        })

        # Refresh login page -> fresh_wait_1 MUST automatically leave demo_unassigned and move to Uni A block!
        self.client.logout()
        resp2 = self.client.get(reverse('accounts:login'))
        self.assertEqual(resp2.status_code, 200)
        unassigned_after = [a['username'] for a in resp2.context['demo_unassigned']]
        self.assertNotIn('fresh_wait_1', unassigned_after)

        uni_usernames = [
            a['username']
            for blk in resp2.context['demo_university_blocks']
            for a in blk['accounts']
        ]
        self.assertIn('fresh_wait_1', uni_usernames)

