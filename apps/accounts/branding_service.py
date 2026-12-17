"""
Secure Branding, Official Logos, Electronic Signatures & Official Stamps Service.

Capabilities:
  1. Strict file-upload validation (PNG/JPG/WEBP via Pillow + strict XSS-free SVG sanitization).
  2. SSRF-hardened internet logo downloader (blocks private/loopback/link-local/reserved IPs on
     initial URL AND all redirects, enforces byte-size cap & image verification, saves locally).
  3. HTML5 Canvas Base64 PNG signature decoder (rejects empty/transparent canvases).
  4. Built-in high-DPI SVG generators:
       - 6 Official Logo Presets (College / University / CAQA Council / MOHE)
       - 6 Artistic Signature Presets (Arabic/Executive calligraphic styles)
       - 4 Official Stamp Presets (Circular Double, Circular Stars, Oval Academic, Rectangular Official)
  5. SHA-256 verification hash computation for user signature + stamp audit integrity.
"""
import base64
import hashlib
import io
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid
from xml.sax.saxutils import escape as xml_escape

from django.core.files.base import ContentFile
from PIL import Image, UnidentifiedImageError

MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB
MAX_CANVAS_BYTES = 2 * 1024 * 1024  # 2 MB
DOWNLOAD_TIMEOUT_SECONDS = 8
ALLOWED_RASTER_FORMATS = {'PNG': 'png', 'JPEG': 'jpg', 'WEBP': 'webp'}
HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')

# SVG Security Blocklist (strictly blocks active content / SSRF / XSS inside uploaded SVGs)
FORBIDDEN_SVG_PATTERNS = [
    re.compile(r'<\s*script\b', re.IGNORECASE),
    re.compile(r'<\s*foreignObject\b', re.IGNORECASE),
    re.compile(r'<\s*iframe\b', re.IGNORECASE),
    re.compile(r'<\s*object\b', re.IGNORECASE),
    re.compile(r'<\s*embed\b', re.IGNORECASE),
    re.compile(r'\bon[a-z]+\s*=', re.IGNORECASE),
    re.compile(r'javascript\s*:', re.IGNORECASE),
    re.compile(r'vbscript\s*:', re.IGNORECASE),
    re.compile(r'data\s*:\s*text/html', re.IGNORECASE),
    re.compile(r'(?:xlink:)?href\s*=\s*["\']\s*https?://', re.IGNORECASE),
]

OFFICIAL_INK_COLORS = [
    ('#0a2e6e', 'أزرق حبري رسمي'),
    ('#111827', 'أسود رسمي'),
    ('#0b5d3b', 'أخضر سيادي'),
    ('#7f1d1d', 'عنابي / أحمر داكن'),
]

LOGO_PRESETS = [
    ('SHIELD_ACADEMIC', 'درع أكاديمي كلاسيكي', 'درع رسمي مع كتاب علمي مفتوح وتاج التميّز'),
    ('CIRCULAR_SEAL', 'شعار دائري مزدوج الإطار', 'تصميم دائري رسمي بالأعمدة والنجوم الذهبية'),
    ('SOVEREIGN_CREST', 'شعار سيادي / وزاري', 'إطار سيادي رسمي بإكليل ذهبي وهيبة مؤسسية'),
    ('MEDICAL_EMBLEM', 'شعار الكليات الطبية والصحية', 'تصميم طبي أكاديمي مخصص لكليات الطب والصيدلة والعلوم الصحية'),
    ('ENGINEERING_HEX', 'شعار الكليات الهندسية والتقنية', 'إطار سداسي هندسي حديث للعلوم التطبيقية والحاسوب'),
    ('MODERN_MONOGRAM', 'شعار جامعي عصري', 'شعار دائري حديث بخطوط هندسية واضحة للطباعة'),
]

SIGNATURE_PRESETS = [
    ('CALLIGRAPHY_FLOURISH', 'توقيع خطي كلاسيكي انسيابي'),
    ('EXECUTIVE_SLANT', 'توقيع تنفيذي مائل أنيق'),
    ('ACADEMIC_FORMAL', 'توقيع أكاديمي رسمي باللقب'),
    ('ROYAL_ARCHIVE', 'توقيع ديواني موثّق بالزخرفة'),
    ('MINIMAL_MODERN', 'توقيع عصري واضح ومختصر'),
    ('SEALED_INITIALS', 'توقيع مؤطّر بالتوثيق الإلكتروني'),
]

STAMP_PRESETS = [
    ('CIRCULAR_DOUBLE', 'ختم دائري رسمي مزدوج الإطار'),
    ('CIRCULAR_STARS', 'ختم دائري أكاديمي مرصّع بالنجوم'),
    ('OVAL_ACADEMIC', 'ختم بيضاوي جامعي / وزاري'),
    ('RECT_OFFICIAL', 'ختم مستطيل إداري معتمد'),
]


class BrandingValidationError(ValueError):
    """Raised when an uploaded/downloaded/generated logo, signature, or stamp fails validation."""


def _safe_hex(color: str, fallback: str = '#0b6848') -> str:
    c = (color or '').strip()
    return c if HEX_COLOR_RE.match(c) else fallback


def _clean_text(value: str, max_len: int = 48) -> str:
    txt = ' '.join((value or '').strip().split())
    if len(txt) > max_len:
        txt = txt[:max_len - 1].rstrip() + '…'
    return xml_escape(txt)


def _validate_svg_bytes(raw_bytes: bytes) -> bytes:
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise BrandingValidationError("حجم ملف الشعار (SVG) يتجاوز الحد الأقصى المسموح (3 ميجابايت).")
    try:
        text = raw_bytes.decode('utf-8')
    except UnicodeDecodeError:
        raise BrandingValidationError("ملف SVG غير صالح أو بترميز غير مدعوم.")
    stripped = text.strip()
    if '<svg' not in stripped.lower() or '</svg>' not in stripped.lower():
        raise BrandingValidationError("الملف المرفوع ليس ملف SVG سليماً.")
    for pat in FORBIDDEN_SVG_PATTERNS:
        if pat.search(text):
            raise BrandingValidationError("تم رفض ملف SVG لاحتوائه على أكواد أو روابط نشطة غير آمنة أمنياً.")
    return raw_bytes


def validate_image_bytes(raw_bytes: bytes, filename_hint: str = '', prefix: str = 'asset') -> ContentFile:
    """
    Validates raw bytes as either a safe Pillow raster image (PNG/JPG/WEBP) or sanitized SVG.
    Returns a Django ContentFile with a randomized safe filename.
    """
    if not raw_bytes:
        raise BrandingValidationError("الملف فارغ ولا يحتوي على بيانات صورة.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise BrandingValidationError("حجم الصورة يتجاوز الحد الأقصى المسموح (3 ميجابايت).")

    ext_hint = filename_hint.rsplit('.', 1)[-1].lower() if '.' in (filename_hint or '') else ''
    head = raw_bytes[:512].lstrip()

    # SVG detection
    if ext_hint == 'svg' or head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in raw_bytes[:2048].lower()):
        safe_svg = _validate_svg_bytes(raw_bytes)
        safe_name = f"{prefix}_{uuid.uuid4().hex[:12]}.svg"
        return ContentFile(safe_svg, name=safe_name)

    # Raster image verification via Pillow
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        fmt = (img.format or '').upper()
        if fmt not in ALLOWED_RASTER_FORMATS:
            raise BrandingValidationError("صيغة الصورة غير مدعومة. الصيغ المسموحة: PNG, JPG, WEBP, SVG.")
        img.verify()
        # Re-open to check dimensions against decompression bombs
        img2 = Image.open(io.BytesIO(raw_bytes))
        w, h = img2.size
        if w < 16 or h < 16 or w > 4096 or h > 4096:
            raise BrandingValidationError("أبعاد الصورة غير مناسبة (يجب أن تكون بين 16×16 و 4096×4096 بكسل).")
    except BrandingValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError):
        raise BrandingValidationError("الملف ليس صورة صالحة (PNG / JPG / WEBP / SVG).")

    ext = ALLOWED_RASTER_FORMATS[fmt]
    safe_name = f"{prefix}_{uuid.uuid4().hex[:12]}.{ext}"
    return ContentFile(raw_bytes, name=safe_name)


def validate_and_prepare_image_upload(uploaded_file, prefix: str = 'asset') -> ContentFile:
    """Validates an uploaded Django UploadedFile and returns a safe ContentFile."""
    if not uploaded_file:
        raise BrandingValidationError("يرجى اختيار ملف صورة أولاً.")
    if getattr(uploaded_file, 'size', 0) > MAX_IMAGE_BYTES:
        raise BrandingValidationError("حجم الملف المرفوع يتجاوز 3 ميجابايت.")
    raw = uploaded_file.read()
    return validate_image_bytes(raw, filename_hint=getattr(uploaded_file, 'name', ''), prefix=prefix)


def _assert_safe_public_url(url: str) -> str:
    """
    Strictly validates a URL against SSRF:
      - Only http / https schemes allowed.
      - Hostname must resolve ONLY to global public IP addresses (blocks private, loopback,
        link-local, cloud metadata 169.254.169.254, multicast, reserved, unspecified).
    """
    cleaned = (url or '').strip()
    if not cleaned:
        raise BrandingValidationError("يرجى إدخال رابط الصورة على الإنترنت.")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ('http', 'https'):
        raise BrandingValidationError("يُسمح فقط بروابط الإنترنت القياسية (http:// أو https://).")
    hostname = (parsed.hostname or '').strip().lower()
    if not hostname or hostname in ('localhost', 'localhost.localdomain') or hostname.endswith('.local'):
        raise BrandingValidationError("محظور أمنياً: لا يُسمح بتنزيل شعارات من عناوين محلية أو داخلية.")
    if parsed.port and parsed.port not in (80, 443, 8080, 8443):
        raise BrandingValidationError("محظور أمنياً: المنفذ المطلوب في الرابط غير مسموح به.")

    # Direct IP literal check first
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if not ip_obj.is_global:
            raise BrandingValidationError("محظور أمنياً: لا يُسمح بالوصول إلى عناوين IP داخلية أو خاصة.")
    except ValueError:
        pass

    # DNS resolution check
    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise BrandingValidationError("تعذر الوصول إلى النطاق المدخل في الرابط؛ يرجى التحقق من صحة الرابط.")

    if not addr_infos:
        raise BrandingValidationError("تعذر حل عنوان الخادم للرابط المدخل.")

    for info in addr_infos:
        sock_ip = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(sock_ip)
        except ValueError:
            raise BrandingValidationError("عنوان الشبكة الناتج عن الرابط غير صالح.")
        if not ip_obj.is_global or ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            raise BrandingValidationError("محظور أمنياً (SSRF): الرابط يشير إلى عنوان شبكة داخلية أو محجوزة.")

    return cleaned


class _SSRFSafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _assert_safe_public_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def download_logo_from_url(url: str, prefix: str = 'logo_net') -> ContentFile:
    """
    Safely downloads an image from a public internet URL with strict SSRF protection,
    streaming size cap (3 MB), and Pillow/SVG verification, returning a local ContentFile.
    """
    safe_url = _assert_safe_public_url(url)
    opener = urllib.request.build_opener(_SSRFSafeRedirectHandler)
    req = urllib.request.Request(
        safe_url,
        headers={
            'User-Agent': 'CAQA-Yemen-Portal-LogoFetcher/1.0',
            'Accept': 'image/png,image/jpeg,image/webp,image/svg+xml,image/*;q=0.8',
        },
    )
    try:
        with opener.open(req, timeout=DOWNLOAD_TIMEOUT_SECONDS) as resp:
            content_length = resp.headers.get('Content-Length')
            if content_length and content_length.isdigit() and int(content_length) > MAX_IMAGE_BYTES:
                raise BrandingValidationError("حجم الشعار على الرابط يتجاوز الحد المسموح (3 ميجابايت).")
            chunks = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    raise BrandingValidationError("حجم الشعار الذي يتم تنزيله يتجاوز 3 ميجابايت.")
                chunks.append(chunk)
            raw_bytes = b''.join(chunks)
    except BrandingValidationError:
        raise
    except urllib.error.HTTPError as exc:
        raise BrandingValidationError(f"تعذر تنزيل الشعار من الرابط (رمز الاستجابة HTTP {exc.code}).")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrandingValidationError("تعذر الاتصال بالرابط المدخل أو انتهت مهلة التنزيل. يمكنك رفع الصورة من جهازك أو اختيار شعار جاهز.")

    filename_hint = urllib.parse.urlparse(safe_url).path.rsplit('/', 1)[-1]
    return validate_image_bytes(raw_bytes, filename_hint=filename_hint, prefix=prefix)


def decode_canvas_signature_data_url(data_url: str, prefix: str = 'sig_draw') -> ContentFile:
    """
    Decodes an HTML5 Canvas data URL ('data:image/png;base64,...'), verifies PNG integrity,
    and ensures the user actually drew a non-empty signature.
    """
    val = (data_url or '').strip()
    if not val.startswith('data:image/png;base64,'):
        raise BrandingValidationError("بيانات التوقيع المرسوم غير صالحة (يجب أن تكون بصيغة PNG).")
    b64_part = val.split(',', 1)[1]
    try:
        raw = base64.b64decode(b64_part, validate=True)
    except Exception:
        raise BrandingValidationError("تعذر فك ترميز رسم التوقيع.")

    if not raw or len(raw) > MAX_CANVAS_BYTES:
        raise BrandingValidationError("حجم التوقيع المرسوم غير صالح أو يتجاوز 2 ميجابايت.")

    try:
        img = Image.open(io.BytesIO(raw))
        if (img.format or '').upper() != 'PNG':
            raise BrandingValidationError("صيغة التوقيع المرسوم يجب أن تكون PNG.")
        rgba = img.convert('RGBA')
        alpha = rgba.split()[-1]
        if alpha.getbbox() is None:
            raise BrandingValidationError("لوحة التوقيع فارغة! يرجى رسم توقيعك قبل الحفظ.")
    except BrandingValidationError:
        raise
    except Exception:
        raise BrandingValidationError("ملف التوقيع المرسوم تالف أو غير صالح.")

    return ContentFile(raw, name=f"{prefix}_{uuid.uuid4().hex[:12]}.png")


# ==============================================================================
# BUILT-IN HIGH-DPI SVG GENERATORS (LOGOS, SIGNATURES, STAMPS)
# ==============================================================================

def generate_logo_svg_markup(
    preset_code: str,
    title: str,
    subtitle: str = '',
    primary_color: str = '#0b6848',
    accent_color: str = '#c59d30',
) -> str:
    """Generates a crisp, print-ready, XSS-safe SVG emblem for a College, University, Council, or MOHE."""
    valid_codes = {c for c, _, _ in LOGO_PRESETS}
    code = preset_code if preset_code in valid_codes else 'SHIELD_ACADEMIC'
    p_col = _safe_hex(primary_color, '#0b6848')
    a_col = _safe_hex(accent_color, '#c59d30')
    t_main = _clean_text(title or 'الشعار الرسمي', 34)
    t_sub = _clean_text(subtitle or 'الجمهورية اليمنية', 38)

    if code == 'CIRCULAR_SEAL':
        body = f'''
        <circle cx="150" cy="150" r="136" fill="#ffffff" stroke="{p_col}" stroke-width="7"/>
        <circle cx="150" cy="150" r="122" fill="none" stroke="{a_col}" stroke-width="2.5" stroke-dasharray="6,4"/>
        <circle cx="150" cy="150" r="96" fill="{p_col}" fill-opacity="0.08" stroke="{p_col}" stroke-width="2"/>
        <path d="M108 118 L150 96 L192 118 L150 136 Z" fill="{p_col}"/>
        <rect x="124" y="138" width="10" height="36" rx="2" fill="{p_col}"/>
        <rect x="145" y="138" width="10" height="36" rx="2" fill="{a_col}"/>
        <rect x="166" y="138" width="10" height="36" rx="2" fill="{p_col}"/>
        <rect x="114" y="176" width="72" height="7" rx="3" fill="{p_col}"/>
        <circle cx="46" cy="150" r="4" fill="{a_col}"/>
        <circle cx="254" cy="150" r="4" fill="{a_col}"/>
        <text x="150" y="74" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="14" font-weight="700" fill="{p_col}">{t_sub}</text>
        <text x="150" y="218" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="15" font-weight="800" fill="{p_col}">{t_main}</text>
        '''
    elif code == 'SOVEREIGN_CREST':
        body = f'''
        <circle cx="150" cy="150" r="138" fill="#ffffff" stroke="{a_col}" stroke-width="6"/>
        <circle cx="150" cy="150" r="126" fill="{p_col}"/>
        <circle cx="150" cy="150" r="114" fill="none" stroke="{a_col}" stroke-width="2"/>
        <path d="M150 64 L161 90 L189 92 L167 110 L174 137 L150 122 L126 137 L133 110 L111 92 L139 90 Z" fill="{a_col}"/>
        <path d="M92 162 Q150 144 208 162 L202 184 Q150 168 98 184 Z" fill="#ffffff" fill-opacity="0.95"/>
        <text x="150" y="177" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="13" font-weight="800" fill="{p_col}">{t_main}</text>
        <text x="150" y="216" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="12" font-weight="700" fill="#ffffff">{t_sub}</text>
        '''
    elif code == 'MEDICAL_EMBLEM':
        body = f'''
        <circle cx="150" cy="150" r="136" fill="#ffffff" stroke="{p_col}" stroke-width="6"/>
        <circle cx="150" cy="150" r="122" fill="{p_col}" fill-opacity="0.07" stroke="{a_col}" stroke-width="2"/>
        <rect x="136" y="74" width="28" height="96" rx="6" fill="{p_col}"/>
        <rect x="102" y="108" width="96" height="28" rx="6" fill="{p_col}"/>
        <circle cx="150" cy="122" r="12" fill="{a_col}"/>
        <line x1="65" y1="194" x2="235" y2="194" stroke="{a_col}" stroke-width="2"/>
        <text x="150" y="218" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="14" font-weight="800" fill="{p_col}">{t_main}</text>
        <text x="150" y="242" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="11" font-weight="600" fill="#475569">{t_sub}</text>
        '''
    elif code == 'ENGINEERING_HEX':
        body = f'''
        <polygon points="150,16 268,84 268,216 150,284 32,216 32,84" fill="#ffffff" stroke="{p_col}" stroke-width="7"/>
        <polygon points="150,32 254,92 254,208 150,268 46,208 46,92" fill="{p_col}" fill-opacity="0.08" stroke="{a_col}" stroke-width="2.5"/>
        <circle cx="150" cy="118" r="32" fill="none" stroke="{p_col}" stroke-width="7" stroke-dasharray="12,6"/>
        <circle cx="150" cy="118" r="14" fill="{a_col}"/>
        <text x="150" y="186" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="14" font-weight="800" fill="{p_col}">{t_main}</text>
        <text x="150" y="210" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="11" font-weight="600" fill="#475569">{t_sub}</text>
        '''
    elif code == 'MODERN_MONOGRAM':
        body = f'''
        <rect x="18" y="18" width="264" height="264" rx="54" fill="{p_col}"/>
        <rect x="30" y="30" width="240" height="240" rx="44" fill="none" stroke="{a_col}" stroke-width="3"/>
        <path d="M90 120 Q150 92 210 120 L210 162 Q150 138 90 162 Z" fill="#ffffff" fill-opacity="0.95"/>
        <line x1="150" y1="106" x2="150" y2="150" stroke="{p_col}" stroke-width="3"/>
        <circle cx="150" cy="78" r="12" fill="{a_col}"/>
        <text x="150" y="202" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="15" font-weight="800" fill="#ffffff">{t_main}</text>
        <text x="150" y="228" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="12" font-weight="600" fill="{a_col}">{t_sub}</text>
        '''
    else:  # SHIELD_ACADEMIC
        body = f'''
        <path d="M150 16 L256 54 L244 176 C236 226 196 264 150 284 C104 264 64 226 56 176 L44 54 Z" fill="{p_col}" stroke="{a_col}" stroke-width="6"/>
        <path d="M150 32 L240 64 L230 172 C223 214 189 248 150 266 C111 248 77 214 70 172 L60 64 Z" fill="#ffffff" fill-opacity="0.96"/>
        <path d="M96 112 Q123 98 150 112 Q177 98 204 112 L204 152 Q177 138 150 152 Q123 138 96 152 Z" fill="{p_col}"/>
        <line x1="150" y1="112" x2="150" y2="152" stroke="{a_col}" stroke-width="3"/>
        <circle cx="150" cy="82" r="10" fill="{a_col}"/>
        <text x="150" y="190" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="14" font-weight="800" fill="{p_col}">{t_main}</text>
        <text x="150" y="214" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="11" font-weight="600" fill="#475569">{t_sub}</text>
        '''

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300" width="300" height="300">\n'
        f'{body}\n'
        '</svg>\n'
    )


def generate_logo_svg_file(
    preset_code: str,
    title: str,
    subtitle: str = '',
    primary_color: str = '#0b6848',
    accent_color: str = '#c59d30',
    prefix: str = 'logo_preset',
) -> ContentFile:
    svg = generate_logo_svg_markup(preset_code, title, subtitle, primary_color, accent_color)
    return ContentFile(svg.encode('utf-8'), name=f"{prefix}_{uuid.uuid4().hex[:12]}.svg")


def generate_signature_svg_markup(
    preset_code: str,
    display_name: str,
    subtitle: str = '',
    ink_color: str = '#0a2e6e',
) -> str:
    """Generates a crisp, transparent-background artistic electronic signature SVG."""
    valid_codes = {c for c, _ in SIGNATURE_PRESETS}
    code = preset_code if preset_code in valid_codes else 'CALLIGRAPHY_FLOURISH'
    ink = _safe_hex(ink_color, '#0a2e6e')
    name = _clean_text(display_name or 'التوقيع المعتمد', 36)
    sub = _clean_text(subtitle or '', 42)

    if code == 'EXECUTIVE_SLANT':
        body = f'''
        <g transform="skewX(-12) translate(22, 0)">
            <text x="190" y="68" text-anchor="middle" font-family="Amiri, 'Traditional Arabic', Georgia, serif" font-size="34" font-style="italic" font-weight="700" fill="{ink}">{name}</text>
        </g>
        <path d="M55 86 C130 72, 260 104, 345 78" fill="none" stroke="{ink}" stroke-width="2.6" stroke-linecap="round"/>
        <path d="M110 96 C175 90, 240 102, 295 92" fill="none" stroke="{ink}" stroke-width="1.3" stroke-linecap="round" opacity="0.7"/>
        '''
    elif code == 'ACADEMIC_FORMAL':
        body = f'''
        <text x="200" y="56" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="26" font-weight="800" fill="{ink}">{name}</text>
        <line x1="65" y1="68" x2="335" y2="68" stroke="{ink}" stroke-width="2"/>
        <line x1="95" y1="73" x2="305" y2="73" stroke="{ink}" stroke-width="1" opacity="0.6"/>
        <text x="200" y="96" text-anchor="middle" font-family="Cairo, Tajawal, Arial, sans-serif" font-size="13" font-weight="600" fill="{ink}" opacity="0.85">{sub}</text>
        '''
    elif code == 'ROYAL_ARCHIVE':
        body = f'''
        <path d="M40 24 Q200 8 360 24" fill="none" stroke="{ink}" stroke-width="1.2" opacity="0.45"/>
        <text x="200" y="64" text-anchor="middle" font-family="Amiri, 'Traditional Arabic', serif" font-size="33" font-weight="700" fill="{ink}">{name}</text>
        <path d="M70 80 Q200 104 330 76" fill="none" stroke="{ink}" stroke-width="2.4" stroke-linecap="round"/>
        <circle cx="200" cy="96" r="2.6" fill="{ink}"/>
        <circle cx="188" cy="96" r="2.0" fill="{ink}" opacity="0.7"/>
        <circle cx="212" cy="96" r="2.0" fill="{ink}" opacity="0.7"/>
        '''
    elif code == 'MINIMAL_MODERN':
        body = f'''
        <text x="200" y="64" text-anchor="middle" font-family="Tajawal, Cairo, sans-serif" font-size="28" font-weight="700" fill="{ink}">{name}</text>
        <path d="M115 80 L285 80" stroke="{ink}" stroke-width="2.5" stroke-linecap="round"/>
        <text x="200" y="100" text-anchor="middle" font-family="Tajawal, Cairo, sans-serif" font-size="12" fill="{ink}" opacity="0.75">{sub}</text>
        '''
    elif code == 'SEALED_INITIALS':
        body = f'''
        <rect x="20" y="14" width="360" height="92" rx="12" fill="none" stroke="{ink}" stroke-width="1.8" stroke-dasharray="6,3" opacity="0.65"/>
        <text x="200" y="56" text-anchor="middle" font-family="Amiri, 'Traditional Arabic', serif" font-size="28" font-weight="700" fill="{ink}">{name}</text>
        <path d="M75 70 C150 62, 250 82, 325 68" fill="none" stroke="{ink}" stroke-width="2" stroke-linecap="round"/>
        <text x="200" y="94" text-anchor="middle" font-family="Cairo, sans-serif" font-size="11" font-weight="700" fill="{ink}" opacity="0.8">توقيع إلكتروني معتمد • {sub}</text>
        '''
    else:  # CALLIGRAPHY_FLOURISH
        body = f'''
        <text x="200" y="62" text-anchor="middle" font-family="Amiri, 'Traditional Arabic', 'Times New Roman', serif" font-size="34" font-weight="700" fill="{ink}">{name}</text>
        <path d="M62 84 Q140 64 210 82 T344 74" fill="none" stroke="{ink}" stroke-width="2.8" stroke-linecap="round"/>
        <path d="M126 94 Q200 104 282 90" fill="none" stroke="{ink}" stroke-width="1.4" stroke-linecap="round" opacity="0.75"/>
        '''

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 120" width="400" height="120">\n'
        f'{body}\n'
        '</svg>\n'
    )


def generate_signature_svg_file(
    preset_code: str,
    display_name: str,
    subtitle: str = '',
    ink_color: str = '#0a2e6e',
    prefix: str = 'sig_preset',
) -> ContentFile:
    svg = generate_signature_svg_markup(preset_code, display_name, subtitle, ink_color)
    return ContentFile(svg.encode('utf-8'), name=f"{prefix}_{uuid.uuid4().hex[:12]}.svg")


def generate_stamp_svg_markup(
    preset_code: str,
    org_name: str,
    role_title: str,
    person_name: str,
    ink_color: str = '#0a2e6e',
) -> str:
    """Generates an authentic, transparent-background official rubber-stamp SVG."""
    valid_codes = {c for c, _ in STAMP_PRESETS}
    code = preset_code if preset_code in valid_codes else 'CIRCULAR_DOUBLE'
    ink = _safe_hex(ink_color, '#0a2e6e')
    org = _clean_text(org_name or 'مجلس الاعتماد الأكاديمي - اليمن', 34)
    role = _clean_text(role_title or 'ختم رسمي معتمد', 32)
    person = _clean_text(person_name or '', 30)

    if code == 'CIRCULAR_STARS':
        body = f'''
        <circle cx="130" cy="130" r="118" fill="none" stroke="{ink}" stroke-width="5"/>
        <circle cx="130" cy="130" r="108" fill="none" stroke="{ink}" stroke-width="1.8" stroke-dasharray="4,4"/>
        <circle cx="130" cy="130" r="76" fill="none" stroke="{ink}" stroke-width="2"/>
        <text x="130" y="54" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="11" font-weight="800" fill="{ink}">★ {org} ★</text>
        <line x1="66" y1="104" x2="194" y2="104" stroke="{ink}" stroke-width="1.5"/>
        <text x="130" y="128" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="13" font-weight="800" fill="{ink}">{role}</text>
        <line x1="66" y1="146" x2="194" y2="146" stroke="{ink}" stroke-width="1.5"/>
        <text x="130" y="172" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="12" font-weight="700" fill="{ink}">{person}</text>
        <text x="130" y="216" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="10" font-weight="700" fill="{ink}">★ ختم إلكتروني معتمد ★</text>
        '''
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 260" width="260" height="260">\n'
            f'{body}\n'
            '</svg>\n'
        )
    elif code == 'OVAL_ACADEMIC':
        body = f'''
        <ellipse cx="160" cy="95" rx="146" ry="82" fill="none" stroke="{ink}" stroke-width="4.5"/>
        <ellipse cx="160" cy="95" rx="136" ry="72" fill="none" stroke="{ink}" stroke-width="1.6"/>
        <text x="160" y="54" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="12" font-weight="800" fill="{ink}">{org}</text>
        <line x1="48" y1="68" x2="272" y2="68" stroke="{ink}" stroke-width="1.4"/>
        <text x="160" y="96" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="14" font-weight="800" fill="{ink}">{role}</text>
        <line x1="48" y1="112" x2="272" y2="112" stroke="{ink}" stroke-width="1.4"/>
        <text x="160" y="136" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="12" font-weight="700" fill="{ink}">{person}</text>
        <text x="160" y="156" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="9.5" font-weight="700" fill="{ink}">الجمهورية اليمنية — معتمد إلكترونياً</text>
        '''
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 190" width="320" height="190">\n'
            f'{body}\n'
            '</svg>\n'
        )
    elif code == 'RECT_OFFICIAL':
        body = f'''
        <rect x="10" y="10" width="300" height="130" rx="10" fill="none" stroke="{ink}" stroke-width="4.5"/>
        <rect x="18" y="18" width="284" height="114" rx="6" fill="none" stroke="{ink}" stroke-width="1.5"/>
        <text x="160" y="46" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="12" font-weight="800" fill="{ink}">{org}</text>
        <line x1="30" y1="58" x2="290" y2="58" stroke="{ink}" stroke-width="1.5"/>
        <text x="160" y="84" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="15" font-weight="800" fill="{ink}">{role}</text>
        <text x="160" y="108" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="12" font-weight="700" fill="{ink}">{person}</text>
        <text x="160" y="125" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="9.5" font-weight="700" fill="{ink}">ختم رسمي معتمد — بوابة الاعتماد الأكاديمي</text>
        '''
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 150" width="320" height="150">\n'
            f'{body}\n'
            '</svg>\n'
        )
    else:  # CIRCULAR_DOUBLE
        body = f'''
        <circle cx="130" cy="130" r="118" fill="none" stroke="{ink}" stroke-width="5"/>
        <circle cx="130" cy="130" r="109" fill="none" stroke="{ink}" stroke-width="2"/>
        <circle cx="130" cy="130" r="78" fill="none" stroke="{ink}" stroke-width="1.8"/>
        <text x="130" y="48" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="10.5" font-weight="800" fill="{ink}">الجمهورية اليمنية</text>
        <text x="130" y="68" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="10.5" font-weight="800" fill="{ink}">{org}</text>
        <line x1="60" y1="106" x2="200" y2="106" stroke="{ink}" stroke-width="1.8"/>
        <text x="130" y="132" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="13" font-weight="800" fill="{ink}">{role}</text>
        <line x1="60" y1="150" x2="200" y2="150" stroke="{ink}" stroke-width="1.8"/>
        <text x="130" y="176" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="11.5" font-weight="700" fill="{ink}">{person}</text>
        <text x="130" y="218" text-anchor="middle" font-family="Cairo, Tajawal, sans-serif" font-size="10" font-weight="700" fill="{ink}">• ختم رسمي معتمد •</text>
        '''
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 260" width="260" height="260">\n'
            f'{body}\n'
            '</svg>\n'
        )


def generate_stamp_svg_file(
    preset_code: str,
    org_name: str,
    role_title: str,
    person_name: str,
    ink_color: str = '#0a2e6e',
    prefix: str = 'stamp_preset',
) -> ContentFile:
    svg = generate_stamp_svg_markup(preset_code, org_name, role_title, person_name, ink_color)
    return ContentFile(svg.encode('utf-8'), name=f"{prefix}_{uuid.uuid4().hex[:12]}.svg")


def compute_signature_stamp_hash(user, sig_bytes: bytes = b'', stamp_bytes: bytes = b'') -> str:
    """Computes a tamper-evident SHA-256 verification digest for a user's signature & stamp."""
    h = hashlib.sha256()
    h.update(f"CAQA-SIG:{user.pk}:{user.username}:{user.role}:".encode('utf-8'))
    h.update(sig_bytes or b'')
    h.update(b'|STAMP|')
    h.update(stamp_bytes or b'')
    return h.hexdigest()
