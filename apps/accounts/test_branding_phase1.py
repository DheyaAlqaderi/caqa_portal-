"""Phase 1 Verification Tests: Models, Migrations, SSRF Protection, SVG Sanitizer, Canvas Decoder & Generators."""
import base64
import io

from django.test import TestCase
from PIL import Image, ImageDraw

from apps.accounts.branding_service import (
    BrandingValidationError,
    LOGO_PRESETS,
    SIGNATURE_PRESETS,
    STAMP_PRESETS,
    compute_signature_stamp_hash,
    decode_canvas_signature_data_url,
    download_logo_from_url,
    generate_logo_svg_file,
    generate_signature_svg_file,
    generate_stamp_svg_file,
    validate_image_bytes,
)
from apps.accounts.models import SystemConfiguration, User
from apps.institutions.models import College, Institution


class BrandingPhase1SecurityAndServiceTests(TestCase):
    def test_ssrf_blocks_private_loopback_metadata_and_non_http_urls(self):
        forbidden_urls = [
            'http://127.0.0.1/logo.png',
            'http://localhost/logo.png',
            'http://169.254.169.254/latest/meta-data/',
            'http://10.0.0.5/internal.png',
            'http://192.168.1.10/router.png',
            'http://[::1]/logo.png',
            'file:///etc/passwd',
            'ftp://example.com/logo.png',
            'http://example.com:22/logo.png',
        ]
        for url in forbidden_urls:
            with self.assertRaises(BrandingValidationError, msg=f"SSRF must block {url}"):
                download_logo_from_url(url)

    def test_svg_sanitizer_rejects_xss_and_accepts_clean_svg(self):
        malicious_svgs = [
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle cx="10" cy="10" r="5"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)">x</a></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><body>hi</body></foreignObject></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><image xlink:href="http://evil.example/x.png"/></svg>',
        ]
        for payload in malicious_svgs:
            with self.assertRaises(BrandingValidationError):
                validate_image_bytes(payload, filename_hint='evil.svg')

        clean_svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><circle cx="50" cy="50" r="40" fill="#0b6848"/></svg>'
        cf = validate_image_bytes(clean_svg, filename_hint='ok.svg', prefix='test')
        self.assertTrue(cf.name.endswith('.svg'))

    def test_raster_validator_accepts_valid_png_and_rejects_fake_file(self):
        buf = io.BytesIO()
        Image.new('RGBA', (64, 64), (11, 104, 72, 255)).save(buf, format='PNG')
        cf = validate_image_bytes(buf.getvalue(), filename_hint='logo.png', prefix='logo')
        self.assertTrue(cf.name.endswith('.png'))

        with self.assertRaises(BrandingValidationError):
            validate_image_bytes(b'<html>not an image</html>', filename_hint='fake.png')

    def test_canvas_signature_decoder_accepts_drawn_and_rejects_blank(self):
        # Blank transparent canvas must be rejected
        blank_buf = io.BytesIO()
        Image.new('RGBA', (300, 100), (0, 0, 0, 0)).save(blank_buf, format='PNG')
        blank_b64 = 'data:image/png;base64,' + base64.b64encode(blank_buf.getvalue()).decode('ascii')
        with self.assertRaises(BrandingValidationError):
            decode_canvas_signature_data_url(blank_b64)

        # Drawn canvas must pass
        drawn = Image.new('RGBA', (300, 100), (0, 0, 0, 0))
        ImageDraw.Draw(drawn).line([(20, 50), (260, 50)], fill=(10, 46, 110, 255), width=4)
        drawn_buf = io.BytesIO()
        drawn.save(drawn_buf, format='PNG')
        drawn_b64 = 'data:image/png;base64,' + base64.b64encode(drawn_buf.getvalue()).decode('ascii')
        cf = decode_canvas_signature_data_url(drawn_b64)
        self.assertTrue(cf.name.endswith('.png'))

    def test_all_logo_signature_and_stamp_presets_generate_safe_escaped_svgs(self):
        # XML special chars (<script>) MUST be escaped safely
        for code, _, _ in LOGO_PRESETS:
            cf = generate_logo_svg_file(code, 'كلية <الطب> & الصيدلة', 'جامعة صنعاء', '#0b6848', '#c59d30')
            content = cf.read().decode('utf-8')
            self.assertIn('<svg', content)
            self.assertNotIn('<الطب>', content)
            self.assertIn('&lt;الطب&gt;', content)

        for code, _ in SIGNATURE_PRESETS:
            cf = generate_signature_svg_file(code, 'أ.د. محمد <الشامي>', 'عميد كلية الطب', '#0a2e6e')
            content = cf.read().decode('utf-8')
            self.assertIn('<svg', content)
            self.assertIn('&lt;الشامي&gt;', content)

        for code, _ in STAMP_PRESETS:
            cf = generate_stamp_svg_file(code, 'جامعة صنعاء', 'عميد الكلية', 'أ.د. محمد الشامي', '#0a2e6e')
            content = cf.read().decode('utf-8')
            self.assertIn('<svg', content)

    def test_models_store_logos_signatures_stamps_and_compute_hash(self):
        inst = Institution.objects.create(
            name='جامعة اختبار الشعار',
            code='LOGO-UNI-1',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            governorate='صنعاء',
            official_email='logo@uni.edu.ye',
            official_phone='770000010',
            president_name='أ.د. رئيس',
        )
        col = College.objects.create(institution=inst, name='كلية الهندسة')
        user = User.objects.create_user(
            username='sig_tester',
            email='sig_tester@uni.edu.ye',
            password='Password123!',
            role=User.Roles.COLLEGE_DEAN,
            institution=inst,
            college=col,
        )
        cfg = SystemConfiguration.get_solo()

        inst.logo.save('uni.svg', generate_logo_svg_file('SHIELD_ACADEMIC', inst.name, 'اليمن'), save=True)
        col.logo.save('col.svg', generate_logo_svg_file('ENGINEERING_HEX', col.name, inst.name), save=True)
        cfg.council_logo.save('council.svg', generate_logo_svg_file('SOVEREIGN_CREST', 'مجلس الاعتماد'), save=True)
        cfg.mohe_logo.save('mohe.svg', generate_logo_svg_file('CIRCULAR_SEAL', 'وزارة التعليم العالي'), save=True)

        sig_cf = generate_signature_svg_file('CALLIGRAPHY_FLOURISH', 'د. مهندس', 'عميد الكلية')
        stamp_cf = generate_stamp_svg_file('CIRCULAR_DOUBLE', inst.name, 'عميد الكلية', 'د. مهندس')
        user.signature_image.save('sig.svg', sig_cf, save=False)
        user.stamp_image.save('stamp.svg', stamp_cf, save=False)
        user.signature_hash = compute_signature_stamp_hash(user, b'sig', b'stamp')
        user.save()

        self.assertTrue(bool(inst.logo_url))
        self.assertTrue(bool(col.logo_url))
        self.assertTrue(bool(cfg.council_logo_url))
        self.assertTrue(bool(cfg.mohe_logo_url))
        self.assertTrue(user.has_signature)
        self.assertTrue(user.has_stamp)
        self.assertEqual(len(user.signature_hash), 64)
