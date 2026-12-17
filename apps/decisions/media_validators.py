"""
Security validators for Media Center uploads (Images, Short Videos) & News Ticker Hex Colors.
التحقق الأمني من صيغ وحجم وبصمة ملفات الصور والفيديوهات القصيرة وألوان شريط الأخبار
"""
import os
import re
from django.core.exceptions import ValidationError


ALLOWED_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}
ALLOWED_VIDEO_EXTS = {'.mp4', '.webm', '.ogg', '.mov'}
MAX_IMAGE_SIZE_BYTES = 8 * 1024 * 1024      # 8 MB
MAX_VIDEO_SIZE_BYTES = 25 * 1024 * 1024     # 25 MB

_HEX_COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')


def _peek_header(file_obj, n: int = 32) -> bytes:
    """Safely reads the first n bytes of an uploaded/field file and restores stream position."""
    pos = None
    try:
        pos = file_obj.tell()
    except Exception:
        pos = 0
    try:
        file_obj.seek(0)
        head = file_obj.read(n)
    finally:
        try:
            file_obj.seek(pos if pos is not None else 0)
        except Exception:
            pass
    return head or b''


def validate_news_image(file_obj) -> None:
    """Validates image extension, file size (<= 8 MB), and binary magic signature."""
    if not file_obj:
        return
    name = getattr(file_obj, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValidationError(
            'صيغة الصورة غير مدعومة. الصيغ المسموحة فقط: JPG, JPEG, PNG, WebP, GIF.'
        )
    size = getattr(file_obj, 'size', None)
    if size is not None and size > MAX_IMAGE_SIZE_BYTES:
        raise ValidationError('حجم الصورة يتجاوز الحد الأقصى المسموح به (8 ميجابايت).')

    head = _peek_header(file_obj, 16)
    is_png = head.startswith(b'\x89PNG\r\n\x1a\n')
    is_jpeg = head.startswith(b'\xff\xd8\xff')
    is_gif = head.startswith(b'GIF87a') or head.startswith(b'GIF89a')
    is_webp = head[:4] == b'RIFF' and head[8:12] == b'WEBP'
    if not (is_png or is_jpeg or is_gif or is_webp):
        raise ValidationError('الملف المرفوع لا يطابق بصمة صورة صالحة (تم رفضه أمنياً).')


def validate_news_video(file_obj) -> None:
    """Validates short video extension, file size (<= 25 MB), and binary container header."""
    if not file_obj:
        return
    name = getattr(file_obj, 'name', '') or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        raise ValidationError(
            'صيغة الفيديو غير مدعومة. الصيغ المسموحة للفيديو القصير: MP4, WebM, OGG, MOV.'
        )
    size = getattr(file_obj, 'size', None)
    if size is not None and size > MAX_VIDEO_SIZE_BYTES:
        raise ValidationError('حجم الفيديو يتجاوز الحد الأقصى المسموح به للفيديو القصير (25 ميجابايت).')

    head = _peek_header(file_obj, 32)
    is_mp4_mov = (b'ftyp' in head[:16]) or (b'moov' in head[:16]) or (b'mdat' in head[:16])
    is_webm = head.startswith(b'\x1a\x45\xdf\xa3')
    is_ogg = head.startswith(b'OggS')
    if not (is_mp4_mov or is_webm or is_ogg):
        raise ValidationError('الملف المرفوع لا يطابق بصمة فيديو صالح (تم رفضه أمنياً).')


def validate_hex_color(value: str) -> None:
    """Strictly validates 6-digit Hex CSS color (#RRGGBB) to prevent CSS/HTML injection."""
    if not value or not _HEX_COLOR_RE.match(str(value).strip()):
        raise ValidationError('صيغة اللون غير صالحة. يجب استخدام رمز لون Hex مثل #FFFFFF أو #FACC15.')
