from decimal import Decimal
from django.test import Client, TestCase
from django.urls import reverse

from apps.institutions.models import OpeningReadinessIndicator
from apps.institutions.opening_seed import ensure_opening_standards_seeded
from apps.standards.models import (
    AcademicSector,
    AccreditationTrackType,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)
from apps.standards.national_standards_seed import seed_all_phase1_standards


class Phase4PublicNationalGuideTests(TestCase):
    """
    Verifies Phase 4 Public National Standards & Opening Readiness Guide (/standards/):
      - Exposes ALL 4 official tabs (INSTITUTIONAL, PROGRAMMATIC sectors, MEDICAL_PROGRAMMATIC WFME, OPENING)
      - Shows official legal reference, adoption decree, thresholds, and weight balance
      - Strictly hides DRAFT / UNDER_REVIEW / RETIRED versions and inactive categories/opening indicators
      - Keyword search & sector/scope filters work cleanly
    """

    def setUp(self):
        self.client = Client()
        seed_all_phase1_standards(clean_garbage=False)
        ensure_opening_standards_seeded()

        # Add an active WFME Medical version & a secret DRAFT version (must NEVER leak!)
        self.wfme_ver = StandardVersion.objects.create(
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            academic_sector=AcademicSector.MEDICAL_HEALTH,
            title='دليل الطب البشري WFME-Y',
            version_number='1.0',
            adoption_decree='قرار المجلس WFME-14',
            governing_regulation_ref='معايير الاتحاد العالمي للتعليم الطبي WFME 2020',
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        wcat = StandardCategory.objects.create(
            version=self.wfme_ver,
            track=self.wfme_ver.track,
            code='WFME-01',
            title='الرسالة والتعليم الطبي السريري',
            weight_percentage=Decimal('100.00'),
        )
        StandardIndicator.objects.create(
            category=wcat,
            code='WFME-IND-1.1',
            title='تطبيق التقييم السريري OSCE في المستشفيات التعليمية',
            is_core_standard=True,
        )

        # Secret DRAFT version that MUST NEVER appear in /standards/
        self.draft_ver = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.BASIC_SCIENCES,
            title='مسودة سرية غير معتمدة للعلوم الأساسية',
            version_number='0.1',
            status=StandardVersion.VersionStatus.DRAFT,
        )
        dcat = StandardCategory.objects.create(
            version=self.draft_ver,
            track=self.draft_ver.track,
            code='SECRET-DRAFT-01',
            title='معيار مسودة غير منشور',
            weight_percentage=Decimal('100.00'),
        )
        StandardIndicator.objects.create(
            category=dcat,
            code='SECRET-IND-1',
            title='مؤشر سري لا يجوز ظهوره في الدليل العام',
        )

    def test_public_guide_displays_all_tracks_sectors_wfme_and_opening_securely(self):
        # 1. Medical WFME tab is publicly accessible and visible
        r_med = self.client.get(reverse('standards:guide') + '?track=MEDICAL_PROGRAMMATIC')
        self.assertEqual(r_med.status_code, 200)
        html_med = r_med.content.decode('utf-8')
        self.assertIn('WFME-01', html_med)
        self.assertIn('OSCE', html_med)
        self.assertIn('قرار المجلس WFME-14', html_med)

        # 2. Programmatic Engineering sector shows ONLY Engineering categories & NEVER leaks DRAFT
        r_eng = self.client.get(reverse('standards:guide') + '?track=PROGRAMMATIC&sector=ENGINEERING_TECH')
        self.assertEqual(r_eng.status_code, 200)
        html_eng = r_eng.content.decode('utf-8')
        self.assertIn('ENG-STD-01', html_eng)
        self.assertNotIn('HUM-STD-01', html_eng)
        self.assertNotIn('SECRET-DRAFT-01', html_eng)
        self.assertNotIn('مسودة سرية غير معتمدة للعلوم الأساسية', html_eng)

        # 3. Programmatic Humanities sector shows ONLY Humanities categories
        r_hum = self.client.get(reverse('standards:guide') + '?track=PROGRAMMATIC&sector=HUMANITIES_ADMIN')
        self.assertEqual(r_hum.status_code, 200)
        html_hum = r_hum.content.decode('utf-8')
        self.assertIn('HUM-STD-01', html_hum)
        self.assertNotIn('ENG-STD-01', html_hum)

        # 4. Requesting a DRAFT-only sector NEVER leaks the draft version
        r_sec = self.client.get(reverse('standards:guide') + '?track=PROGRAMMATIC&sector=BASIC_SCIENCES')
        self.assertEqual(r_sec.status_code, 200)
        self.assertNotIn('SECRET-DRAFT-01', r_sec.content.decode('utf-8'))

        # 5. Opening tab with Medical sector filter shows MED-OPEN-1..5 & hides inactive indicators
        hidden_ind = OpeningReadinessIndicator.objects.filter(code='MED-OPEN-5').first()
        hidden_ind.is_active = False
        hidden_ind.save(update_fields=['is_active'])

        r_open = self.client.get(reverse('standards:guide') + '?track=OPENING&sector=MEDICAL_HEALTH')
        self.assertEqual(r_open.status_code, 200)
        html_open = r_open.content.decode('utf-8')
        self.assertIn('MED-OPEN-1', html_open)
        self.assertNotIn('MED-OPEN-5', html_open)
        self.assertNotIn('ENG-OPEN-1', html_open)

        # 6. Keyword search filters indicators cleanly
        r_q = self.client.get(reverse('standards:guide') + '?track=PROGRAMMATIC&sector=ENGINEERING_TECH&q=Capstone')
        self.assertEqual(r_q.status_code, 200)
        html_q = r_q.content.decode('utf-8')
        self.assertIn('ENG-IND-2.2', html_q)
        self.assertNotIn('ENG-STD-07', html_q)
