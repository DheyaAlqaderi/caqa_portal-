"""
Comprehensive Phase 1 End-to-End Test Suite:
  1. Account registration & select_role: ALL system roles + UNASSIGNED ("مستخدم قيد التوصيف والتعيين"),
     strictly excluding the 5 sovereign roles (ADMIN, COUNCIL_CHAIRMAN, COUNCIL_VICE_CHAIRMAN, MINISTER, PRIME_MINISTER).
  2. Quality Officer:
     - Evidence Add / View (?inline=1) / Edit per specific indicator.
     - Institutional Accreditation application is ALWAYS comprehensive for the whole University (college=None, program=None).
     - Can add Department or Academic Program ONLY (403 Forbidden on College creation), strictly gated by Ministry Opening License.
  3. University President:
     - Can add College strictly gated by Ministry Opening License (number + uploaded PDF, or electronic_license_ref).
     - Can link an existing approved system user (including UNASSIGNED) OR create & immediately activate
       new College Dean / College Quality Officer accounts (notifying System Admin per A1).
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
    EvidenceDocument,
)
from apps.institutions.models import AcademicProgram, College, Department, Institution
from apps.standards.models import StandardIndicator, StandardCategory, StandardVersion


class Phase1LicensingRolesAndQualityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_p1',
            password='password123',
            email='admin_p1@caqa.test',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
            is_superuser=True,
            is_staff=True,
        )
        self.inst = Institution.objects.create(
            name='جامعة سبأ الحديثة',
            code='SABA-MOD',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
            official_email='info@saba.edu',
            official_phone='777000111',
            president_name='أ.د. رئيس الجامعة',
        )
        self.existing_college = College.objects.create(
            institution=self.inst,
            name='كلية الهندسة',
            ministry_license_number='LIC-ENG-2020',
        )
        self.president = User.objects.create_user(
            username='pres_p1',
            password='password123',
            email='pres_p1@saba.edu',
            first_name='رئيس',
            last_name='الجامعة',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            approval_status=User.ApprovalStatus.APPROVED,
            institution=self.inst,
        )
        self.qo = User.objects.create_user(
            username='qo_p1',
            password='password123',
            email='qo_p1@saba.edu',
            first_name='مسؤول',
            last_name='الجودة',
            role=User.Roles.INSTITUTION_OFFICER,
            approval_status=User.ApprovalStatus.APPROVED,
            institution=self.inst,
        )
        self.unassigned_user = User.objects.create_user(
            username='unassigned_p1',
            password='password123',
            email='unassigned_p1@caqa.test',
            first_name='د. علي',
            last_name='المرشح',
            role=User.Roles.UNASSIGNED,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        # Standard & Indicator for Evidence Edit/View/Add test
        self.std_ver = StandardVersion.objects.create(
            version_number='2.0',
            title='معايير الاعتماد المؤسسي 2026',
            track=AccreditationTrackType.INSTITUTIONAL,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.cat = StandardCategory.objects.create(
            version=self.std_ver,
            track=AccreditationTrackType.INSTITUTIONAL,
            code='STD-01',
            title='الرسالة والأهداف',
            order=1,
        )
        self.ind1 = StandardIndicator.objects.create(
            category=self.cat,
            code='IND-1.1',
            title='وضوح رسالة الجامعة',
        )
        self.ind2 = StandardIndicator.objects.create(
            category=self.cat,
            code='IND-1.2',
            title='مشاركة أصحاب المصلحة',
        )

    def _login(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _pdf(self, name='license.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 sample content', content_type='application/pdf')

    def test_1_self_registration_role_picker_and_unassigned_role(self):
        pending_user = User.objects.create_user(
            username='newbie_p1',
            password='password123',
            email='newbie_p1@caqa.test',
            role=User.Roles.UNASSIGNED,
            approval_status=User.ApprovalStatus.PENDING_APPROVAL,
        )
        c = self._login(pending_user)

        # GET select_role: includes UNASSIGNED and excludes the 5 sovereign roles
        r_get = c.get(reverse('accounts:select_role'))
        self.assertEqual(r_get.status_code, 200)
        codes = {code for code, _ in r_get.context['selectable_roles']}
        self.assertIn(User.Roles.UNASSIGNED, codes)
        self.assertIn(User.Roles.MEDIA_DIRECTOR, codes)
        self.assertIn(User.Roles.DG_QUALITY, codes)
        for forbidden_role in [
            User.Roles.ADMIN,
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.MINISTER,
            User.Roles.PRIME_MINISTER,
        ]:
            self.assertNotIn(forbidden_role, codes)
            # Backend POST strictly rejects all 5 sovereign roles
            r_bad = c.post(reverse('accounts:select_role'), {'requested_role': forbidden_role})
            self.assertEqual(r_bad.status_code, 200)
            pending_user.refresh_from_db()
            self.assertNotEqual(pending_user.role_requested, forbidden_role)

        # Selecting UNASSIGNED succeeds and notifies Admin
        r_ok = c.post(reverse('accounts:select_role'), {
            'requested_role': User.Roles.UNASSIGNED,
            'role_request_notes': 'بانتظار تعيين دوري الوظيفي',
        })
        self.assertEqual(r_ok.status_code, 302)
        pending_user.refresh_from_db()
        self.assertEqual(pending_user.role_requested, User.Roles.UNASSIGNED)
        self.assertTrue(Notification.objects.filter(recipient=self.admin, title__icontains='طلب اعتماد دور').exists())

        # Approved UNASSIGNED user renders clean waiting screen on core_dashboard
        unassigned_c = self._login(self.unassigned_user)
        r_un = unassigned_c.get(reverse('core_dashboard'))
        self.assertEqual(r_un.status_code, 200)
        self.assertContains(r_un, 'مستخدم قيد التوصيف والتعيين')

    def test_2_quality_officer_evidence_add_view_edit_and_whole_university_institutional_app(self):
        qo_c = self._login(self.qo)

        # Whole-university Institutional Accreditation (even if college param sent, forced to None!)
        r_create = qo_c.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.INSTITUTIONAL,
            'college': str(self.existing_college.pk),
            'academic_year': '2025/2026',
            'save_draft': '1',
        })
        self.assertEqual(r_create.status_code, 302)
        app = AccreditationApplication.objects.filter(
            institution=self.inst, track=AccreditationTrackType.INSTITUTIONAL
        ).latest('id')
        self.assertIsNone(app.college)
        self.assertIsNone(app.program)

        # Transition to ACCEPTED_PENDING_SELF_EVALUATION to test Evidence Add / View / Edit
        app.status = ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION
        app.save(update_fields=['status'])

        # 1) Add Evidence for ind1
        r_add = qo_c.post(reverse('accreditation:evidence_manage', kwargs={'pk': app.pk}), {
            'indicator': str(self.ind1.pk),
            'code': 'EV-101',
            'title': 'وثيقة رسالة الجامعة الأولية',
            'description': 'نسخة أولى',
            'document_file': self._pdf('mission_v1.pdf'),
        })
        self.assertEqual(r_add.status_code, 302)
        ev = EvidenceDocument.objects.get(application=app, code='EV-101')

        # 2) View Evidence inline (?inline=1)
        r_view = qo_c.get(reverse('accreditation:evidence_download', kwargs={'pk': ev.pk}) + '?inline=1')
        self.assertEqual(r_view.status_code, 200)

        # 3) Edit Evidence (update title, indicator -> ind2, and replace file)
        r_edit = qo_c.post(reverse('accreditation:evidence_edit', kwargs={'pk': ev.pk}), {
            'indicator': str(self.ind2.pk),
            'code': 'EV-101-REV',
            'title': 'وثيقة مشاركة أصحاب المصلحة المحدثة',
            'description': 'تم التحديث والمراجعة',
            'document_file': self._pdf('mission_v2.pdf'),
        })
        self.assertEqual(r_edit.status_code, 302)
        ev.refresh_from_db()
        self.assertEqual(ev.code, 'EV-101-REV')
        self.assertEqual(ev.title, 'وثيقة مشاركة أصحاب المصلحة المحدثة')
        self.assertEqual(ev.indicator_id, self.ind2.pk)

    def test_3_quality_officer_dept_and_program_only_gated_by_ministry_license(self):
        qo_c = self._login(self.qo)

        # Quality Officer STRICTLY BLOCKED (403) from creating a College
        r_col = qo_c.post(reverse('institutions:college_create', kwargs={'inst_pk': self.inst.pk}), {
            'name': 'كلية محظور إنشاؤها من مسؤول الجودة',
            'ministry_license_number': 'DEC-999',
            'ministry_license_file': self._pdf(),
        })
        self.assertEqual(r_col.status_code, 403)
        self.assertFalse(College.objects.filter(name='كلية محظور إنشاؤها من مسؤول الجودة').exists())

        # Department WITHOUT Ministry license -> rejected!
        qo_c.post(reverse('institutions:department_create', kwargs={'college_pk': self.existing_college.pk}), {
            'name': 'قسم بدون ترخيص',
        })
        self.assertFalse(Department.objects.filter(name='قسم بدون ترخيص').exists())

        # Department WITH Ministry license (number + PDF) -> created & viewable!
        qo_c.post(reverse('institutions:department_create', kwargs={'college_pk': self.existing_college.pk}), {
            'name': 'قسم الهندسة المدنية',
            'head_name': 'د. طارق',
            'ministry_license_number': 'MOHE-DEPT-2026-10',
            'ministry_license_date': '2026-01-15',
            'ministry_license_file': self._pdf('dept_lic.pdf'),
        })
        dept = Department.objects.get(college=self.existing_college, name='قسم الهندسة المدنية')
        self.assertEqual(dept.ministry_license_number, 'MOHE-DEPT-2026-10')
        self.assertEqual(
            qo_c.get(reverse('institutions:license_document', kwargs={'entity_type': 'department', 'pk': dept.pk})).status_code,
            200,
        )

        # Program WITHOUT Ministry license -> rejected!
        qo_c.post(reverse('institutions:program_create', kwargs={'college_pk': self.existing_college.pk}), {
            'name': 'برنامج بدون ترخيص',
        })
        self.assertFalse(AcademicProgram.objects.filter(name='برنامج بدون ترخيص').exists())

        # Program WITH Ministry license -> created & viewable!
        qo_c.post(reverse('institutions:program_create', kwargs={'college_pk': self.existing_college.pk}), {
            'name': 'بكالوريوس الهندسة المدنية',
            'code': 'CIV-2026',
            'department_id': str(dept.pk),
            'ministry_approval_decree': 'MOHE-PROG-2026-22',
            'ministry_license_file': self._pdf('prog_lic.pdf'),
        })
        prog = AcademicProgram.objects.get(college=self.existing_college, name='بكالوريوس الهندسة المدنية')
        self.assertEqual(prog.ministry_approval_decree, 'MOHE-PROG-2026-22')
        self.assertEqual(
            qo_c.get(reverse('institutions:license_document', kwargs={'entity_type': 'program', 'pk': prog.pk})).status_code,
            200,
        )

    def test_4_university_president_college_creation_license_gate_and_dual_mode_leaders(self):
        pres_c = self._login(self.president)

        # College WITHOUT Ministry license -> rejected!
        pres_c.post(reverse('institutions:college_create', kwargs={'inst_pk': self.inst.pk}), {
            'name': 'كلية الطب بدون ترخيص',
        })
        self.assertFalse(College.objects.filter(name='كلية الطب بدون ترخيص').exists())

        # College WITH Ministry license + link existing UNASSIGNED user as Dean + create NEW College Quality Officer (A1)!
        r_ok = pres_c.post(reverse('institutions:college_create', kwargs={'inst_pk': self.inst.pk}), {
            'name': 'كلية الطب البشري',
            'ministry_license_number': 'MOHE-COL-2026-77',
            'ministry_license_date': '2026-02-01',
            'ministry_license_file': self._pdf('med_col_lic.pdf'),
            'dean_mode': 'EXISTING',
            'dean_user_id': str(self.unassigned_user.pk),
            'qo_mode': 'CREATE_NEW',
            'qo_new_full_name': 'د. سارة الجودة',
            'qo_new_username': 'med_qo_new',
            'qo_new_email': 'sara.qo@saba.edu',
            'qo_new_password': 'password123',
        })
        self.assertEqual(r_ok.status_code, 302)

        col = College.objects.get(institution=self.inst, name='كلية الطب البشري')
        self.assertEqual(col.ministry_license_number, 'MOHE-COL-2026-77')
        self.assertEqual(
            pres_c.get(reverse('institutions:license_document', kwargs={'entity_type': 'college', 'pk': col.pk})).status_code,
            200,
        )

        # Existing UNASSIGNED user upgraded to COLLEGE_DEAN & linked!
        self.unassigned_user.refresh_from_db()
        self.assertEqual(col.dean_user, self.unassigned_user)
        self.assertEqual(self.unassigned_user.role, User.Roles.COLLEGE_DEAN)
        self.assertEqual(self.unassigned_user.institution, self.inst)
        self.assertEqual(self.unassigned_user.college, col)

        # Brand-new College Quality Officer created & IMMEDIATELY APPROVED + Admin notified (A1)!
        new_qo = User.objects.get(username='med_qo_new')
        self.assertEqual(col.quality_officer_user, new_qo)
        self.assertEqual(new_qo.role, User.Roles.COLLEGE_QUALITY_OFFICER)
        self.assertEqual(new_qo.approval_status, User.ApprovalStatus.APPROVED)
        self.assertTrue(new_qo.is_active)
        self.assertEqual(new_qo.institution, self.inst)
        self.assertEqual(new_qo.college, col)
        self.assertTrue(
            Notification.objects.filter(recipient=self.admin, title__icontains='إنشاء وتفعيل حساب').exists()
        )
