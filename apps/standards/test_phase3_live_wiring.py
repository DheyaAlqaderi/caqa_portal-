from datetime import date
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType
from apps.decisions.models import CouncilPolicy
from apps.institutions.models import (
    AcademicProgram,
    College,
    HigherEducationLicense,
    Institution,
    OpeningRequest,
)
from apps.standards.models import (
    AcademicSector,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)
from apps.standards.national_standards_seed import seed_all_phase1_standards


class Phase3LiveStandardsWiringTests(TestCase):
    """
    Verifies Phase 3 Live Operational Integration:
      1. Publishing/enforcing a ratified CouncilPolicy with linked_standard_version automatically
         activates that StandardVersion (copying ministerial decree + effective date) & retires previous active version.
      2. AccreditationApplication auto-resolves the exact disciplinary StandardVersion (Engineering vs Humanities)
         and strictly isolates get_applicable_categories() / get_applicable_indicators() to that version.
      3. OpeningRequest with academic_sector auto-generates tailored disciplinary readiness indicators
         (Medical +5, Engineering +4, Humanities +4) alongside entity-level baseline indicators.
    """

    def setUp(self):
        self.minister = User.objects.create_user(
            username='min_p3',
            password='password123',
            first_name='معالي الوزير',
            role=User.Roles.MINISTER,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.inst = Institution.objects.create(
            name='جامعة اختبار الربط الحي',
            code='LIVE-U1',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='صنعاء',
            official_email='live@u.edu.ye',
            official_phone='777123456',
            president_name='أ.د. الرئيس',
        )
        self.col_eng = College.objects.create(institution=self.inst, name='كلية الهندسة')
        self.col_hum = College.objects.create(institution=self.inst, name='كلية الآداب')

        self.prog_eng = AcademicProgram.objects.create(
            college=self.col_eng,
            name='بكالوريوس الهندسة المدنية',
            code='CIV-101',
            academic_sector=AcademicSector.ENGINEERING_TECH,
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )
        self.prog_hum = AcademicProgram.objects.create(
            college=self.col_hum,
            name='بكالوريوس اللغة العربية',
            code='ARB-101',
            academic_sector=AcademicSector.HUMANITIES_ADMIN,
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )
        self.inst_officer = User.objects.create_user(
            username='io_p3',
            password='password123',
            first_name='مسؤول الجودة',
            role=User.Roles.INSTITUTION_OFFICER,
            institution=self.inst,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.uni_pres = User.objects.create_user(
            username='pres_p3',
            password='password123',
            first_name='رئيس الجامعة',
            role=User.Roles.UNIVERSITY_PRESIDENT,
            institution=self.inst,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_policy_enforcement_auto_activates_linked_standard_version_and_retires_old(self):
        v1 = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            title='دليل هندسي v1',
            version_number='1.0',
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        v2 = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            title='دليل هندسي v2',
            version_number='2.0',
            status=StandardVersion.VersionStatus.APPROVED,
        )
        StandardCategory.objects.create(
            version=v2, track=v2.track, code='EV2-01', title='معيار شامل', weight_percentage=Decimal('100.00')
        )

        pol = CouncilPolicy.objects.create(
            title='قرار وزاري باعتماد دليل المعايير الهندسية v2',
            policy_type=CouncilPolicy.PolicyType.ACCREDITATION_STANDARDS,
            version_number='2.0',
            summary='اعتماد الإصدار الثاني للدليل الهندسي.',
            status=CouncilPolicy.RatificationStatus.RATIFIED,
            ministerial_decree_number='MOHE-DEC-2026-555',
            effective_date=date(2026, 4, 1),
            linked_standard_version=v2,
            ratified_by=self.minister,
        )

        r = self._client(self.minister).post(reverse('decisions:policy_publish_enforce', args=[pol.pk]))
        self.assertEqual(r.status_code, 302)

        v1.refresh_from_db()
        v2.refresh_from_db()
        self.assertEqual(v2.status, StandardVersion.VersionStatus.ACTIVE)
        self.assertEqual(v2.adoption_decree, 'MOHE-DEC-2026-555')
        self.assertEqual(v2.effective_date, date(2026, 4, 1))
        self.assertEqual(v1.status, StandardVersion.VersionStatus.RETIRED)
        self.assertTrue(v1.is_locked)

    def test_accreditation_applications_strictly_resolve_and_isolate_disciplinary_versions(self):
        seed_all_phase1_standards(clean_garbage=False)

        lic_eng = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='LIC-ENG-P3',
            institution=self.inst,
            college=self.col_eng,
            program=self.prog_eng,
            entity_name=self.prog_eng.name,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        lic_hum = HigherEducationLicense.objects.create(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            license_number='LIC-HUM-P3',
            institution=self.inst,
            college=self.col_hum,
            program=self.prog_hum,
            entity_name=self.prog_hum.name,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )

        io_c = self._client(self.inst_officer)
        r1 = io_c.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': str(self.prog_eng.pk),
            'academic_year': '2026/2027',
            'selected_license_id': str(lic_eng.pk),
            'save_draft': '1',
        })
        self.assertEqual(r1.status_code, 302)
        app_eng = AccreditationApplication.objects.get(program=self.prog_eng)

        r2 = io_c.post(reverse('accreditation:application_create'), {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'program': str(self.prog_hum.pk),
            'academic_year': '2026/2027',
            'selected_license_id': str(lic_hum.pk),
            'save_draft': '1',
        })
        self.assertEqual(r2.status_code, 302)
        app_hum = AccreditationApplication.objects.get(program=self.prog_hum)

        # Verify exact version binding
        self.assertEqual(app_eng.standard_version.academic_sector, AcademicSector.ENGINEERING_TECH)
        self.assertEqual(app_hum.standard_version.academic_sector, AcademicSector.HUMANITIES_ADMIN)

        # Verify ZERO cross-sector bleed in get_applicable_categories / get_applicable_indicators
        eng_cat_codes = set(app_eng.get_applicable_categories().values_list('code', flat=True))
        hum_cat_codes = set(app_hum.get_applicable_categories().values_list('code', flat=True))
        self.assertEqual(len(eng_cat_codes), 8)
        self.assertEqual(len(hum_cat_codes), 8)
        self.assertTrue(all(c.startswith('ENG-') for c in eng_cat_codes))
        self.assertTrue(all(c.startswith('HUM-') for c in hum_cat_codes))
        self.assertEqual(app_eng.get_applicable_indicators().count(), 16)
        self.assertEqual(app_hum.get_applicable_indicators().count(), 16)

    def test_opening_request_auto_populates_sector_specific_readiness_indicators(self):
        pres_c = self._client(self.uni_pres)
        pdf = SimpleUploadedFile('decree.pdf', b'%PDF-1.4 sample', content_type='application/pdf')

        r_med = pres_c.post(reverse('institutions:opening_create'), {
            'entity_type': OpeningRequest.EntityType.COLLEGE,
            'academic_sector': AcademicSector.MEDICAL_HEALTH,
            'proposed_name': 'كلية الطب البشري الجديدة',
            'proposed_code': 'MED-NEW',
            'proposed_capacity': '100',
            'academic_year': '2026/2027',
            'university_council_decree_file': pdf,
        })
        self.assertEqual(r_med.status_code, 302)
        med_req = OpeningRequest.objects.get(proposed_name='كلية الطب البشري الجديدة')
        self.assertEqual(med_req.academic_sector, AcademicSector.MEDICAL_HEALTH)
        med_codes = set(med_req.indicator_responses.values_list('indicator__code', flat=True))
        # 26 baseline college indicators + 5 medical indicators = 31
        self.assertEqual(len(med_codes), 31)
        self.assertIn('MED-OPEN-1', med_codes)
        self.assertIn('MED-OPEN-5', med_codes)
        self.assertNotIn('ENG-OPEN-1', med_codes)

        r_eng = pres_c.post(reverse('institutions:opening_create'), {
            'entity_type': OpeningRequest.EntityType.BACHELOR_PROGRAM,
            'target_college_id': str(self.col_eng.pk),
            'academic_sector': AcademicSector.ENGINEERING_TECH,
            'proposed_name': 'بكالوريوس هندسة الميكاترونكس',
            'proposed_code': 'MEC-NEW',
            'degree_level': AcademicProgram.DegreeLevel.BACHELOR,
            'proposed_capacity': '60',
            'academic_year': '2026/2027',
        })
        self.assertEqual(r_eng.status_code, 302)
        eng_req = OpeningRequest.objects.get(proposed_name='بكالوريوس هندسة الميكاترونكس')
        eng_codes = set(eng_req.indicator_responses.values_list('indicator__code', flat=True))
        # 23 baseline bachelor program indicators + 4 engineering indicators = 27
        self.assertEqual(len(eng_codes), 27)
        self.assertIn('ENG-OPEN-1', eng_codes)
        self.assertNotIn('MED-OPEN-1', eng_codes)
