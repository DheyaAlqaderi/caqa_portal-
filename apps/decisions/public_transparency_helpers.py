"""
Shared helper utilities for the 3 Public Transparency Pillars:
  1. Official Press Releases & Accreditation Announcements (/decisions/news/)
  2. National Accreditation Registry & Unified Verification (/registry/)
  3. Interactive Universities Directory (/institutions/ & /registry/institutions/<pk>/)
"""
from datetime import date
from django.utils import timezone


def format_arabic_duration(days):
    """Formats a positive or negative day delta into a clean Arabic human-readable string."""
    if days is None:
        return "غير محددة"
    abs_days = abs(int(days))
    years = abs_days // 365
    rem = abs_days % 365
    months = rem // 30
    d = rem % 30

    parts = []
    if years:
        if years == 1:
            parts.append("سنة")
        elif years == 2:
            parts.append("سنتان")
        elif 3 <= years <= 10:
            parts.append(f"{years} سنوات")
        else:
            parts.append(f"{years} سنة")
    if months:
        if months == 1:
            parts.append("شهر")
        elif months == 2:
            parts.append("شهران")
        elif 3 <= months <= 10:
            parts.append(f"{months} أشهر")
        else:
            parts.append(f"{months} شهراً")
    if not parts:
        if d == 0:
            return "ينتهي اليوم" if days >= 0 else "انتهى اليوم"
        if d == 1:
            parts.append("يوم واحد")
        elif d == 2:
            parts.append("يومان")
        elif 3 <= d <= 10:
            parts.append(f"{d} أيام")
        else:
            parts.append(f"{d} يوماً")

    joined = " و".join(parts)
    if days >= 0:
        return f"متبقي {joined}"
    return f"منتهٍ منذ {joined}"


def resolve_application_college(application):
    """Returns the College associated with an AccreditationApplication, if any."""
    if not application:
        return None
    if getattr(application, 'college_id', None):
        return application.college
    prog = getattr(application, 'program', None)
    if prog and getattr(prog, 'college_id', None):
        return prog.college
    return None


def compute_certificate_validity(cert, today=None):
    """
    Computes live validity status, remaining duration, progress bar percentage,
    and student/parent warning banners for an AccreditationCertificate.
    """
    today = today or timezone.localdate()
    decision = cert.decision
    start_date = decision.start_date or cert.issue_date
    expiry_date = decision.expiry_date

    remaining_days = (expiry_date - today).days if expiry_date else None
    is_past_expiry = (remaining_days is not None and remaining_days < 0)

    # Progress bar represents remaining validity % (100 = brand new, 0 = expired)
    progress_percent = 100
    progress_color = 'success'
    if start_date and expiry_date and expiry_date > start_date:
        total_days = (expiry_date - start_date).days
        if remaining_days is not None:
            if remaining_days <= 0:
                progress_percent = 0
                progress_color = 'danger'
            else:
                progress_percent = max(3, min(100, int(round((remaining_days / total_days) * 100))))
                if progress_percent <= 15:
                    progress_color = 'danger'
                elif progress_percent <= 35:
                    progress_color = 'warning'
                else:
                    progress_color = 'success'

    if cert.is_revoked or cert.status == 'REVOKED':
        reason = cert.revocation_reason or "صدور قرار رسمي بسحب وإلغاء شهادة الاعتماد."
        decree_txt = f" (بموجب القرار: {cert.revocation_decree})" if cert.revocation_decree else ""
        return {
            'effective_status': 'REVOKED',
            'verdict_level': 'RED',
            'is_valid': False,
            'is_warning': True,
            'badge_class': 'bg-danger text-white',
            'border_class': 'border-danger',
            'status_label': 'مسحوبة وملغاة نهائياً',
            'short_label': 'مسحوبة / ملغاة',
            'remaining_days': remaining_days,
            'remaining_label': 'الشهادة ملغاة ولا يُعتد بها',
            'progress_percent': 0,
            'progress_color': 'danger',
            'warning_message': f"تحذير رسمي للطلبة وأولياء الأمور وسوق العمل: تم سحب وإلغاء هذه الشهادة نهائياً{decree_txt}. السبب: {reason}",
        }

    if cert.status == 'SUSPENDED':
        reason = cert.revocation_reason or "تعليق مؤقت لحين استيفاء متطلبات الجودة."
        return {
            'effective_status': 'SUSPENDED',
            'verdict_level': 'RED',
            'is_valid': False,
            'is_warning': True,
            'badge_class': 'bg-danger text-white',
            'border_class': 'border-danger',
            'status_label': 'معلّقة مؤقتاً بقرار رسمي',
            'short_label': 'معلّقة مؤقتاً',
            'remaining_days': remaining_days,
            'remaining_label': 'الاعتماد معلّق مؤقتاً',
            'progress_percent': 0,
            'progress_color': 'danger',
            'warning_message': f"تنبيه تحذيري: هذه الشهادة معلّقة مؤقتاً بقرار من مجلس الاعتماد الأكاديمي ولا تعد سارية حالياً. التفاصيل: {reason}",
        }

    if cert.status == 'EXPIRED' or is_past_expiry:
        return {
            'effective_status': 'EXPIRED',
            'verdict_level': 'RED',
            'is_valid': False,
            'is_warning': True,
            'badge_class': 'bg-danger bg-opacity-75 text-white',
            'border_class': 'border-danger',
            'status_label': 'منتهية المدة الزمنية',
            'short_label': 'منتهية الصلاحية',
            'remaining_days': remaining_days,
            'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'منتهية الصلاحية',
            'progress_percent': 0,
            'progress_color': 'danger',
            'warning_message': f"تنبيه: انتهت مدة سريان هذه الشهادة بتاريخ ({expiry_date or '—'}) ولم تُجدد بعد في السجل الوطني.",
        }

    if cert.status == 'SUPERSEDED':
        return {
            'effective_status': 'SUPERSEDED',
            'verdict_level': 'GRAY',
            'is_valid': False,
            'is_warning': False,
            'badge_class': 'bg-secondary text-white',
            'border_class': 'border-secondary',
            'status_label': 'مُستبدلة بشهادة أحدث',
            'short_label': 'مُستبدلة',
            'remaining_days': remaining_days,
            'remaining_label': 'تم تجديدها بشهادة أحدث',
            'progress_percent': 0,
            'progress_color': 'secondary',
            'warning_message': '',
        }

    # ACTIVE (Full or Conditional)
    if decision.decision_type == 'CONDITIONAL_ACCREDITATION':
        return {
            'effective_status': 'CONDITIONAL_ACTIVE',
            'verdict_level': 'AMBER',
            'is_valid': True,
            'is_warning': False,
            'badge_class': 'bg-warning text-dark',
            'border_class': 'border-warning',
            'status_label': 'اعتماد مشروط / مؤقت (سارٍ)',
            'short_label': 'اعتماد مشروط سارٍ',
            'remaining_days': remaining_days,
            'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'سارٍ حالياً',
            'progress_percent': progress_percent,
            'progress_color': 'warning' if progress_color == 'success' else progress_color,
            'warning_message': '',
        }

    return {
        'effective_status': 'FULL_ACTIVE',
        'verdict_level': 'GREEN',
        'is_valid': True,
        'is_warning': False,
        'badge_class': 'bg-success text-white',
        'border_class': 'border-success',
        'status_label': 'اعتماد كامل سارٍ ونافذ المفعول',
        'short_label': 'اعتماد كامل سارٍ',
        'remaining_days': remaining_days,
        'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'سارٍ ونافذ',
        'progress_percent': progress_percent,
        'progress_color': progress_color,
        'warning_message': '',
    }


def compute_license_validity(lic, today=None):
    """
    Computes live legal verdict for a HigherEducationLicense (INITIAL vs FINAL),
    enforcing Yemen Law No. 13/2005 admission rules for students & parents.
    """
    today = today or timezone.localdate()
    remaining_days = (lic.expiry_date - today).days if lic.expiry_date else None
    is_past_expiry = (remaining_days is not None and remaining_days < 0)

    if lic.status == 'REVOKED':
        return {
            'verdict_level': 'RED',
            'admission_permitted': False,
            'is_warning': True,
            'badge_class': 'bg-danger text-white',
            'status_label': 'ترخيص مسحوب وملغى نهائياً',
            'remaining_label': 'الترخيص ملغى نهائياً',
            'warning_message': (
                f"تحذير رسمي: تم سحب وإلغاء هذا الترخيص نهائياً بقرار من وزارة التعليم العالي. "
                f"يُحظر التسجيل أو القبول في هذا الكيان. {lic.status_notes or ''}"
            ).strip(),
        }

    if lic.status == 'ADMISSIONS_SUSPENDED':
        return {
            'verdict_level': 'RED',
            'admission_permitted': False,
            'is_warning': True,
            'badge_class': 'bg-danger text-white',
            'status_label': 'موقوف القبول مؤقتاً بقرار وزاري',
            'remaining_label': 'القبول موقوف مؤقتاً',
            'warning_message': (
                f"تحذير للطلبة وأولياء الأمور: القبول في هذا الكيان موقوف مؤقتاً بقرار من وزارة التعليم العالي. "
                f"{lic.status_notes or ''}"
            ).strip(),
        }

    if lic.status == 'EXPIRED' or is_past_expiry:
        return {
            'verdict_level': 'RED',
            'admission_permitted': False,
            'is_warning': True,
            'badge_class': 'bg-danger bg-opacity-75 text-white',
            'status_label': 'ترخيص منتهي المهلة / المدة',
            'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'منتهي المهلة',
            'warning_message': f"تنبيه: انتهت مهلة/مدة هذا الترخيص بتاريخ ({lic.expiry_date or '—'}).",
        }

    if lic.status == 'SUPERSEDED_BY_FINAL':
        return {
            'verdict_level': 'GRAY',
            'admission_permitted': False,
            'is_warning': False,
            'badge_class': 'bg-secondary text-white',
            'status_label': 'ترخيص أولي مُستبدل بالترخيص النهائي',
            'remaining_label': 'مُستبدل بترخيص نهائي',
            'warning_message': '',
        }

    if lic.license_type == 'INITIAL':
        return {
            'verdict_level': 'AMBER',
            'admission_permitted': False,
            'is_warning': True,
            'badge_class': 'bg-warning text-dark',
            'status_label': 'ترخيص أولي (مبدئي) للتجهيز فقط — القبول محظور قانوناً',
            'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'قيد مهلة التجهيز',
            'warning_message': (
                "تحذير قانوني هام للطلبة وأولياء الأمور (قانون الجامعات الأهلية رقم 13 لسنة 2005): "
                "هذا ترخيص أولي (مبدئي) لغرض التجهيز المادي والأكاديمي فقط، ويُحظر تماماً قبول أو تسجيل أي طالب "
                "أو بدء الدراسة قبل استكمال التقييم الميداني وصدور قرار الترخيص النهائي المعتمد من معالي وزير التعليم العالي."
            ),
        }

    # FINAL + ACTIVE
    return {
        'verdict_level': 'GREEN',
        'admission_permitted': True,
        'is_warning': False,
        'badge_class': 'bg-success text-white',
        'status_label': 'ترخيص نهائي سارٍ ومعتمد للقبول والدراسة',
        'remaining_label': format_arabic_duration(remaining_days) if remaining_days is not None else 'ترخيص نهائي سارٍ',
        'warning_message': '',
    }
