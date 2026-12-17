from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.decisions.models import (
    BoardNomination,
    CouncilPolicy,
    OfficialCircular,
    SovereignTransaction,
)


class SovereignMinisterAndPrimeMinisterHubsTests(TestCase):
    """
    اختبار شامل لبوابتي معالي وزير التعليم العالي (5 أقسام) ودولة رئيس مجلس الوزراء (4 أقسام):
      - فصل البوابتين وعزل الصلاحيات (403 Forbidden).
      - التوجيه التلقائي من core_dashboard لكل دور إلى بوابته السيادية.
      - التفعيل الذكي الاختياري لحساب المعيّن بقرار جمهوري (إنشاء حساب جديد أو ربط مستخدم موجود).
      - المصادقة الوزارية + النشر والنفاذ الفوري + الإشعارات المتزامنة للسكرتارية (القسم 7) والأمين العام ورئيس المجلس.
      - إصدار التعاميم الوزارية والسيادية.
    """

    def setUp(self):
        self.client = Client()

        def mk(username, role):
            return User.objects.create_user(
                username=username,
                password='password123',
                role=role,
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )

        self.minister = mk('sov_minister', User.Roles.MINISTER)
        self.pm = mk('sov_pm', User.Roles.PRIME_MINISTER)
        self.chairman = mk('sov_chairman', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = mk('sov_secgen', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.sec = mk('sov_sec', User.Roles.COUNCIL_SECRETARY)
        self.uni_pres = mk('sov_uni_pres', User.Roles.UNIVERSITY_PRESIDENT)
        self.existing_candidate = mk('sov_candidate_user', User.Roles.EXTERNAL_REVIEWER)

    def test_sovereign_hubs_separation_decree_provisioning_policy_ratification_and_mirrors(self):
        # 1. Strict RBAC & Hub Separation
        for forbidden in [self.chairman, self.uni_pres, self.sec]:
            self.client.force_login(forbidden)
            self.assertEqual(self.client.get(reverse('decisions:minister_hub')).status_code, 403)
            self.assertEqual(self.client.get(reverse('decisions:pm_hub')).status_code, 403)

        # Minister accesses all 5 Minister Hub sections, blocked from PM Hub (403)
        self.client.force_login(self.minister)
        self.assertRedirects(self.client.get(reverse('core_dashboard')), reverse('decisions:minister_hub'))
        for s in range(1, 6):
            r = self.client.get(f"{reverse('decisions:minister_hub')}?section={s}")
            self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(reverse('decisions:pm_hub')).status_code, 403)

        # PM accesses all 4 PM Hub sections, blocked from Minister Hub (403)
        self.client.force_login(self.pm)
        self.assertRedirects(self.client.get(reverse('core_dashboard')), reverse('decisions:pm_hub'))
        for s in range(1, 5):
            r = self.client.get(f"{reverse('decisions:pm_hub')}?section={s}")
            self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(reverse('decisions:minister_hub')).status_code, 403)

        # 2. Minister creates Board Nomination -> Direct to PM + Mirror to Secretariat Sec 7 & SecGen Sec 2
        Notification.objects.all().delete()
        self.client.force_login(self.minister)
        resp = self.client.post(reverse('decisions:minister_nomination_create'), {
            'nominee_name': 'أ.د. عبدالكريم اليماني',
            'academic_rank': 'أستاذ دكتور',
            'proposed_position': BoardNomination.ProposedPosition.CHAIRMAN,
            'specialization': 'ضمان الجودة والاعتماد الأكاديمي',
            'current_institution': 'جامعة صنعاء',
            'cv_summary': 'خبرة 20 عاماً في الجودة والاعتماد الأكاديمي.',
            'nomination_letter_ref': 'NOM-SOV-2026-01',
            'from_hub': '1',
        })
        self.assertRedirects(resp, '/decisions/minister-hub/?section=2')
        nom1 = BoardNomination.objects.get(nomination_letter_ref='NOM-SOV-2026-01')
        self.assertTrue(Notification.objects.filter(recipient=self.pm, url='/decisions/pm-hub/?section=1').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=7').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.secgen, url='/accreditation/secgen-hub/?section=2').exists())

        # 3. Prime Minister issues Republican Decree + CREATE_NEW account auto-provisioned as COUNCIL_CHAIRMAN
        Notification.objects.all().delete()
        self.client.force_login(self.pm)
        resp = self.client.post(reverse('decisions:pm_nomination_decree', args=[nom1.pk]), {
            'action': 'issue_decree',
            'republican_decree_number': 'قرار جمهوري رقم (55) لسنة 2026',
            'term_years': '4',
            'account_action': 'CREATE_NEW',
            'new_username': 'new_chair_decree',
            'new_email': 'new_chair@caqa.gov.ye',
            'new_password': 'StrongPassword2026!',
            'pm_notes': 'يُعمل بالقرار من تاريخ صدوره.',
            'from_hub': '1',
        })
        self.assertRedirects(resp, '/decisions/pm-hub/?section=1')
        nom1.refresh_from_db()
        self.assertEqual(nom1.status, BoardNomination.NominationStatus.DECREE_ISSUED)
        self.assertIsNotNone(nom1.appointed_user)
        self.assertEqual(nom1.appointed_user.username, 'new_chair_decree')
        self.assertEqual(nom1.appointed_user.role, User.Roles.COUNCIL_CHAIRMAN)
        self.assertEqual(nom1.appointed_user.approval_status, User.ApprovalStatus.APPROVED)
        self.assertTrue(Notification.objects.filter(recipient=self.minister, url='/decisions/minister-hub/?section=2').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=7').exists())

        # 4. Minister creates 2nd nomination & documents Decree with LINK_EXISTING user (Option A1 + A2)
        nom2 = BoardNomination.objects.create(
            nominee_name='د. سارة الحميري',
            proposed_position=BoardNomination.ProposedPosition.BOARD_MEMBER_EXPERT,
            specialization='الطب البشري',
            current_institution='جامعة عدن',
            cv_summary='خبيرة تقييم برامج طبية.',
            nomination_letter_ref='NOM-SOV-2026-02',
            status=BoardNomination.NominationStatus.SUBMITTED_TO_PM,
            created_by=self.minister,
        )
        self.client.force_login(self.minister)
        resp = self.client.post(reverse('decisions:pm_nomination_decree', args=[nom2.pk]), {
            'action': 'issue_decree',
            'republican_decree_number': 'قرار جمهوري رقم (56) لسنة 2026',
            'account_action': 'LINK_EXISTING',
            'appointed_user_id': str(self.existing_candidate.pk),
            'from_hub': '1',
        })
        self.assertRedirects(resp, '/decisions/minister-hub/?section=2')
        nom2.refresh_from_db()
        self.existing_candidate.refresh_from_db()
        self.assertEqual(nom2.appointed_user, self.existing_candidate)
        self.assertEqual(self.existing_candidate.role, User.Roles.BOARD_MEMBER)

        # 5. Minister ratifies policy with publish_immediately='1' -> EFFECTIVE + Mirror Notifications
        pol = CouncilPolicy.objects.create(
            reference_code='POL-SOV-001',
            title='اللائحة الوطنية المحدثة لضمان الجودة 2026',
            policy_type=CouncilPolicy.PolicyType.NATIONAL_QUALITY_POLICY,
            version_number='2.0',
            council_session_ref='جلسة 12/2026',
            summary='لائحة سياسات الجودة الوطنية.',
            status=CouncilPolicy.RatificationStatus.PENDING_RATIFICATION,
            target_audience=CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS,
        )
        Notification.objects.all().delete()
        resp = self.client.post(reverse('decisions:minister_policy_ratify', args=[pol.pk]), {
            'action_decision': 'RATIFY',
            'ministerial_decree_number': 'قرار وزاري 101/2026',
            'minister_directive': 'نفاذ فوري وتعميم لجميع الجامعات.',
            'publish_immediately': '1',
            'from_hub': '1',
        })
        self.assertRedirects(resp, '/decisions/minister-hub/?section=1')
        pol.refresh_from_db()
        self.assertEqual(pol.status, CouncilPolicy.RatificationStatus.EFFECTIVE)
        self.assertTrue(Notification.objects.filter(recipient=self.chairman, url='/decisions/chairman-hub/?section=4').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=7').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.uni_pres, url='/decisions/policies/registry/').exists())

        # 6. PM issues a Sovereign Official Circular from PM Hub Section 3
        self.client.force_login(self.pm)
        resp = self.client.post(reverse('decisions:circular_create'), {
            'title': 'توجيه رئاسة الوزراء بشأن رفع جاهزية الجامعات للاعتماد',
            'circular_type': OfficialCircular.CircularType.MINISTERIAL_CIRCULAR,
            'target_audience': CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS,
            'body': 'تلتزم كافة الجامعات الحكومية والأهلية باستيفاء معايير الجودة الوطنية.',
            'publish_now': '1',
            'next_url': '/decisions/pm-hub/?section=3',
        })
        self.assertRedirects(resp, '/decisions/pm-hub/?section=3')
        self.assertTrue(OfficialCircular.objects.filter(title__icontains='توجيه رئاسة الوزراء').exists())
