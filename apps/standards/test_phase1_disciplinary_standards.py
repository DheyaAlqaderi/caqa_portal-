from decimal import Decimal
from django.db import IntegrityError
from django.test import TestCase

from apps.institutions.models import OpeningReadinessIndicator, OpeningRequest
from apps.institutions.opening_seed import (
    ensure_opening_standards_seeded,
    get_indicators_for_entity_type,
)
from apps.standards.models import (
    AcademicSector,
    AccreditationTrackType,
    StandardCategory,
    StandardVersion,
)
from apps.standards.national_standards_seed import seed_all_phase1_standards


class Phase1DisciplinaryStandardsTestCase(TestCase):
    """
    Verifies Phase 1 of the National Standards & Indicators Restructuring:
      - AcademicSector enum across StandardVersion, AcademicProgram, OpeningReadinessIndicator, OpeningRequest
      - Fixed unique_together=('version', 'code') permitting multiple versions/disciplines in same track
      - Idempotent seeding of Engineering, Humanities, Allied Health, and Postgraduate guides (all = 100.00%)
      - StandardVersion.resolve_active_for(track, academic_sector) accuracy & GENERAL fallback
      - Sector-tailored Opening Readiness Indicators (Medical +5, Engineering +4, Humanities +4)
    """

    def test_seed_is_idempotent_and_all_guides_total_100_percent(self):
        res1 = seed_all_phase1_standards(clean_garbage=True)
        self.assertEqual(res1['created_versions'], 4)
        self.assertEqual(res1['created_categories'], 32)
        self.assertEqual(res1['created_indicators'], 64)

        # Second run creates zero duplicates
        res2 = seed_all_phase1_standards(clean_garbage=True)
        self.assertEqual(res2['created_versions'], 0)
        self.assertEqual(res2['created_categories'], 0)
        self.assertEqual(res2['created_indicators'], 0)

        for ver in StandardVersion.objects.all():
            self.assertEqual(ver.total_weight, Decimal('100.00'), f"Unbalanced version: {ver}")
            self.assertTrue(ver.is_weight_balanced)

    def test_unique_together_allows_same_code_in_different_versions(self):
        v1 = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            title='دليل هندسي إصدار 1',
            version_number='1.0',
            status=StandardVersion.VersionStatus.RETIRED,
        )
        v2 = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            title='دليل هندسي إصدار 2',
            version_number='2.0',
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        # Same track AND same code allowed across different versions!
        StandardCategory.objects.create(version=v1, track=v1.track, code='STD-01', title='الرسالة v1', weight_percentage=Decimal('100.00'))
        StandardCategory.objects.create(version=v2, track=v2.track, code='STD-01', title='الرسالة v2', weight_percentage=Decimal('100.00'))

        # Duplicate within SAME version still rejected
        with self.assertRaises(IntegrityError):
            StandardCategory.objects.create(version=v2, track=v2.track, code='STD-01', title='مكرر', weight_percentage=Decimal('10.00'))

    def test_resolve_active_version_by_sector_and_fallback(self):
        seed_all_phase1_standards(clean_garbage=False)
        gen = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.GENERAL,
            title='الدليل البرامجي العام',
            version_number='2.0',
            status=StandardVersion.VersionStatus.ACTIVE,
        )

        eng = StandardVersion.resolve_active_for(AccreditationTrackType.PROGRAMMATIC, AcademicSector.ENGINEERING_TECH)
        self.assertEqual(eng.academic_sector, AcademicSector.ENGINEERING_TECH)

        hum = StandardVersion.resolve_active_for(AccreditationTrackType.PROGRAMMATIC, AcademicSector.HUMANITIES_ADMIN)
        self.assertEqual(hum.academic_sector, AcademicSector.HUMANITIES_ADMIN)

        hlt = StandardVersion.resolve_active_for(AccreditationTrackType.PROGRAMMATIC, AcademicSector.MEDICAL_HEALTH)
        self.assertEqual(hlt.academic_sector, AcademicSector.MEDICAL_HEALTH)

        pg = StandardVersion.resolve_active_for(AccreditationTrackType.PROGRAMMATIC, AcademicSector.POSTGRADUATE)
        self.assertEqual(pg.academic_sector, AcademicSector.POSTGRADUATE)

        # BASIC_SCIENCES has no dedicated guide yet -> falls back cleanly to GENERAL
        sci = StandardVersion.resolve_active_for(AccreditationTrackType.PROGRAMMATIC, AcademicSector.BASIC_SCIENCES)
        self.assertEqual(sci.pk, gen.pk)

    def test_opening_readiness_indicators_tailored_by_sector(self):
        ensure_opening_standards_seeded()
        base_college = get_indicators_for_entity_type(OpeningRequest.EntityType.COLLEGE)
        med_college = get_indicators_for_entity_type(OpeningRequest.EntityType.COLLEGE, AcademicSector.MEDICAL_HEALTH)
        eng_college = get_indicators_for_entity_type(OpeningRequest.EntityType.COLLEGE, AcademicSector.ENGINEERING_TECH)
        hum_college = get_indicators_for_entity_type(OpeningRequest.EntityType.COLLEGE, AcademicSector.HUMANITIES_ADMIN)

        # Exact backward-compatible baseline count: 21 core + 5 college = 26
        self.assertEqual(base_college.count(), 26)
        # Sector-specific additions
        self.assertEqual(med_college.count(), 26 + 5)
        self.assertEqual(eng_college.count(), 26 + 4)
        self.assertEqual(hum_college.count(), 26 + 4)

        med_codes = set(med_college.values_list('code', flat=True))
        self.assertIn('MED-OPEN-1', med_codes)
        self.assertNotIn('ENG-OPEN-1', med_codes)
        self.assertNotIn('HUM-OPEN-1', med_codes)
