from decimal import Decimal
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType
from apps.decisions.models import CouncilPolicy
from apps.institutions.models import Institution, OpeningReadinessIndicator, OpeningReadinessStandard
from apps.institutions.opening_seed import ensure_opening_standards_seeded
from apps.standards.models import (
    AcademicSector,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)


class Phase2StandardsGovernanceRBACTests(TestCase):
    """
    Verifies Phase 2 Unified Standards Management & Sovereign Governance Lifecycle:
      1. Strict RBAC separation (Author vs Legal Review vs Council Approve vs Ministerial Activate)
      2. New versions ALWAYS start as DRAFT (never instant ACTIVE)
      3. Weight <= 100% guard on create/edit & Weight == 100.00% hard gate before review/activation
      4. Version Lock/Freeze protection when locked or linked to applications + Deep Clone to new DRAFT
      5. Unified Opening Readiness Standards & Indicators management inside /standards/manage/
    """

    def setUp(self):
        def _mk(username, role):
            return User.objects.create_user(
                username=username,
                password='password123',
                first_name=username,
                role=role,
                approval_status=User.ApprovalStatus.APPROVED,
            )

        self.dg_quality = _mk('dgq_std2', User.Roles.DG_QUALITY)
        self.legal = _mk('legal_std2', User.Roles.LEGAL_DIRECTOR)
        self.board_member = _mk('bm_std2', User.Roles.BOARD_MEMBER)
        self.chairman = _mk('chair_std2', User.Roles.COUNCIL_CHAIRMAN)
        self.minister = _mk('min_std2', User.Roles.MINISTER)
        self.finance = _mk('fin_std2', User.Roles.DG_FINANCE_ADMIN)
        self.inst_officer = _mk('io_std2', User.Roles.INSTITUTION_OFFICER)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_rbac_separation_and_full_4_stage_governance_lifecycle(self):
        # 1. Unauthorized roles blocked with 403
        self.assertEqual(self._client(self.finance).get(reverse('standards:manage_dashboard')).status_code, 403)
        self.assertEqual(self._client(self.inst_officer).get(reverse('standards:manage_dashboard')).status_code, 403)

        # 2. Board member can VIEW dashboard but CANNOT create version or categories
        bm_c = self._client(self.board_member)
        self.assertEqual(bm_c.get(reverse('standards:manage_dashboard')).status_code, 200)
        self.assertEqual(bm_c.post(reverse('standards:version_create'), {'track': 'PROGRAMMATIC', 'title': 'x'}).status_code, 403)

        # 3. DG_QUALITY creates a new Engineering v2.0 -> MUST start as DRAFT!
        q_c = self._client(self.dg_quality)
        old_active = StandardVersion.objects.create(
            track=AccreditationTrackType.PROGRAMMATIC,
            academic_sector=AcademicSector.ENGINEERING_TECH,
            title='دليل هندسي قديم',
            version_number='1.0',
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        r_ver = q_c.post(reverse('standards:version_create'), {
            'track': AccreditationTrackType.PROGRAMMATIC,
            'academic_sector': AcademicSector.ENGINEERING_TECH,
            'title': 'دليل هندسي محدث',
            'version_number': '2.0',
            'passing_score_threshold': '75.00',
            'conditional_score_threshold': '60.00',
            'require_all_core_standards': 'on',
        })
        self.assertEqual(r_ver.status_code, 302)
        ver = StandardVersion.objects.get(title='دليل هندسي محدث')
        self.assertEqual(ver.status, StandardVersion.VersionStatus.DRAFT)

        # 4. Add Category 1 (60%)
        q_c.post(reverse('standards:category_create'), {
            'version_id': str(ver.pk),
            'code': 'E2-STD-01',
            'title': 'معيار أول',
            'weight_percentage': '60.00',
            'order': '1',
        })
        self.assertEqual(ver.total_weight, Decimal('60.00'))

        # 5. Adding Category 2 with 50% (> 100%) is REJECTED!
        q_c.post(reverse('standards:category_create'), {
            'version_id': str(ver.pk),
            'code': 'E2-STD-02',
            'title': 'معيار زائد عن 100%',
            'weight_percentage': '50.00',
            'order': '2',
        })
        self.assertFalse(StandardCategory.objects.filter(version=ver, code='E2-STD-02').exists())

        # 6. Submitting for review at 60% (< 100%) is BLOCKED (stays DRAFT)
        q_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'submit_review'})
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.DRAFT)

        # 7. Add Category 2 with 40% -> total weight == 100.00% -> submit_review SUCCEEDS!
        q_c.post(reverse('standards:category_create'), {
            'version_id': str(ver.pk),
            'code': 'E2-STD-02',
            'title': 'معيار ثانٍ مكمل',
            'weight_percentage': '40.00',
            'order': '2',
        })
        self.assertTrue(ver.is_weight_balanced)
        q_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'submit_review'})
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.UNDER_REVIEW)

        # 8. DG_QUALITY CANNOT council-approve (403); LEGAL can return to draft, then re-submit
        self.assertEqual(
            q_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'council_approve'}).status_code,
            403,
        )
        leg_c = self._client(self.legal)
        leg_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'return_draft', 'note': 'مراجعة صياغة'})
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.DRAFT)
        q_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'submit_review'})

        # 9. Chairman approves UNDER_REVIEW -> APPROVED
        chair_c = self._client(self.chairman)
        chair_c.post(reverse('standards:version_transition', args=[ver.pk]), {'action': 'council_approve'})
        ver.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.APPROVED)

        # 10. Minister activates APPROVED -> ACTIVE (retires old_active automatically!)
        min_c = self._client(self.minister)
        min_c.post(reverse('standards:version_transition', args=[ver.pk]), {
            'action': 'activate',
            'adoption_decree': 'قرار وزاري رقم (99) لسنة 2026م',
            'retire_previous': '1',
        })
        ver.refresh_from_db()
        old_active.refresh_from_db()
        self.assertEqual(ver.status, StandardVersion.VersionStatus.ACTIVE)
        self.assertEqual(ver.adoption_decree, 'قرار وزاري رقم (99) لسنة 2026م')
        self.assertEqual(old_active.status, StandardVersion.VersionStatus.RETIRED)
        self.assertTrue(old_active.is_locked)

    def test_version_lock_protection_and_deep_clone(self):
        ver = StandardVersion.objects.create(
            track=AccreditationTrackType.INSTITUTIONAL,
            academic_sector=AcademicSector.GENERAL,
            title='دليل مؤسسي مقفول بطلب',
            version_number='1.0',
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        cat = StandardCategory.objects.create(
            version=ver, track=ver.track, code='LK-01', title='معيار 1', weight_percentage=Decimal('100.00')
        )
        ind = StandardIndicator.objects.create(category=cat, code='LK-IND-1', title='مؤشر 1', is_core_standard=True)

        inst = Institution.objects.create(
            name='جامعة اختبار القفل',
            code='LOCK-U1',
            governorate='صنعاء',
            official_email='a@b.com',
            official_phone='777111222',
            president_name='رئيس',
        )
        AccreditationApplication.objects.create(
            application_number='APP-LOCK-01',
            track=AccreditationTrackType.INSTITUTIONAL,
            institution=inst,
            standard_version=ver,
            applicant_user=self.inst_officer,
        )

        # Version is now effectively locked because it has a linked application!
        self.assertTrue(ver.is_effectively_locked)
        q_c = self._client(self.dg_quality)
        self.assertEqual(q_c.post(reverse('standards:category_edit', args=[cat.pk]), {'title': 'تعديل غير مسموح'}).status_code, 403)
        self.assertEqual(q_c.post(reverse('standards:indicator_edit', args=[ind.pk]), {'title': 'تعديل'}).status_code, 403)
        self.assertEqual(q_c.post(reverse('standards:category_delete', args=[cat.pk])).status_code, 403)

        # Deep clone creates an editable DRAFT v2.0 with all categories & indicators copied!
        r_clone = q_c.post(reverse('standards:version_clone', args=[ver.pk]))
        self.assertEqual(r_clone.status_code, 302)
        cloned = StandardVersion.objects.exclude(pk=ver.pk).get(title=ver.title)
        self.assertEqual(cloned.version_number, '2.0')
        self.assertEqual(cloned.status, StandardVersion.VersionStatus.DRAFT)
        self.assertFalse(cloned.is_effectively_locked)
        self.assertEqual(cloned.categories.count(), 1)
        self.assertEqual(cloned.categories.first().indicators.count(), 1)

    def test_unified_opening_readiness_standards_management(self):
        ensure_opening_standards_seeded()
        ostd = OpeningReadinessStandard.objects.first()
        pol = CouncilPolicy.objects.create(
            title='لائحة افتتاح الكليات والبرامج الجديدة',
            version_number='1.0',
            summary='لائحة وزارية منظمة.',
            proposed_by=self.dg_quality,
        )

        q_c = self._client(self.dg_quality)
        # Dashboard section=opening loads 200
        self.assertEqual(q_c.get(reverse('standards:manage_dashboard') + '?section=opening').status_code, 200)

        # Link governing policy to OpeningReadinessStandard
        r_std = q_c.post(reverse('standards:opening_standard_edit', args=[ostd.pk]), {
            'title': ostd.title,
            'description': 'وصف محدث',
            'order': str(ostd.order),
            'is_active': 'on',
            'governing_policy_id': str(pol.pk),
        })
        self.assertEqual(r_std.status_code, 302)
        ostd.refresh_from_db()
        self.assertEqual(ostd.governing_policy_id, pol.pk)

        # Create a new sector-specific opening indicator
        r_ind = q_c.post(reverse('standards:opening_indicator_create'), {
            'standard_id': str(ostd.pk),
            'code': 'ENG-OPEN-99',
            'title': 'مؤشر افتتاح هندسي إضافي للاختبار',
            'entity_scope': OpeningReadinessIndicator.EntityScope.ALL_CORE,
            'academic_sector': AcademicSector.ENGINEERING_TECH,
            'suggested_evidences': 'شهادة معايرة المختبر',
            'is_mandatory': 'on',
            'order': '99',
        })
        self.assertEqual(r_ind.status_code, 302)
        self.assertTrue(OpeningReadinessIndicator.objects.filter(code='ENG-OPEN-99', academic_sector=AcademicSector.ENGINEERING_TECH).exists())

        # Board member blocked from creating opening indicators (403)
        self.assertEqual(
            self._client(self.board_member).post(reverse('standards:opening_indicator_create'), {'standard_id': str(ostd.pk), 'code': 'X', 'title': 'Y'}).status_code,
            403,
        )
