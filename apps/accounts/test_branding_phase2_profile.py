"""Phase 2 Verification Tests: Interactive User Profile Electronic Signature & Official Stamp Studio."""
import base64
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image, ImageDraw

from apps.accounts.models import AuditLog, User
from apps.institutions.models import College, Institution


class ProfileSignatureAndStampTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة صنعاء للاختبار',
            code='SU-SIG-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='صنعاء',
            official_email='sig@su.edu.ye',
            official_phone='771111111',
            president_name='أ.د. رئيس الجامعة',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الطب')
        self.user = User.objects.create_user(
            username='dean_sig_user',
            email='dean_sig@su.edu.ye',
            password='Password123!',
            first_name='محمد',
            last_name='الشامي',
            academic_title='أ.د.',
            role=User.Roles.COLLEGE_DEAN,
            institution=self.inst,
            college=self.college,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.client.force_login(self.user)

    def _make_png_bytes(self, drawn=True):
        img = Image.new('RGBA', (240, 80), (0, 0, 0, 0))
        if drawn:
            ImageDraw.Draw(img).line([(15, 45), (210, 35)], fill=(10, 46, 110, 255), width=4)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        return buf.getvalue()

    def test_profile_renders_all_6_signatures_and_4_stamps(self):
        resp = self.client.get(reverse('accounts:profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['signature_presets']), 6)
        self.assertEqual(len(resp.context['stamp_presets']), 4)
        self.assertContains(resp, 'إعداد وتعديل التوقيع الإلكتروني الشخصي')
        self.assertContains(resp, 'إعداد وتعديل الختم الرسمي الخاص بك')

    def test_signature_preset_draw_upload_replace_and_delete_lifecycle(self):
        # 1. Choose Preset Signature
        r1 = self.client.post(reverse('accounts:profile_save_signature'), {
            'sig_mode': 'PRESET',
            'preset_code': 'ROYAL_ARCHIVE',
            'sig_display_name': 'أ.د. محمد الشامي',
            'sig_subtitle': 'عميد كلية الطب',
            'sig_ink_color': '#0a2e6e',
        })
        self.assertEqual(r1.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.has_signature)
        self.assertEqual(self.user.signature_style, 'ROYAL_ARCHIVE')
        self.assertEqual(len(self.user.signature_hash), 64)
        self.assertIsNotNone(self.user.signature_updated_at)
        first_hash = self.user.signature_hash
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='USER_SIGNATURE_UPDATED').exists())

        # 2. Replace with Drawn Canvas Signature
        drawn_b64 = 'data:image/png;base64,' + base64.b64encode(self._make_png_bytes(drawn=True)).decode('ascii')
        r2 = self.client.post(reverse('accounts:profile_save_signature'), {
            'sig_mode': 'DRAW',
            'canvas_data_url': drawn_b64,
        })
        self.assertEqual(r2.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.signature_style, 'DRAWN_CANVAS')
        self.assertTrue(self.user.signature_image.name.endswith('.png'))
        self.assertNotEqual(self.user.signature_hash, first_hash)

        # 3. Blank canvas must be rejected without erasing existing signature
        blank_b64 = 'data:image/png;base64,' + base64.b64encode(self._make_png_bytes(drawn=False)).decode('ascii')
        r_blank = self.client.post(reverse('accounts:profile_save_signature'), {
            'sig_mode': 'DRAW',
            'canvas_data_url': blank_b64,
        })
        self.assertEqual(r_blank.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.has_signature)

        # 4. Replace with Uploaded PNG Signature
        up_file = SimpleUploadedFile('my_sig.png', self._make_png_bytes(drawn=True), content_type='image/png')
        r3 = self.client.post(reverse('accounts:profile_save_signature'), {
            'sig_mode': 'UPLOAD',
            'signature_file': up_file,
        })
        self.assertEqual(r3.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.signature_style, 'UPLOADED')

        # 5. Delete Signature
        r_del = self.client.post(reverse('accounts:profile_delete_signature'))
        self.assertEqual(r_del.status_code, 302)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_signature)
        self.assertEqual(self.user.signature_hash, '')

    def test_stamp_preset_upload_and_delete_lifecycle(self):
        # 1. Choose Preset Official Stamp
        r1 = self.client.post(reverse('accounts:profile_save_stamp'), {
            'stamp_mode': 'PRESET',
            'stamp_preset_code': 'OVAL_ACADEMIC',
            'stamp_org_name': 'جامعة صنعاء - كلية الطب',
            'stamp_role_title': 'عميد الكلية',
            'stamp_person_name': 'أ.د. محمد الشامي',
            'stamp_ink_color': '#0b5d3b',
        })
        self.assertEqual(r1.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.has_stamp)
        self.assertEqual(self.user.stamp_style, 'OVAL_ACADEMIC')
        self.assertEqual(len(self.user.signature_hash), 64)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='USER_STAMP_UPDATED').exists())

        # 2. Replace Stamp with Uploaded Image
        up_stamp = SimpleUploadedFile('official_stamp.png', self._make_png_bytes(drawn=True), content_type='image/png')
        r2 = self.client.post(reverse('accounts:profile_save_stamp'), {
            'stamp_mode': 'UPLOAD',
            'stamp_file': up_stamp,
        })
        self.assertEqual(r2.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stamp_style, 'UPLOADED')

        # 3. Delete Stamp
        r3 = self.client.post(reverse('accounts:profile_delete_stamp'))
        self.assertEqual(r3.status_code, 302)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_stamp)
        self.assertEqual(self.user.signature_hash, '')
