"""
Stage 5 Comprehensive Test Suite:
Higher Education Licenses Vault (شهادات تراخيص التعليم العالي الأولية والنهائية)
& Central System Integration across Colleges, Departments, Programs, and Accreditation.
"""
from django.test import TestCase, Client
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts.models import User
from apps.institutions.models import (
    Institution,
    College,
    Department,
    AcademicProgram,
    OpeningRequest,
    HigherEducationLicense,
)
from apps.institutions.license_vault_views import (
    sync_opening_request_license,
    sync_opening_license_post_updates,
)
from apps.accreditation.models import AccreditationApplication
from apps.standards.models import AccreditationTrackType


class OpeningStage5LicensesVaultTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = 'password123'

        # Institutions A and B for multi-tenant isolation checks
        self.inst_a = Institution.objects.create(
            name='جامعة سبأ للعلوم والتكنولوجيا',
            code='SABA-ST',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='صنعاء',
            official_email='info@saba.edu.ye',
            official_phone='777000111',
            president_name='أ.د. رئيس جامعة سبأ',
        )
        self.inst_b = Institution.objects.create(
            name='جامعة عدن الأهلية',
            code='ADEN-PRV',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='عدن',
            official_email='info@aden-prv.edu.ye',
            official_phone='777000222',
            president_name='أ.د. رئيس جامعة عدن الأهلية',
        )

        self.col_a1 = College.objects.create(
            institution=self.inst_a,
            name='كلية الهندسة وتقنية المعلومات',
            establishment_year=2020,
        )
        self.col_a2 = College.objects.create(
            institution=self.inst_a,
            name='كلية الطب والعلوم الصحية',
            establishment_year=2021,
        )
        self.prog_a1 = AcademicProgram.objects.create(
            college=self.col_a1,
            name='بكالوريوس هندسة البرمجيات',
            code='SE-101',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        def make_user(username, role, inst=None, col=None):
            return User.objects.create_user(
                username=username,
                email=f'{username}@caqa.ye',
                password=self.password,
                first_name=username,
                role=role,
                approval_status=User.ApprovalStatus.APPROVED,
                is_active=True,
                institution=inst,
                college=col,
            )

        self.pres_a = make_user('pres_a', User.Roles.UNIVERSITY_PRESIDENT, self.inst_a)
        self.qo_inst_a = make_user('qo_inst_a', User.Roles.INSTITUTION_OFFICER, self.inst_a)
        self.dean_a1 = make_user('dean_a1', User.Roles.COLLEGE_DEAN, self.inst_a, self.col_a1)
        self.qo_col_a1 = make_user('qo_col_a1', User.Roles.COLLEGE_QUALITY_OFFICER, self.inst_a, self.col_a1)
        self.pres_b = make_user('pres_b', User.Roles.UNIVERSITY_PRESIDENT, self.inst_b)
        self.minister = make_user('minister_s5', User.Roles.MINISTER)
        self.mohe_sector = make_user('mohe_sector_s5', User.Roles.MOHE_EDUCATIONAL_SECTOR)
        self.secretary = make_user('secretary_s5', User.Roles.COUNCIL_SECRETARY)
        self.reviewer = make_user('reviewer_s5', User.Roles.EXTERNAL_REVIEWER)
        self.unassigned = make_user('unassigned_s5', User.Roles.UNASSIGNED)

        # Create sample licenses in Inst A (Col A1, Col A2, Inst-wide) and Inst B
        self.lic_a1_initial = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            license_number='INIT-SABA-2026-001',
            institution=self.inst_a,
            college=self.col_a1,
            entity_type=HigherEducationLicense.EntityScope.BACHELOR_PROGRAM,
            entity_name='بكالوريوس الأمن السيبراني (تجهيز أولي)',
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            is_verified_electronic=True,
            issued_by=self.minister,
        )
        self.lic_a1_final = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='FINAL-SABA-2026-101',
            institution=self.inst_a,
            college=self.col_a1,
            entity_type=HigherEducationLicense.EntityScope.BACHELOR_PROGRAM,
            entity_name='بكالوريوس الذكاء الاصطناعي',
            approved_seat_capacity=120,
            admissions_portal_code='UAP-2026-AI01',
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            is_verified_electronic=True,
            issued_by=self.minister,
        )
        self.lic_a1_revoked = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='REVOKED-SABA-2026-999',
            institution=self.inst_a,
            college=self.col_a1,
            entity_type=HigherEducationLicense.EntityScope.DEPARTMENT,
            entity_name='قسم ملغى',
            status=HigherEducationLicense.LicenseStatus.REVOKED,
            is_verified_electronic=True,
            issued_by=self.minister,
        )
        self.lic_a2_final = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='FINAL-SABA-MED-202',
            institution=self.inst_a,
            college=self.col_a2,
            entity_type=HigherEducationLicense.EntityScope.BACHELOR_PROGRAM,
            entity_name='بكالوريوس الصيدلة السريرية',
            approved_seat_capacity=80,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            is_verified_electronic=True,
            issued_by=self.minister,
        )
        self.lic_b_final = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='FINAL-ADEN-2026-501',
            institution=self.inst_b,
            entity_type=HigherEducationLicense.EntityScope.COLLEGE,
            entity_name='كلية العلوم الإدارية - عدن',
            approved_seat_capacity=200,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            is_verified_electronic=True,
            issued_by=self.minister,
        )

    def _login(self, user):
        self.client.force_login(user)

    def test_1_vault_rbac_and_strict_multi_tenant_college_isolation(self):
        vault_url = reverse('institutions:licenses_vault')

        # Unauthorized roles blocked (403)
        for bad_user in [self.reviewer, self.unassigned]:
            self._login(bad_user)
            resp = self.client.get(vault_url)
            self.assertEqual(resp.status_code, 403, f"Role {bad_user.role} must be blocked from Licenses Vault")

        # University President A sees ALL of Inst A (col_a1 + col_a2) but NOT Inst B
        self._login(self.pres_a)
        resp = self.client.get(vault_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.lic_a1_final.license_number)
        self.assertContains(resp, self.lic_a2_final.license_number)
        self.assertNotContains(resp, self.lic_b_final.license_number)
        # President A blocked from printing Inst B certificate
        resp_cross = self.client.get(reverse('institutions:license_certificate_print', args=[self.lic_b_final.pk]))
        self.assertEqual(resp_cross.status_code, 403)

        # College Dean A1 and College Quality Officer A1 see col_a1 ONLY (NOT col_a2, NOT inst_b)
        for col_user in [self.dean_a1, self.qo_col_a1]:
            self._login(col_user)
            resp = self.client.get(vault_url)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, self.lic_a1_final.license_number)
            self.assertContains(resp, self.lic_a1_initial.license_number)
            self.assertNotContains(resp, self.lic_a2_final.license_number)
            self.assertNotContains(resp, self.lic_b_final.license_number)
            # Blocked from printing col_a2 certificate
            r_other_col = self.client.get(reverse('institutions:license_certificate_print', args=[self.lic_a2_final.pk]))
            self.assertEqual(r_other_col.status_code, 403)
            # Allowed to print own college certificate
            r_own_col = self.client.get(reverse('institutions:license_certificate_print', args=[self.lic_a1_final.pk]))
            self.assertEqual(r_own_col.status_code, 200)

        # Public QR verification works WITHOUT login and clearly distinguishes Initial vs Final
        self.client.logout()
        r_pub_final = self.client.get(reverse('institutions:license_public_verify', args=[self.lic_a1_final.verification_uuid]))
        self.assertEqual(r_pub_final.status_code, 200)
        self.assertContains(r_pub_final, self.lic_a1_final.license_number)
        self.assertContains(r_pub_final, 'ترخيص نهائي موثّق وسارٍ')

        r_pub_init = self.client.get(reverse('institutions:license_public_verify', args=[self.lic_a1_initial.verification_uuid]))
        self.assertEqual(r_pub_init.status_code, 200)
        self.assertContains(r_pub_init, 'محظور القبول')

    def test_2_legacy_archive_upload_security_and_ministry_verification(self):
        archive_url = reverse('institutions:license_archive_create')
        self._login(self.pres_a)

        # Security check: reject dangerous .exe upload
        bad_file = SimpleUploadedFile('malware.exe', b'MZ...', content_type='application/octet-stream')
        self.client.post(archive_url, {
            'license_type': HigherEducationLicense.LicenseType.FINAL,
            'license_number': 'LEGACY-BAD-001',
            'entity_type': HigherEducationLicense.EntityScope.COLLEGE,
            'entity_name': 'كلية اختبار',
            'license_document_file': bad_file,
        })
        self.assertFalse(HigherEducationLicense.objects.filter(license_number='LEGACY-BAD-001').exists())

        # Valid legacy PDF upload -> saved with is_verified_electronic=False
        good_pdf = SimpleUploadedFile('decree_2019.pdf', b'%PDF-1.4 valid content', content_type='application/pdf')
        self.client.post(archive_url, {
            'license_type': HigherEducationLicense.LicenseType.FINAL,
            'license_number': 'LEGACY-SABA-2019-055',
            'entity_type': HigherEducationLicense.EntityScope.COLLEGE,
            'entity_name': 'كلية العلوم الإدارية',
            'approved_seat_capacity': '150',
            'license_document_file': good_pdf,
        })
        archived = HigherEducationLicense.objects.get(license_number='LEGACY-SABA-2019-055')
        self.assertFalse(archived.is_verified_electronic)
        self.assertEqual(archived.institution_id, self.inst_a.id)

        # President CANNOT self-verify (403)
        verify_url = reverse('institutions:license_verify_electronic', args=[archived.pk])
        r_self_verify = self.client.post(verify_url)
        self.assertEqual(r_self_verify.status_code, 403)

        # Ministry Educational Sector CAN electronically verify it
        self._login(self.mohe_sector)
        r_mohe_verify = self.client.post(verify_url)
        self.assertEqual(r_mohe_verify.status_code, 302)
        archived.refresh_from_db()
        self.assertTrue(archived.is_verified_electronic)
        self.assertEqual(archived.issued_by_id, self.mohe_sector.id)

    def test_3_central_system_integration_blocks_initial_and_links_final_licenses(self):
        # A) College Creation: selecting INITIAL license MUST BE BLOCKED!
        self._login(self.pres_a)
        col_create_url = reverse('institutions:college_create', args=[self.inst_a.pk])
        self.client.post(col_create_url, {
            'name': 'كلية محظورة بترخيص أولي',
            'selected_license_id': str(self.lic_a1_initial.pk),
        })
        self.assertFalse(College.objects.filter(name='كلية محظورة بترخيص أولي').exists())

        # B) College Creation: passing INITIAL license number as electronic_license_ref MUST BE BLOCKED!
        self.client.post(col_create_url, {
            'name': 'كلية محظورة برقم أولي',
            'electronic_license_ref': self.lic_a1_initial.license_number,
        })
        self.assertFalse(College.objects.filter(name='كلية محظورة برقم أولي').exists())

        # C) College Creation: selecting REVOKED final license MUST BE BLOCKED!
        self.client.post(col_create_url, {
            'name': 'كلية بترخيص مسحوب',
            'selected_license_id': str(self.lic_a1_revoked.pk),
        })
        self.assertFalse(College.objects.filter(name='كلية بترخيص مسحوب').exists())

        # D) College Creation: selecting ACTIVE FINAL license from vault SUCCEEDS & sets linked_license!
        self.client.post(col_create_url, {
            'name': 'كلية الحاسوب والذكاء الاصطناعي',
            'selected_license_id': str(self.lic_a1_final.pk),
        })
        created_col = College.objects.get(name='كلية الحاسوب والذكاء الاصطناعي')
        self.assertEqual(created_col.linked_license_id, self.lic_a1_final.pk)
        self.assertEqual(created_col.ministry_license_number, self.lic_a1_final.license_number)

        # E) Department & Program Creation by College Quality Officer using ACTIVE FINAL vault license SUCCEEDS!
        self._login(self.qo_col_a1)
        dept_url = reverse('institutions:department_create', args=[self.col_a1.pk])
        self.client.post(dept_url, {
            'name': 'قسم الذكاء الاصطناعي',
            'selected_license_id': str(self.lic_a1_final.pk),
        })
        created_dept = Department.objects.get(college=self.col_a1, name='قسم الذكاء الاصطناعي')
        self.assertEqual(created_dept.linked_license_id, self.lic_a1_final.pk)

        prog_url = reverse('institutions:program_create', args=[self.col_a1.pk])
        self.client.post(prog_url, {
            'name': 'بكالوريوس علم البيانات',
            'code': 'DS-2026',
            'selected_license_id': str(self.lic_a1_final.pk),
        })
        created_prog = AcademicProgram.objects.get(college=self.col_a1, name='بكالوريوس علم البيانات')
        self.assertEqual(created_prog.linked_license_id, self.lic_a1_final.pk)

        # F) Accreditation Application Creation: INITIAL license MUST BE BLOCKED, ACTIVE FINAL SUCCEEDS!
        app_create_url = reverse('accreditation:application_create')
        self.client.post(app_create_url, {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': str(self.prog_a1.pk),
            'academic_year': '2026/2027',
            'selected_license_id': str(self.lic_a1_initial.pk),
            'save_draft': '1',
        })
        self.assertEqual(AccreditationApplication.objects.count(), 0)

        self.client.post(app_create_url, {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': str(self.prog_a1.pk),
            'academic_year': '2026/2027',
            'selected_license_id': str(self.lic_a1_final.pk),
            'save_draft': '1',
        })
        self.assertEqual(AccreditationApplication.objects.count(), 1)
        app = AccreditationApplication.objects.first()
        self.assertEqual(app.linked_license_id, self.lic_a1_final.pk)

    def test_4_opening_cycle_auto_sync_supersedes_initial_and_syncs_status(self):
        opening_req = OpeningRequest.objects.create(
            request_number='OPEN-SYNC-2026-0001',
            institution=self.inst_a,
            target_college=self.col_a1,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            proposed_name='بكالوريوس هندسة الروبوتات',
            proposed_capacity=60,
            submitted_by=self.qo_inst_a,
            initial_license_number='INIT-AUTO-2026-01',
            initial_license_date=timezone.localdate(),
            initial_licensed_by=self.minister,
            initial_licensed_at=timezone.now(),
        )

        # Step 1: Initial License auto-synced
        init_lic = sync_opening_request_license(
            opening_req, HigherEducationLicense.LicenseType.INITIAL, actor=self.minister
        )
        self.assertEqual(init_lic.license_type, HigherEducationLicense.LicenseType.INITIAL)
        self.assertEqual(init_lic.status, HigherEducationLicense.LicenseStatus.ACTIVE)
        self.assertFalse(init_lic.is_usable_for_academic_operations)

        # Step 2: Final License auto-synced -> supersedes Initial License!
        opening_req.ministerial_license_number = 'FINAL-AUTO-2026-01'
        opening_req.ministerial_license_date = timezone.localdate()
        opening_req.approved_seat_capacity = 75
        opening_req.licensed_by = self.minister
        opening_req.licensed_at = timezone.now()
        opening_req.stage = OpeningRequest.Stage.STAGE_6_LICENSED
        opening_req.save()

        final_lic = sync_opening_request_license(
            opening_req, HigherEducationLicense.LicenseType.FINAL, actor=self.minister
        )
        init_lic.refresh_from_db()
        self.assertEqual(init_lic.status, HigherEducationLicense.LicenseStatus.SUPERSEDED_BY_FINAL)
        self.assertEqual(final_lic.license_type, HigherEducationLicense.LicenseType.FINAL)
        self.assertEqual(final_lic.approved_seat_capacity, 75)
        self.assertTrue(final_lic.is_usable_for_academic_operations)

        # Step 3: Post-license admissions activation & suspension sync cleanly
        opening_req.admissions_portal_code = 'UAP-ROB-2026'
        opening_req.license_status = OpeningRequest.LicenseStatus.ADMISSIONS_SUSPENDED
        opening_req.license_status_reason = 'تعليق مؤقت لتحديث معمل الروبوتات'
        opening_req.save()

        sync_opening_license_post_updates(opening_req)
        final_lic.refresh_from_db()
        self.assertEqual(final_lic.admissions_portal_code, 'UAP-ROB-2026')
        self.assertEqual(final_lic.status, HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED)
        self.assertFalse(final_lic.is_usable_for_academic_operations)
