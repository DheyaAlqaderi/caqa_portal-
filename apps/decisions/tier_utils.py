"""
Single source of truth for Accreditation Tiers (الدرجات التصنيفية للاعتماد الأكاديمي):
  - GOLD   (ذهبي)
  - SILVER (فضي)
  - BRONZE (برونزي)
  - GOOD   (جيد)

Provides consistent Arabic labels, hex palettes, RGB tuples (for FPDF),
SVG seal gradient stops, Bootstrap badge classes, and FontAwesome icons across:
  1. Council Session Tiered Voting UI & Results Report
  2. Official HTML Certificate & Dynamic SVG Council Seal
  3. Official A4 Landscape PDF Certificate Export
  4. Public QR Verification & National Accreditation Registry
"""

TIER_PALETTES = {
    'GOLD': {
        'code': 'GOLD',
        'label': 'اعتماد ذهبي',
        'full_title': 'شهادة الاعتماد الأكاديمي — الدرجة الذهبية',
        'short_label': 'ذهبي',
        'seal_ribbon': 'اعتماد ذهبي',
        'seal_sub_en': '• GOLD TIER EXCELLENCE • CAQA YEMEN •',
        'icon': 'fa-crown',
        'primary_hex': '#B8860B',
        'accent_hex': '#D4AF37',
        'light_bg_hex': '#FFFDF2',
        'dark_hex': '#6B4C03',
        'text_hex': '#7A5600',
        'badge_style': 'background: linear-gradient(135deg, #b8860b 0%, #eab308 55%, #ca8a04 100%); color: #1f1600;',
        'progress_bg': '#D4AF37',
        'border_rgb': (184, 134, 11),
        'inner_border_rgb': (218, 165, 32),
        'title_rgb': (146, 102, 4),
        'seal_outer_stops': ('#FFF7B2', '#E6B800', '#B8860B', '#6E4E03'),
        'seal_inner_stops': ('#5A3E02', '#3B2801', '#211600'),
        'seal_text_color': '#FFFDF2',
        'seal_ribbon_text_color': '#2B1D00',
    },
    'SILVER': {
        'code': 'SILVER',
        'label': 'اعتماد فضي',
        'full_title': 'شهادة الاعتماد الأكاديمي — الدرجة الفضية',
        'short_label': 'فضي',
        'seal_ribbon': 'اعتماد فضي',
        'seal_sub_en': '• SILVER TIER DISTINCTION • CAQA YEMEN •',
        'icon': 'fa-medal',
        'primary_hex': '#64748B',
        'accent_hex': '#94A3B8',
        'light_bg_hex': '#F8FAFC',
        'dark_hex': '#334155',
        'text_hex': '#334155',
        'badge_style': 'background: linear-gradient(135deg, #64748b 0%, #cbd5e1 55%, #94a3b8 100%); color: #0f172a;',
        'progress_bg': '#94A3B8',
        'border_rgb': (100, 116, 139),
        'inner_border_rgb': (148, 163, 184),
        'title_rgb': (51, 65, 85),
        'seal_outer_stops': ('#F8FAFC', '#CBD5E1', '#94A3B8', '#475569'),
        'seal_inner_stops': ('#334155', '#1E293B', '#0F172A'),
        'seal_text_color': '#FFFFFF',
        'seal_ribbon_text_color': '#0F172A',
    },
    'BRONZE': {
        'code': 'BRONZE',
        'label': 'اعتماد برونزي',
        'full_title': 'شهادة الاعتماد الأكاديمي — الدرجة البرونزية',
        'short_label': 'برونزي',
        'seal_ribbon': 'اعتماد برونزي',
        'seal_sub_en': '• BRONZE TIER MERIT • CAQA YEMEN •',
        'icon': 'fa-award',
        'primary_hex': '#9A5B1F',
        'accent_hex': '#CD7F32',
        'light_bg_hex': '#FDF8F3',
        'dark_hex': '#5C310C',
        'text_hex': '#7C3F12',
        'badge_style': 'background: linear-gradient(135deg, #8c4a14 0%, #cd7f32 55%, #b46924 100%); color: #ffffff;',
        'progress_bg': '#CD7F32',
        'border_rgb': (154, 91, 31),
        'inner_border_rgb': (205, 127, 50),
        'title_rgb': (124, 63, 18),
        'seal_outer_stops': ('#F6CFA6', '#CD7F32', '#9A5B1F', '#5C310C'),
        'seal_inner_stops': ('#4E2709', '#361A05', '#200E02'),
        'seal_text_color': '#FFF7ED',
        'seal_ribbon_text_color': '#2B1404',
    },
    'GOOD': {
        'code': 'GOOD',
        'label': 'اعتماد بدرجة جيد',
        'full_title': 'شهادة الاعتماد الأكاديمي — درجة جيد',
        'short_label': 'جيد',
        'seal_ribbon': 'مُعتمد — جيد',
        'seal_sub_en': '• GOOD ACCREDITED STANDARD • CAQA YEMEN •',
        'icon': 'fa-circle-check',
        'primary_hex': '#0B6848',
        'accent_hex': '#10B981',
        'light_bg_hex': '#F3FBF7',
        'dark_hex': '#064E3B',
        'text_hex': '#065F46',
        'badge_style': 'background: linear-gradient(135deg, #0b6848 0%, #10b981 55%, #059669 100%); color: #ffffff;',
        'progress_bg': '#10B981',
        'border_rgb': (11, 104, 72),
        'inner_border_rgb': (16, 185, 129),
        'title_rgb': (11, 104, 72),
        'seal_outer_stops': ('#A7F3D0', '#34D399', '#059669', '#065F46'),
        'seal_inner_stops': ('#0E3D2F', '#0B2B21', '#061A14'),
        'seal_text_color': '#FFFFFF',
        'seal_ribbon_text_color': '#052E1F',
    },
}

DEFAULT_STANDARD_PALETTE = {
    'code': '',
    'label': 'اعتماد أكاديمي وطني',
    'full_title': 'شهادة اعتماد أكاديمي رسمي',
    'short_label': 'معتمد',
    'seal_ribbon': 'مُعـتـمَـد',
    'seal_sub_en': '• CAQA YEMEN • QUALITY & ACCREDITATION •',
    'icon': 'fa-certificate',
    'primary_hex': '#0B6848',
    'accent_hex': '#C49A45',
    'light_bg_hex': '#FFFDF9',
    'dark_hex': '#064E3B',
    'text_hex': '#0B6848',
    'badge_style': 'background-color: #0b6848; color: #ffffff;',
    'progress_bg': '#0B6848',
    'border_rgb': (11, 104, 72),
    'inner_border_rgb': (196, 154, 69),
    'title_rgb': (11, 104, 72),
    'seal_outer_stops': ('#FDF498', '#D4AF37', '#B08316', '#73540B'),
    'seal_inner_stops': ('#0E3D2F', '#0B2B21', '#061A14'),
    'seal_text_color': '#FFFFFF',
    'seal_ribbon_text_color': '#0B2545',
}

TIER_WEIGHTS = {
    'GOLD': 4,
    'SILVER': 3,
    'BRONZE': 2,
    'GOOD': 1,
}

TIER_ORDER = ('GOLD', 'SILVER', 'BRONZE', 'GOOD')


def get_tier_meta(tier_code):
    """Returns the complete styling & label metadata dictionary for a tier code."""
    key = (tier_code or '').strip().upper()
    return dict(TIER_PALETTES.get(key, DEFAULT_STANDARD_PALETTE))
