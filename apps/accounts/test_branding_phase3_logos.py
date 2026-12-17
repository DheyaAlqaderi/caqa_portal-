"""Phase 3 Verification Tests: Official Logos Management (College / University / CAQA Council / MOHE) & Strict RBAC."""
import io
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from apps.accounts.models import AuditLog, SystemConfiguration, User
from apps.institutions.models import College, Institution


class OfficialLogosManagementRBACTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.uni_a = Institution.objects.create(
            name='جامعة سبأ للشعارات',
            code='LOGO-UNI-A',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
            official_email='a@saba.edu.ye',
            official_phone='771000001',
            president_name='أ.د. رئيس سبأ',
        )
        self.col_a1 = College.objects.create(institution=self.uni_a, name='كلية الطب')
        self.col_a2 = College.objects.create(institution=self.uni_a, name='كلية الهندسة')

        self.uni_b = Institution.objects.create(
            name='جامعة عدن للشعارات',
            code='LOGO-UNI-B',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='عدن',
            official_email='b@aden.edu.ye',
            official_phone='771000002',
            president_name='أ.د. رئيس عدن',
        )
        self.col_b1 = College.objects.create(institution=self.uni_b, name='كلية الصيدلة')

        self.president_a = User.objects.create_user(
            username='pres_logo_a', email='pres_a@saba.edu.ye', password='Password123!',
            role=User.Roles.UNIVERSITY_PRESIDENT, institution=self.uni_a,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.dean_a1 = User.objects.create_user(
            username='dean_logo_a1', email='dean_a1@saba.edu.ye', password='Password123!',
            role=User.Roles.COLLEGE_DEAN, institution=self.uni_a, college=self.col_a1,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.col_a1.dean_user = self.dean_a1
        self.col_a1.save()

        self.qo_a1 = User.objects.create_user(
            username='qo_logo_a1', email='qo_a1@saba.edu.ye', password='Password123!',
            role=User.Roles.COLLEGE_QUALITY_OFFICER, institution=self.uni_a, college=self.col_a1,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='chair_logo', email='chair@caqa.gov.ye', password='Password123!',
            role=User.Roles.COUNCIL_CHAIRMAN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.minister = User.objects.create_user(
            username='min_logo', email='min@mohe.gov.ye', password='Password123!',
            role=User.Roles.MINISTER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.mohe_sector = User.objects.create_user(
            username='mohe_sec_logo', email='sec@mohe.gov.ye', password='Password123!',
            role=User.Roles.MOHE_EDUCATIONAL_SECTOR, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.reviewer = User.objects.create_user(
            username='rev_logo', email='rev@caqa.gov.ye', password='Password123!',
            role=User.Roles.EXTERNAL_REVIEWER, approval_status=User.ApprovalStatus.APPROVED,
        )

    def _png_bytes(self):
        buf = io.BytesIO()
        Image.new('RGBA', (128, 128), (11, 104, 72, 255)).save(buf, format='PNG')
        return buf.getvalue()

    def test_college_dean_manages_only_own_college_logo(self):
        self.client.force_login(self.dean_a1)
        hub = self.client.get(reverse('accounts:branding_logos_hub'))
        self.assertEqual(hub.status_code, 200)
        targets = hub.context['manageable_targets']
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]['scope'], 'COLLEGE')
        self.assertEqual(targets[0]['entity_id'], self.col_a1.pk)

        # Save own college logo via PRESET
        r1 = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'COLLEGE',
            'entity_id': str(self.col_a1.pk),
            'logo_mode': 'PRESET',
            'logo_preset_code': 'MEDICAL_EMBLEM',
            'logo_title': 'كلية الطب البشري',
            'logo_subtitle': 'جامعة سبأ',
            'logo_primary_color': '#0b6848',
            'logo_accent_color': '#c59d30',
        })
        self.assertEqual(r1.status_code, 302)
        self.col_a1.refresh_from_db()
        self.assertTrue(bool(self.col_a1.logo_url))

        # Replace via UPLOAD
        r2 = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'COLLEGE',
            'entity_id': str(self.col_a1.pk),
            'logo_mode': 'UPLOAD',
            'logo_file': SimpleUploadedFile('med.png', self._png_bytes(), content_type='image/png'),
        })
        self.assertEqual(r2.status_code, 302)
        self.col_a1.refresh_from_db()
        self.assertTrue(self.col_a1.logo.name.endswith('.png'))

        # Blocked (403): College 2, University logo, Council logo, MOHE logo
        for scope, eid in [
            ('COLLEGE', self.col_a2.pk),
            ('INSTITUTION', self.uni_a.pk),
            ('COUNCIL', 0),
            ('MOHE', 0),
        ]:
            rf = self.client.post(reverse('accounts:save_entity_logo'), {
                'entity_scope': scope,
                'entity_id': str(eid),
                'logo_mode': 'PRESET',
            })
            self.assertEqual(rf.status_code, 403, f"College Dean must not modify {scope}:{eid}")

        # Delete own college logo
        r_del = self.client.post(reverse('accounts:delete_entity_logo'), {
            'entity_scope': 'COLLEGE',
            'entity_id': str(self.col_a1.pk),
        })
        self.assertEqual(r_del.status_code, 302)
        self.col_a1.refresh_from_db()
        self.assertEqual(self.col_a1.logo_url, '')

    def test_university_president_manages_own_uni_and_colleges_and_url_download(self):
        self.client.force_login(self.president_a)
        hub = self.client.get(reverse('accounts:branding_logos_hub'))
        self.assertEqual(hub.status_code, 200)
        keys = {t['key'] for t in hub.context['manageable_targets']}
        self.assertEqual(keys, {f'INSTITUTION_{self.uni_a.pk}', f'COLLEGE_{self.col_a1.pk}', f'COLLEGE_{self.col_a2.pk}'})

        # Mocked safe URL download saves locally to uni_a.logo
        fake_downloaded = ContentFile(self._png_bytes(), name='net_uni_logo.png')
        with patch('apps.accounts.branding_views.download_logo_from_url', return_value=fake_downloaded) as mock_dl:
            r_url = self.client.post(reverse('accounts:save_entity_logo'), {
                'entity_scope': 'INSTITUTION',
                'entity_id': str(self.uni_a.pk),
                'logo_mode': 'URL',
                'logo_url': 'https://saba.edu.ye/logo.png',
            })
            self.assertEqual(r_url.status_code, 302)
            mock_dl.assert_called_once()
        self.uni_a.refresh_from_db()
        self.assertTrue(bool(self.uni_a.logo_url))

        # SSRF URL attempt must NOT succeed
        r_ssrf = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'COLLEGE',
            'entity_id': str(self.col_a2.pk),
            'logo_mode': 'URL',
            'logo_url': 'http://127.0.0.1/secret.png',
        })
        self.assertEqual(r_ssrf.status_code, 302)
        self.col_a2.refresh_from_db()
        self.assertEqual(self.col_a2.logo_url, '')

        # Blocked (403): University B, College B1, Council, MOHE
        for scope, eid in [
            ('INSTITUTION', self.uni_b.pk),
            ('COLLEGE', self.col_b1.pk),
            ('COUNCIL', 0),
            ('MOHE', 0),
        ]:
            rf = self.client.post(reverse('accounts:save_entity_logo'), {
                'entity_scope': scope,
                'entity_id': str(eid),
                'logo_mode': 'PRESET',
            })
            self.assertEqual(rf.status_code, 403)

    def test_council_and_mohe_strict_separation_of_sovereign_logos(self):
        # 1. Council Chairman updates COUNCIL logo; blocked on MOHE & Universities
        self.client.force_login(self.chairman)
        r_c = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'COUNCIL',
            'entity_id': '0',
            'logo_mode': 'PRESET',
            'logo_preset_code': 'SOVEREIGN_CREST',
            'logo_title': 'مجلس الاعتماد الأكاديمي',
        })
        self.assertEqual(r_c.status_code, 302)
        cfg = SystemConfiguration.get_solo()
        self.assertTrue(bool(cfg.council_logo_url))
        self.assertEqual(cfg.council_logo_updated_by_id, self.chairman.pk)

        r_c_mohe = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'MOHE',
            'entity_id': '0',
            'logo_mode': 'PRESET',
        })
        self.assertEqual(r_c_mohe.status_code, 403)

        # 2. MOHE Educational Sector updates MOHE logo; blocked on COUNCIL & Universities
        self.client.force_login(self.mohe_sector)
        r_m = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'MOHE',
            'entity_id': '0',
            'logo_mode': 'PRESET',
            'logo_preset_code': 'CIRCULAR_SEAL',
            'logo_title': 'وزارة التعليم العالي',
        })
        self.assertEqual(r_m.status_code, 302)
        cfg.refresh_from_db()
        self.assertTrue(bool(cfg.mohe_logo_url))
        self.assertEqual(cfg.mohe_logo_updated_by_id, self.mohe_sector.pk)

        r_m_council = self.client.post(reverse('accounts:save_entity_logo'), {
            'entity_scope': 'COUNCIL',
            'entity_id': '0',
            'logo_mode': 'PRESET',
        })
        self.assertEqual(r_m_council.status_code, 403)

        # 3. Verify branding_context immediately exposes both sovereign logos on any page!
        prof = self.client.get(reverse('accounts:profile'))
        self.assertEqual(prof.context['council_logo_url'], cfg.council_logo_url)
        self.assertEqual(prof.context['mohe_logo_url'], cfg.mohe_logo_url)

    def test_unauthorized_roles_denied_logos_hub(self):
        for u in [self.qo_a1, self.reviewer]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accounts:branding_logos_hub')).status_code, 403)
            self.assertEqual(
                self.client.post(reverse('accounts:save_entity_logo'), {
                    'entity_scope': 'COLLEGE',
                    'entity_id': str(self.col_a1.pk),
                    'logo_mode': 'PRESET',
                }).status_code,
                403,
            )
