"""
Phase 3 Tests — Public National Landing Page (Before Login), Strict Public Data Isolation,
and Authenticated Role Routing Compatibility:
  1. Anonymous visitor opening `/` sees the Public National Landing Page (200 OK) before Login,
     with 3-mode verification widget, live counters, audience switcher, cycle explorer, FAQ & login CTA.
  2. Strict Public Data Isolation:
       - ONLY published & active AccreditationCertificates (`is_published_in_registry=True`) appear;
         unpublished certificates are strictly excluded.
       - ONLY PUBLISHED AccreditationPressReleases & published MediaNewsPosts appear;
         DRAFT press releases & unpublished news posts are strictly excluded.
       - ONLY active NewsTickerItems appear in the public ticker.
  3. Authenticated users opening `/` continue routing seamlessly to their role hubs (zero regressions),
     while `/home/` (`public_home`) stays accessible (200 OK) with a direct link to their dashboard.
"""
from datetime import date, timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationPressRelease,
    AccreditationTier,
    CouncilMeeting,
    MediaNewsPost,
    NewsTickerItem,
    NewsTickerSettings,
)
from apps.institutions.models import AcademicProgram, College, Institution


class PublicNationalLandingPageTests(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة صنعاء الوطنية',
            code='SU-LAND-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='صنعاء',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الطب')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس الطب والجراحة',
            code='MBBS-01',
        )
        self.minister = self._mk('land_min', User.Roles.MINISTER)
        self.qo = self._mk('land_qo', User.Roles.INSTITUTION_OFFICER, inst=self.inst)
        self.media = self._mk('land_media', User.Roles.MEDIA_DIRECTOR)

    def _mk(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_anonymous_root_renders_public_landing_and_enforces_strict_data_isolation(self):
        mtg = CouncilMeeting.objects.create(meeting_number='MEET-LAND-01', meeting_date=date.today())

        # 1) Published GOLD Certificate (MUST appear)
        app_pub = AccreditationApplication.objects.create(
            application_number='CAQA-LAND-PUB-01',
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.qo,
            status=ApplicationStatus.FULL_ACCREDITATION,
        )
        dec_pub = AccreditationDecision.objects.create(
            application=app_pub,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            accreditation_tier=AccreditationTier.GOLD,
            decree_number='DEC-LAND-PUB-01',
            decision_date=date.today(),
            start_date=date.today(),
            expiry_date=date.today() + timedelta(days=365 * 5),
            legal_justifications='استيفاء كامل.',
        )
        cert_pub = AccreditationCertificate.objects.create(
            decision=dec_pub,
            national_registry_code='CAQA-GOLD-PUBLIC-001',
            issue_date=date.today(),
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
            is_published_in_registry=True,
            published_in_registry_at=timezone.now(),
        )

        # 2) Unpublished Certificate (MUST NOT appear!)
        app_priv = AccreditationApplication.objects.create(
            application_number='CAQA-LAND-PRIV-02',
            track=AccreditationTrackType.INSTITUTIONAL,
            institution=self.inst,
            applicant_user=self.qo,
            status=ApplicationStatus.FULL_ACCREDITATION,
        )
        dec_priv = AccreditationDecision.objects.create(
            application=app_priv,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            accreditation_tier=AccreditationTier.SILVER,
            decree_number='DEC-LAND-PRIV-02',
            decision_date=date.today(),
            legal_justifications='مسودة غير منشورة.',
        )
        cert_priv = AccreditationCertificate.objects.create(
            decision=dec_priv,
            national_registry_code='CAQA-SECRET-UNPUB-999',
            issue_date=date.today(),
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
            is_published_in_registry=False,
        )

        # 3) Press Releases: 1 PUBLISHED (appears) vs 1 DRAFT (hidden!)
        AccreditationPressRelease.objects.create(
            certificate=cert_pub,
            decision=dec_pub,
            release_number='PR-LAND-PUB-01',
            headline='إعلان اعتماد برنامج الطب بالدرجة الذهبية',
            summary='ملخص رسمي معتمد للنشر.',
            full_body='تفاصيل البيان الصحفي المنشور.',
            status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
            published_at=timezone.now(),
        )
        AccreditationPressRelease.objects.create(
            certificate=cert_priv,
            decision=dec_priv,
            release_number='PR-LAND-DRAFT-99',
            headline='مسودة بيان سري لا يجوز عرضه',
            summary='مسودة داخلية.',
            full_body='محتوى سري.',
            status=AccreditationPressRelease.ReleaseStatus.DRAFT,
        )

        # 4) Media News Posts: 1 published (appears) vs 1 unpublished (hidden!)
        MediaNewsPost.objects.create(
            title='تدشين البوابة الموحدة للوزارة ومجلس الاعتماد',
            summary='خبر رسمي منشور للجمهور.',
            body='تفاصيل الخبر المنشور.',
            is_published=True,
            published_at=timezone.now(),
            author=self.media,
        )
        MediaNewsPost.objects.create(
            title='مسودة خبر داخلي محجوب عن الجمهور',
            summary='خبر غير منشور.',
            body='تفاصيل غير منشورة.',
            is_published=False,
            author=self.media,
        )

        # 5) News Ticker: 1 active (appears) vs 1 inactive (hidden!)
        settings_obj = NewsTickerSettings.get_solo()
        settings_obj.is_enabled = True
        settings_obj.save()
        NewsTickerItem.objects.create(text='إعلان عام نشط في الشريط الإخباري', is_active=True)
        NewsTickerItem.objects.create(text='إعلان متوقف لا يظهر في الشريط', is_active=False)

        anon = Client()
        r_root = anon.get('/')
        self.assertEqual(r_root.status_code, 200)
        # Core UI elements & published content present
        self.assertContains(r_root, 'مركز التحقق والبحث الوطني الفوري')
        self.assertContains(r_root, 'CAQA-GOLD-PUBLIC-001')
        self.assertContains(r_root, 'data-tier="GOLD"')
        self.assertContains(r_root, 'PR-LAND-PUB-01')
        self.assertContains(r_root, 'تدشين البوابة الموحدة للوزارة ومجلس الاعتماد')
        self.assertContains(r_root, 'إعلان عام نشط في الشريط الإخباري')
        self.assertContains(r_root, reverse('accounts:login'))

        # Strict isolation: NO unpublished/draft/inactive leakage!
        self.assertNotContains(r_root, 'CAQA-SECRET-UNPUB-999')
        self.assertNotContains(r_root, 'PR-LAND-DRAFT-99')
        self.assertNotContains(r_root, 'مسودة بيان سري لا يجوز عرضه')
        self.assertNotContains(r_root, 'مسودة خبر داخلي محجوب عن الجمهور')
        self.assertNotContains(r_root, 'إعلان متوقف لا يظهر في الشريط')

    def test_authenticated_users_still_route_to_role_hubs_and_can_view_public_home(self):
        c_min = Client()
        c_min.force_login(self.minister)
        self.assertRedirects(c_min.get(reverse('core_dashboard')), reverse('decisions:minister_hub'))

        r_home = c_min.get(reverse('public_home'))
        self.assertEqual(r_home.status_code, 200)
        self.assertContains(r_home, 'الدخول إلى لوحة التحكم')

        c_media = Client()
        c_media.force_login(self.media)
        self.assertRedirects(c_media.get(reverse('core_dashboard')), reverse('decisions:media_hub'))
