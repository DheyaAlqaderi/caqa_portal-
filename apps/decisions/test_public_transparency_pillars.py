from datetime import timedelta
from django.core.files.base import ContentFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import SystemConfiguration, User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationPressRelease,
    CouncilMeeting,
)
from apps.institutions.models import (
    AcademicProgram,
    College,
    Department,
    HigherEducationLicense,
    Institution,
)


class PublicTransparencyPillarsTestCase(TestCase):
    """
    Comprehensive automated verification for all 3 upgraded Public Transparency Pillars:
      1. Official Press Releases, Final Licenses & Student Warnings (/decisions/news/ + /print/)
      2. National Registry, 4th Tab, Unified Verification Engine & CSV Export (/registry/ + /export-csv/)
      3. Interactive Universities Directory & Public University Profile (/institutions/ & /registry/institutions/<pk>/)
    Strictly verifies public data safety: unpublished certificates and draft press releases NEVER leak!
    """

    def setUp(self):
        self.client = Client()
        today = timezone.localdate()

        # Configure official Council & MOHE SVG logos
        cfg = SystemConfiguration.get_solo()
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 60"><circle cx="30" cy="30" r="25" fill="#0b6848"/></svg>'
        cfg.council_logo.save('council_test.svg', ContentFile(svg_bytes), save=False)
        cfg.mohe_logo.save('mohe_test.svg', ContentFile(svg_bytes), save=False)
        cfg.save()

        # Users
        self.media_director = User.objects.create_user(
            username='media_pub_test',
            password='password123',
            first_name='طارق',
            last_name='الإعلامي',
            role=User.Roles.MEDIA_DIRECTOR,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.applicant = User.objects.create_user(
            username='inst_off_pub_test',
            password='password123',
            first_name='أحمد',
            last_name='الجودة',
            role=User.Roles.INSTITUTION_OFFICER,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        # Institutions with logos
        self.inst_pub = Institution.objects.create(
            name='جامعة صنعاء النموذجية',
            name_en='Model Sanaa University',
            code='MSU-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            decree_number='DEC-PUB-1970',
            governorate='أمانة العاصمة',
            city='صنعاء',
            official_email='info@msu.edu.ye',
            official_phone='777000111',
            president_name='أ.د. محمد القاسم',
            website='https://msu.edu.ye',
        )
        self.inst_pub.logo.save('msu_logo.svg', ContentFile(svg_bytes), save=True)

        self.inst_priv = Institution.objects.create(
            name='جامعة عدن الأهلية',
            name_en='Aden Private University',
            code='APU-02',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.SINGLE_COLLEGE,
            decree_number='DEC-PRIV-2015',
            governorate='عدن',
            city='عدن',
            official_email='info@apu.edu.ye',
            official_phone='777000222',
            president_name='أ.د. سالم باوزير',
        )

        self.college_eng = College.objects.create(
            institution=self.inst_pub,
            name='كلية الهندسة والحاسوب',
            dean_name='د. خالد المهندس',
        )
        self.college_eng.logo.save('eng_logo.svg', ContentFile(svg_bytes), save=True)

        self.dept_cs = Department.objects.create(
            college=self.college_eng,
            name='قسم علوم الحاسوب',
        )

        self.prog_cs = AcademicProgram.objects.create(
            college=self.college_eng,
            department=self.dept_cs,
            name='بكالوريوس هندسة البرمجيات',
            code='SWE-101',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
            ministry_approval_decree='MOHE-PROG-2020',
        )

        # Council Meeting
        self.meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-PUB-2026-01',
            meeting_date=today,
            chairperson_name='أ.د. رئيس المجلس',
        )

        # 1. Published Active Institutional Certificate + Published Press Release
        self.app_inst = AccreditationApplication.objects.create(
            application_number='APP-INST-PUB-01',
            track=AccreditationTrackType.INSTITUTIONAL,
            institution=self.inst_pub,
            applicant_user=self.applicant,
        )
        self.dec_inst = AccreditationDecision.objects.create(
            meeting=self.meeting,
            application=self.app_inst,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='CAQA-DEC-2026-101',
            decision_date=today,
            validity_years=5,
            start_date=today - timedelta(days=30),
            expiry_date=today + timedelta(days=1800),
            legal_justifications='استيفاء جميع المعايير الوطنية.',
        )
        self.cert_inst_pub = AccreditationCertificate.objects.create(
            decision=self.dec_inst,
            national_registry_code='YEM-CAQA-2026-PUB1',
            issue_date=today,
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
            is_published_in_registry=True,
        )
        self.pr_published = AccreditationPressRelease.objects.create(
            certificate=self.cert_inst_pub,
            decision=self.dec_inst,
            release_number='PR-CAQA-2026-0101',
            headline='إعلان رسمي: اعتماد جامعة صنعاء النموذجية مؤسسياً',
            summary='ملخص رسمي لمنح الاعتماد المؤسسي الكامل لمدة 5 سنوات.',
            full_body='النص الكامل للبيان الصحفي الموثق للجمهور والطلبة.',
            status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
            published_by=self.media_director,
            published_at=timezone.now(),
        )

        # 2. Published SUSPENDED Programmatic Certificate + Published Press Release (must trigger live red warning!)
        self.app_prog = AccreditationApplication.objects.create(
            application_number='APP-PROG-SUSP-02',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst_pub,
            college=self.college_eng,
            program=self.prog_cs,
            applicant_user=self.applicant,
        )
        self.dec_prog = AccreditationDecision.objects.create(
            meeting=self.meeting,
            application=self.app_prog,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='CAQA-DEC-2026-102',
            decision_date=today,
            validity_years=5,
            start_date=today - timedelta(days=100),
            expiry_date=today + timedelta(days=1500),
            legal_justifications='اعتماد برامجي.',
        )
        self.cert_prog_susp = AccreditationCertificate.objects.create(
            decision=self.dec_prog,
            national_registry_code='YEM-CAQA-2026-SUSP2',
            issue_date=today,
            status=AccreditationCertificate.CertificateStatus.SUSPENDED,
            revocation_reason='عدم استيفاء تجهيزات المعامل خلال المتابعة الدورية.',
            is_published_in_registry=True,
        )
        self.pr_suspended = AccreditationPressRelease.objects.create(
            certificate=self.cert_prog_susp,
            decision=self.dec_prog,
            release_number='PR-CAQA-2026-0102',
            headline='إعلان سابق: اعتماد برنامج هندسة البرمجيات',
            summary='ملخص الإعلان السابق.',
            full_body='تفاصيل الإعلان.',
            status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
            published_by=self.media_director,
            published_at=timezone.now(),
        )

        # 3. SECRET UNPUBLISHED Certificate + DRAFT Press Release (MUST NEVER LEAK TO PUBLIC!)
        self.app_secret = AccreditationApplication.objects.create(
            application_number='APP-SECRET-UNPUB-03',
            track=AccreditationTrackType.INSTITUTIONAL,
            institution=self.inst_priv,
            applicant_user=self.applicant,
        )
        self.dec_secret = AccreditationDecision.objects.create(
            meeting=self.meeting,
            application=self.app_secret,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='CAQA-DEC-SECRET-999',
            decision_date=today,
            validity_years=5,
            start_date=today,
            expiry_date=today + timedelta(days=1800),
            legal_justifications='قيد المراجعة قبل النشر.',
        )
        self.cert_unpublished = AccreditationCertificate.objects.create(
            decision=self.dec_secret,
            national_registry_code='YEM-CAQA-SECRET-999',
            issue_date=today,
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
            is_published_in_registry=False,
        )
        self.pr_draft = AccreditationPressRelease.objects.create(
            certificate=self.cert_unpublished,
            decision=self.dec_secret,
            release_number='PR-CAQA-DRAFT-999',
            headline='مسودة سرية لا يجوز ظهورها للجمهور',
            summary='مسودة غير منشورة.',
            full_body='محتوى سري.',
            status=AccreditationPressRelease.ReleaseStatus.DRAFT,
            authored_by=self.media_director,
        )

        # 4. Higher Education Licenses: Active FINAL, Active INITIAL (admission prohibited!), and REVOKED
        self.lic_final = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='MOHE-FINAL-2026-001',
            institution=self.inst_pub,
            college=self.college_eng,
            program=self.prog_cs,
            entity_type=HigherEducationLicense.EntityScope.BACHELOR_PROGRAM,
            entity_name='بكالوريوس الأمن السيبراني',
            issue_date=today,
            approved_seat_capacity=80,
            admissions_portal_code='PORTAL-CYB-80',
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        self.lic_initial = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.INITIAL,
            license_number='MOHE-INIT-2026-002',
            institution=self.inst_priv,
            entity_type=HigherEducationLicense.EntityScope.COLLEGE,
            entity_name='كلية الطب المقترحة (قيد التجهيز)',
            issue_date=today,
            expiry_date=today + timedelta(days=300),
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        self.lic_revoked = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='MOHE-REV-2026-003',
            institution=self.inst_priv,
            entity_type=HigherEducationLicense.EntityScope.BACHELOR_PROGRAM,
            entity_name='برنامج صيدلة مسحوب الترخيص',
            issue_date=today - timedelta(days=200),
            status=HigherEducationLicense.LicenseStatus.REVOKED,
            status_notes='مخالفة شروط الكادر الأكاديمي.',
        )

    def test_phase1_press_releases_tabs_filters_and_security(self):
        # Tab 1: Accreditation Press Releases
        resp = self.client.get(reverse('decisions:public_press_releases'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        # Published releases & logos appear
        self.assertIn('PR-CAQA-2026-0101', html)
        self.assertIn('YEM-CAQA-2026-PUB1', html)
        self.assertIn(self.inst_pub.logo_url, html)
        # Live warning banner appears for suspended certificate release
        self.assertIn('PR-CAQA-2026-0102', html)
        self.assertIn('تحديث لحظي من السجل الوطني', html)
        # Draft / unpublished NEVER leak
        self.assertNotIn('PR-CAQA-DRAFT-999', html)
        self.assertNotIn('YEM-CAQA-SECRET-999', html)
        self.assertNotIn('مسودة سرية لا يجوز ظهورها للجمهور', html)

        # Filter by validity=warning shows only suspended release
        resp_w = self.client.get(reverse('decisions:public_press_releases') + '?validity=warning')
        self.assertEqual(resp_w.status_code, 200)
        html_w = resp_w.content.decode('utf-8')
        self.assertIn('PR-CAQA-2026-0102', html_w)
        self.assertNotIn('PR-CAQA-2026-0101', html_w)

        # Tab 2: Final Active Ministerial Licenses
        resp_l = self.client.get(reverse('decisions:public_press_releases') + '?tab=licenses')
        self.assertEqual(resp_l.status_code, 200)
        html_l = resp_l.content.decode('utf-8')
        self.assertIn('MOHE-FINAL-2026-001', html_l)
        self.assertIn('PORTAL-CYB-80', html_l)
        self.assertIn('80 مقعداً', html_l)
        self.assertNotIn('MOHE-INIT-2026-002', html_l)
        self.assertNotIn('MOHE-REV-2026-003', html_l)

        # Tab 3: Student & Parent Warning Alerts
        resp_a = self.client.get(reverse('decisions:public_press_releases') + '?tab=alerts')
        self.assertEqual(resp_a.status_code, 200)
        html_a = resp_a.content.decode('utf-8')
        self.assertIn('YEM-CAQA-2026-SUSP2', html_a)
        self.assertIn('MOHE-REV-2026-003', html_a)
        self.assertIn('قانون الجامعات الأهلية رقم (13) لسنة 2005', html_a)

        # Printable Press Release View
        resp_print = self.client.get(reverse('decisions:public_press_release_print', args=[self.pr_published.pk]))
        self.assertEqual(resp_print.status_code, 200)
        self.assertIn('PR-CAQA-2026-0101', resp_print.content.decode('utf-8'))

        # Draft press release print view MUST return 404
        resp_draft_print = self.client.get(reverse('decisions:public_press_release_print', args=[self.pr_draft.pk]))
        self.assertEqual(resp_draft_print.status_code, 404)

    def test_phase2_national_registry_unified_verification_and_csv(self):
        # Main Registry Page
        resp = self.client.get(reverse('public_registry'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('YEM-CAQA-2026-PUB1', html)
        self.assertIn('PR-CAQA-2026-0101', html)
        self.assertNotIn('YEM-CAQA-SECRET-999', html)

        # Unified Verification (A): Published Accreditation Certificate -> Green
        resp_c = self.client.get(reverse('public_registry') + '?tab=verify&verify_code=YEM-CAQA-2026-PUB1')
        self.assertEqual(resp_c.status_code, 200)
        self.assertIn('شهادة اعتماد أكاديمي رسمية سارية ونافذة المفعول', resp_c.content.decode('utf-8'))

        # Unified Verification (B): Unpublished Certificate -> MUST NOT BE FOUND!
        resp_sec = self.client.get(reverse('public_registry') + '?tab=verify&verify_code=YEM-CAQA-SECRET-999')
        self.assertEqual(resp_sec.status_code, 200)
        self.assertIn('لم يتم العثور على أي شهادة اعتماد أو ترخيص مطابق', resp_sec.content.decode('utf-8'))

        # Unified Verification (C): Active FINAL License -> Green (admission permitted)
        resp_lf = self.client.get(reverse('public_registry') + '?tab=verify&verify_code=MOHE-FINAL-2026-001')
        self.assertEqual(resp_lf.status_code, 200)
        html_lf = resp_lf.content.decode('utf-8')
        self.assertIn('القبول والتسجيل مسموح قانوناً', html_lf)
        self.assertIn('PORTAL-CYB-80', html_lf)

        # Unified Verification (D): Active INITIAL License -> AMBER Law 13/2005 warning (admission prohibited!)
        resp_li = self.client.get(reverse('public_registry') + '?tab=verify&verify_code=MOHE-INIT-2026-002')
        self.assertEqual(resp_li.status_code, 200)
        html_li = resp_li.content.decode('utf-8')
        self.assertIn('يُحظر قبول أو تسجيل الطلبة حالياً', html_li)
        self.assertIn('قانون الجامعات الأهلية رقم 13 لسنة 2005', html_li)

        # Unified Verification (E): REVOKED License -> RED warning
        resp_lr = self.client.get(reverse('public_registry') + '?tab=verify&verify_code=MOHE-REV-2026-003')
        self.assertEqual(resp_lr.status_code, 200)
        self.assertIn('ترخيص مسحوب وملغى نهائياً', resp_lr.content.decode('utf-8'))

        # 4th Tab: Licenses & Warnings
        resp_tab4 = self.client.get(reverse('public_registry') + '?tab=licenses')
        self.assertEqual(resp_tab4.status_code, 200)
        html_t4 = resp_tab4.content.decode('utf-8')
        self.assertIn('MOHE-FINAL-2026-001', html_t4)
        self.assertIn('MOHE-REV-2026-003', html_t4)

        # CSV Export (UTF-8 BOM Excel-compatible, excludes unpublished & initial)
        resp_csv = self.client.get(reverse('public_registry_export_csv'))
        self.assertEqual(resp_csv.status_code, 200)
        self.assertIn('text/csv', resp_csv['Content-Type'])
        raw_csv = resp_csv.content.decode('utf-8-sig')
        self.assertTrue(resp_csv.content.startswith(b'\xef\xbb\xbf'))
        self.assertIn('YEM-CAQA-2026-PUB1', raw_csv)
        self.assertIn('MOHE-FINAL-2026-001', raw_csv)
        self.assertNotIn('YEM-CAQA-SECRET-999', raw_csv)
        self.assertNotIn('MOHE-INIT-2026-002', raw_csv)

    def test_phase3_universities_directory_and_public_profile(self):
        # Interactive Universities Directory (/institutions/)
        resp = self.client.get(reverse('institutions:list'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('جامعة صنعاء النموذجية', html)
        self.assertIn('جامعة عدن الأهلية', html)
        self.assertIn(self.inst_pub.logo_url, html)
        self.assertIn('YEM-CAQA-2026-PUB1', html)
        self.assertNotIn('YEM-CAQA-SECRET-999', html)

        # Filter by acc_status=accredited & governorate
        resp_f = self.client.get(reverse('institutions:list') + '?acc_status=accredited&governorate=أمانة+العاصمة')
        self.assertEqual(resp_f.status_code, 200)
        html_f = resp_f.content.decode('utf-8')
        self.assertIn('جامعة صنعاء النموذجية', html_f)
        self.assertNotIn('جامعة عدن الأهلية', html_f)

        # Public University Detail (/registry/institutions/<pk>/)
        resp_d = self.client.get(reverse('public_institution_detail', args=[self.inst_pub.pk]))
        self.assertEqual(resp_d.status_code, 200)
        html_d = resp_d.content.decode('utf-8')
        self.assertIn(self.inst_pub.logo_url, html_d)
        self.assertIn(self.college_eng.logo_url, html_d)
        self.assertIn('قسم علوم الحاسوب', html_d)
        self.assertIn('MOHE-FINAL-2026-001', html_d)
        self.assertIn('PR-CAQA-2026-0101', html_d)

        # Private institution public detail MUST NOT leak its unpublished cert or draft press release
        resp_d2 = self.client.get(reverse('public_institution_detail', args=[self.inst_priv.pk]))
        self.assertEqual(resp_d2.status_code, 200)
        html_d2 = resp_d2.content.decode('utf-8')
        self.assertNotIn('YEM-CAQA-SECRET-999', html_d2)
        self.assertNotIn('PR-CAQA-DRAFT-999', html_d2)
