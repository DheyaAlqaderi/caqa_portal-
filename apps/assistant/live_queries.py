"""
CAQA Smart Assistant — Deep Live System Introspection & Workflow Tracker (Phase 2)
الاستعلام الحي العميق والآمن عن الطلبات بالأرقام، الجامعات، الكليات، التراخيص، الشهادات، والمعايير القطاعية
Strictly enforces RBAC & multi-tenant institution isolation.
"""
import re
from django.db.models import Count, Q

from apps.assistant.arabic_nlp import normalize_arabic


# Roles permitted to view cross-institution portal records (Council, MOHE, Sovereign, Admin)
_OVERSIGHT_ROLES = {
    'ADMIN',
    'IT_DIRECTOR',
    'COUNCIL_CHAIRMAN',
    'COUNCIL_VICE_CHAIRMAN',
    'BOARD_MEMBER',
    'COUNCIL_SECRETARY_GENERAL',
    'COUNCIL_SECRETARY',
    'DG_ACCREDITATION',
    'DG_EVALUATION',
    'DG_QUALITY',
    'DG_FINANCE_ADMIN',
    'LEGAL_DIRECTOR',
    'MEDIA_DIRECTOR',
    'MINISTER',
    'PRIME_MINISTER',
    'MOHE_EDUCATIONAL_SECTOR',
    'SUPREME_COUNCIL_HE',
    'MOHE_ADMISSIONS_DIRECTOR',
}

_UNIVERSITY_ROLES = {
    'UNIVERSITY_PRESIDENT',
    'INSTITUTION_OFFICER',
    'COLLEGE_DEAN',
    'COLLEGE_QUALITY_OFFICER',
}

# Reference Code Patterns across all portal workflows
_CERT_CODE_RE = re.compile(r'\b(CAQA-CERT-\d{4}-\d+)\b', re.IGNORECASE)
_APP_CODE_RE = re.compile(r'\b(CAQA-(?!CERT-)[A-Z]+-\d{4}-\d+)\b', re.IGNORECASE)
_OPEN_CODE_RE = re.compile(r'\b(OPEN-\d{4}-\d+)\b', re.IGNORECASE)
_GRV_CODE_RE = re.compile(r'\b(GRV-\d{4}-\d+)\b', re.IGNORECASE)
_IMP_CODE_RE = re.compile(r'\b(IMP-\d{4}-\d+)\b', re.IGNORECASE)


# Stage -> (Current Owner Arabic, Next Step Arabic) guidance maps
_APP_STATUS_GUIDE = {
    'DRAFT': ('مسؤول الجودة / مقدم الطلب بالجامعة', 'استكمال بيانات الطلب ورفعه لاعتماد عميد الكلية أو رئيس الجامعة.'),
    'PENDING_DEAN_APPROVAL': ('عميد الكلية', 'مراجعة الطلب واعتماده وإحالته إلى رئيس الجامعة.'),
    'PENDING_PRESIDENT_APPROVAL': ('رئيس الجامعة', 'التوقيع والاعتماد المؤسسي ورفع الطلب إلى سكرتارية مجلس الاعتماد.'),
    'PENDING_REVIEW': ('سكرتارية الأمانة العامة / مدير عام الاعتماد', 'مراجعة التواقيع والوثائق وإحالة الطلب إلى الشؤون المالية لتحديد التكلفة.'),
    'PENDING_FINANCE_ESTIMATION': ('مدير عام الشؤون المالية والإدارية', 'تحديد تكلفة الاعتماد وفق لائحة الرسوم وإعادتها عبر السكرتارية.'),
    'PENDING_DG_FINAL_DECISION': ('مدير عام الاعتماد والتراخيص', 'اعتماد المراجعة الأولية وإشعار الجامعة لبدء دراسة التقييم الذاتي.'),
    'ACCEPTED_PENDING_SELF_EVALUATION': ('مركز الجودة بالجامعة', 'إعداد دراسة التقييم الذاتي (SSR) ورفع الشواهد في بنك الأدلة.'),
    'SELF_EVALUATION_IN_PROGRESS': ('مركز الجودة بالجامعة', 'استكمال استجابات المؤشرات والشواهد وإقفال تقرير التقييم الذاتي ورفعه.'),
    'SELF_EVALUATION_SUBMITTED': ('سكرتارية الأمانة العامة / مدير عام الاعتماد', 'إجراء الفحص المكتبي للتقييم الذاتي والشواهد وإحالته للتقييم الخارجي.'),
    'DESK_UNDER_REVIEW': ('مدير عام الاعتماد والتراخيص', 'استكمال الفحص المكتبي وإقرار الاستيفاء أو طلب استكمال النواقص.'),
    'DESK_DEFICIENCY': ('مركز الجودة بالجامعة', 'استكمال الشواهد والنواقص المطلوبة من الفحص المكتبي وإعادة الإرسال.'),
    'DESK_ACCEPTED': ('مدير عام الاعتماد والتراخيص', 'إحالة تقرير الطلب وتقرير التقييم الذاتي والشواهد إلى مدير عام التقييم.'),
    'REFERRED_TO_EVALUATION': ('مدير عام التقييم والمراجعة الخارجية', 'تشكيل فريق التقييم الخارجي (رئيس وأعضاء) وإرسال التكليفات.'),
    'PANEL_ASSIGNED': ('فريق التقييم الخارجي / مدير عام التقييم', 'توقيع إقرارات النزاهة (COI) وإرسال خطة الزيارة الأولية وتوزيع المهام.'),
    'SITE_VISIT_SCHEDULED': ('فريق التقييم الخارجي والجامعة', 'تنفيذ الزيارة الميدانية وفق الجدول المعتمد ومعاينة المرافق والمقابلات.'),
    'SITE_VISIT_COMPLETED': ('رئيس فريق التقييم الخارجي', 'استلام تقارير الأعضاء وإعداد التقرير النهائي للتقييم الخارجي (المخرج 7).'),
    'DRAFT_REPORT_ISSUED': ('الجامعة / رئيس فريق التقييم الخارجي', 'مراجعة ملاحظات التصحيح الواقعي وإعداد النسخة النهائية للتقرير.'),
    'FINAL_REPORT_READY': ('الأمين العام للمجلس', 'تجميع الملف الجامع (التقارير الـ 4 + الإخلاء المالي) ورفعه لرئيس المجلس.'),
    'IN_COUNCIL_REVIEW': ('رئيس وأعضاء مجلس الإدارة', 'انعقاد الجلسة المكتملة النصاب والتصويت السري وإصدار القرار النهائي.'),
    'FULL_ACCREDITATION': ('مكتمل — مجلس الإدارة', 'إصدار الشهادة الرقمية (QR) ونشرها بالسجل الوطني وبدء دورة التحسين المستمر.'),
    'CONDITIONAL_ACCREDITATION': ('مكتمل — مجلس الإدارة (اعتماد مشروط)', 'تفعيل دورة التحسين لإغلاق الفجوات خلال المهلة المحددة.'),
    'DENIED': ('مكتمل — قرار رفض', 'يحق للجامعة تقديم طلب تظلم رسمي خلال المهلة القانونية.'),
    'REJECTED': ('مرفوض أولياً', 'مراجعة أسباب الرفض واستكمال المتطلبات قبل إعادة التقديم.'),
}

_OPEN_STAGE_GUIDE = {
    'STAGE_1_DRAFT': ('مقدم الطلب بالجامعة', 'استيفاء مؤشرات الجاهزية والوثائق الأساسية ورفع الطلب للاعتماد الداخلي.'),
    'STAGE_1_PENDING_DEAN': ('عميد الكلية', 'التوقيع والاعتماد الأكاديمي ورفع الطلب لرئيس الجامعة.'),
    'STAGE_1_PENDING_PRESIDENT': ('رئيس الجامعة', 'التوقيع المؤسسي ورفع الطلب إلى وزارة التعليم العالي.'),
    'STAGE_2_MINISTRY_SCREENING': ('قطاع الشؤون التعليمية بوزارة التعليم العالي', 'فحص دراسة الجدوى والضمان البنكي والتشبع والرفع للترخيص الأولي.'),
    'STAGE_2_PENDING_INITIAL_LICENSE': ('قطاع الشؤون التعليمية بوزارة التعليم العالي', 'إصدار شهادة الترخيص الأولي للكيان الأكاديمي.'),
    'STAGE_2_INITIAL_LICENSED_PREPARATION': ('الجامعة (تحت التجهيز بالترخيص الأولي)', 'استكمال تجهيز المباني والمعامل والكادر وإرسال إشعار الجاهزية لـ CAQA.'),
    'STAGE_3_FEES_PENDING': ('الشؤون المالية بالجامعة وCAQA', 'سداد رسوم تقييم جاهزية الافتتاح ورفع سند السداد.'),
    'STAGE_3_FEE_VERIFICATION': ('مدير عام الشؤون المالية بـ CAQA', 'التحقق من سند السداد وإصدار الإخلاء المالي.'),
    'STAGE_3_DESK_REVIEW': ('مدير عام الاعتماد والتراخيص بـ CAQA', 'الفحص المكتبي لمؤشرات جاهزية الافتتاح والإحالة للزيارة الميدانية.'),
    'STAGE_3_DEFICIENCY': ('الجامعة', 'استكمال النواقص المرصودة في الفحص المكتبي وإعادة الرفع.'),
    'STAGE_4_SITE_VISIT': ('مدير عام التقييم / اللجنة الميدانية', 'تشكيل اللجنة الميدانية ومعاينة المباني والمعامل ورفع تقرير الجاهزية والطاقة الاستيعابية.'),
    'STAGE_5_SECRETARIAT_MEMO': ('سكرتارية الأمانة العامة', 'إعداد المذكرة التجميعية ورفعها إلى الأمين العام.'),
    'STAGE_5_SECGEN_REVIEW': ('أمين عام مجلس الاعتماد', 'مراجعة الملف المتكامل ورفعه لرئيس المجلس لإدراجه في جدول أعمال الجلسة.'),
    'STAGE_5_BOARD_RECOMMENDATION': ('رئيس وأعضاء مجلس إدارة CAQA', 'التصويت السري في جلسة المجلس وإصدار توصية الجاهزية (كاملة/مشروطة/رفض).'),
    'STAGE_5_CONDITIONAL_FULFILLMENT': ('الجامعة', 'استيفاء شروط الجاهزية المشروطة ورفع الشواهد.'),
    'STAGE_5_CONDITIONAL_VERIFICATION': ('الأمانة العامة لـ CAQA', 'التحقق من استيفاء الشروط ورفع الملف للمجلس الأعلى والوزير.'),
    'STAGE_6_SUPREME_COUNCIL_APPROVAL': ('المجلس الأعلى للتعليم العالي', 'المصادقة السيادية على افتتاح الكيان وإحالة الملف لمعالي الوزير.'),
    'STAGE_6_MINISTRY_FINAL_LICENSE': ('معالي وزير التعليم العالي والبحث العلمي', 'إصدار قرار وشهادة الترخيص النهائي واعتماد الطاقة الاستيعابية.'),
    'STAGE_6_LICENSED': ('مكتمل — مرخّص نهائياً (بوابة القبول والتنسيق)', 'تفعيل البرنامج في بوابة القبول والتنسيق الموحد وحفظ الشهادة بخزينة التراخيص.'),
    'STAGE_6_DENIED': ('مكتمل — مرفوض', 'مراجعة أسباب الرفض واستيفاء المعايير المطلوبة.'),
}

_GRV_STATUS_GUIDE = {
    'DRAFT': ('مسؤول الجودة / رئيس الجامعة', 'استكمال عريضة التظلم وسند دفع الرسوم ورفع الطلب لسكرتارية الأمانة.'),
    'SUBMITTED': ('سكرتارية الأمانة العامة (القسم 6)', 'فحص المرفقات وإحالة التظلم إلى مدير عام الشؤون القانونية (التوقيع 1).'),
    'SENT_TO_LEGAL': ('مدير عام الشؤون القانونية', 'مراجعة التظلم قانونياً والتوقيع على سلامة الإجراءات وإعادته للسكرتارية.'),
    'UNDER_LEGAL_REVIEW': ('مدير عام الشؤون القانونية', 'استكمال الرأي القانوني والتوقيع وإعادة الملف للسكرتارية.'),
    'LEGAL_SIGNED_RETURNED_SEC': ('سكرتارية الأمانة العامة (القسم 6)', 'إحالة ملف التظلم الموقّع قانونياً إلى الأمين العام للمجلس.'),
    'SENT_TO_SECGEN': ('أمين عام المجلس', 'رفع ملف التظلم بمذكرة رسمية إلى رئيس المجلس.'),
    'SENT_TO_CHAIRMAN': ('رئيس مجلس الاعتماد', 'تشكيل لجنة التظلم من أعضاء المجلس (تعيين رئيس اللجنة ثم أعضائها).'),
    'COMMITTEE_ASSIGNED': ('رئيس وأعضاء لجنة التظلم', 'قبول التكليف وتوقيع إقرار النزاهة وعدم تعارض المصالح (COI).'),
    'COI_COMPLETED_AWAITING_DOSSIER': ('رئيس المجلس / الأمين العام', 'إرسال حزمة ملفات التظلم (التظلم + التقييم الذاتي + الخارجي + قرار المجلس) للجنة.'),
    'UNDER_COMMITTEE_INVESTIGATION': ('لجنة التظلم المكلّفة', 'فحص الملفات وإعداد تقرير لجنة التظلم وإرساله لتوقيع الشؤون القانونية.'),
    'COMMITTEE_REPORT_PENDING_LEGAL': ('مدير عام الشؤون القانونية', 'التوقيع القانوني الثاني على تقرير لجنة التظلم وإحالته لرئيس المجلس.'),
    'COMMITTEE_REPORT_SUBMITTED': ('رئيس مجلس الاعتماد / مدير الشؤون المالية', 'إصدار الإخلاء المالي وإنشاء جلسة تصويت تضم الملفات الـ 5 ودعوة المجلس.'),
    'REFERRED_TO_COUNCIL': ('مجلس الإدارة (جلسة التصويت)', 'التحقق من النصاب، التصويت السري، استخلاص المحضر، وإصدار قرار التظلم.'),
    'RULING_PENDING_LEGAL_SIGN': ('مدير عام الشؤون القانونية', 'التوقيع القانوني الثالث على قرار التظلم وإرساله رسمياً للجامعة.'),
    'FINAL_UPHELD': ('مكتمل — تأييد القرار السابق', 'إبلاغ الجامعة وإغلاق ملف التظلم.'),
    'FINAL_OVERTURNED_GRANTED': ('مكتمل — قبول التظلم وتعديل القرار', 'تحديث الشهادة والسجل الوطني + توجيه الشؤون المالية بإرجاع رسوم التظلم للجامعة.'),
    'FINAL_OVERTURNED_REEVALUATE': ('مكتمل — قبول التظلم بإعادة التقييم', 'تشكيل فريق خارجي جديد محايد + توجيه الشؤون المالية بإرجاع رسوم التظلم.'),
}

_SURV_STAGE_GUIDE = {
    'STAGE_1_OPENED': ('الأمانة العامة (المتابعة والتقييم)', 'تحديد الفجوات والجدول الزمني وإخطار الجامعة لرفع خطة التحسين.'),
    'STAGE_2_PLANNING': ('مركز الجودة بالجامعة', 'إعداد ورفع خطة التحسين التنفيذية (Action Plan) خلال المهلة المحددة.'),
    'STAGE_2_PLAN_REVIEW': ('الأمانة العامة (ضمان الجودة)', 'مراجعة خطة التحسين التنفيذية واعتمادها لبدء التنفيذ الميداني.'),
    'STAGE_2_EXECUTION': ('مركز الجودة بالجامعة', 'تنفيذ خطة التحسين ورفع تقرير الإنجاز الدوري مرفقاً بالشواهد الجديدة.'),
    'STAGE_3_DESK_REVIEW': ('لجنة المتابعة الفنية بالأمانة العامة', 'فحص تقرير التحسين والشواهد وتقرير الحاجة لزيارة تحقق ميدانية.'),
    'STAGE_3_NEEDS_REVISION': ('مركز الجودة بالجامعة', 'استدراك الملاحظات واستكمال الشواهد الناقصة خلال المهلة الإضافية.'),
    'STAGE_4_SITE_VISIT': ('مفتش الرقابة الميدانية / فريق التحقق', 'تنفيذ زيارة التحقق الميدانية ورفع تقرير التحقق للأمانة العامة.'),
    'STAGE_5_COMPARATIVE_ANALYSIS': ('الأمانة العامة (ضمان الجودة / الأمين العام)', 'دمج التقارير وإعداد تقرير مستوى إغلاق الفجوات ورفعه لمجلس الإدارة.'),
    'STAGE_6_BOARD_VOTING': ('رئيس وأعضاء مجلس الإدارة', 'مناقشة الملف والتصويت على (اعتماد كامل / تمديد بإنذار / تعليق أو سحب).'),
    'STAGE_6_DECIDED': ('مكتمل — صدر القرار النهائي', 'تم تحديث سجل القرارات والشهادة الرقمية والسجل الوطني وفق قرار المجلس.'),
}


def _is_oversight_user(user) -> bool:
    return bool(getattr(user, 'is_superuser', False)) or getattr(user, 'role', '') in _OVERSIGHT_ROLES


def _can_view_institution_private(user, institution_id) -> bool:
    if _is_oversight_user(user):
        return True
    user_inst = getattr(user, 'institution_id', None)
    return bool(user_inst and institution_id and user_inst == institution_id)


# ------------------------------------------------------------------------------
# 1. Real-Time Workflow Tracker by Reference Code (CAQA-*, OPEN-*, GRV-*, IMP-*)
# ------------------------------------------------------------------------------

def extract_reference_code(question: str) -> tuple[str, str] | None:
    """Detects a portal reference number inside the user's question."""
    text = (question or '').strip()
    for kind, pattern in (
        ('CERT', _CERT_CODE_RE),
        ('APP', _APP_CODE_RE),
        ('OPEN', _OPEN_CODE_RE),
        ('GRV', _GRV_CODE_RE),
        ('IMP', _IMP_CODE_RE),
    ):
        m = pattern.search(text)
        if m:
            return kind, m.group(1).upper()
    return None


def track_reference_code_live(user, question: str) -> dict | None:
    """
    Looks up an exact workflow record by reference code and returns a structured
    live status card with current owner, next step, and direct link — strictly RBAC-enforced.
    """
    found = extract_reference_code(question)
    if not found:
        return None

    kind, code = found
    from apps.accreditation.models import AccreditationApplication
    from apps.decisions.models import AccreditationCertificate
    from apps.grievances.models import GrievanceAppeal
    from apps.institutions.models import OpeningRequest
    from apps.surveillance.models import ImprovementSurveillanceCycle

    if kind == 'CERT':
        cert = (
            AccreditationCertificate.objects.select_related(
                'decision', 'decision__application', 'decision__application__institution',
                'decision__application__program',
            )
            .filter(national_registry_code__iexact=code)
            .first()
        )
        if not cert:
            return _not_found_reply(code, 'شهادة اعتماد في السجل الوطني')
        app = cert.decision.application
        if not cert.is_published_in_registry and not _can_view_institution_private(user, app.institution_id):
            return _forbidden_reply(code)
        target_name = app.program.name if app.program else 'اعتماد مؤسسي شامل للجامعة'
        status_ar = 'مسحوبة/ملغاة' if cert.is_revoked else cert.get_status_display()
        pub_ar = 'منشورة وموثّقة بالسجل الوطني ✅' if cert.is_published_in_registry else 'غير منشورة بعد بالسجل العام'
        answer = (
            f"### 🎓 التتبع الحي لشهادة الاعتماد: `{cert.national_registry_code}`\n\n"
            f"> **الحالة الحية الآن:** {status_ar} — {pub_ar}\n\n"
            f"| البيان | القيمة الحية من النظام |\n"
            f"|---|---|\n"
            f"| رمز الشهادة الوطني | `{cert.national_registry_code}` |\n"
            f"| المؤسسة التعليمية | {app.institution.name} |\n"
            f"| النطاق / البرنامج | {target_name} |\n"
            f"| المسار | {app.get_track_display()} |\n"
            f"| تاريخ الإصدار | {cert.issue_date} |\n"
            f"| حالة السريان | {status_ar} |"
        )
        return {
            'answer': answer,
            'links': [{'label': 'التحقق في السجل الوطني العام', 'url': '/registry/'}],
            'intent': 'LIVE_TRACKER',
        }

    if kind == 'APP':
        app = (
            AccreditationApplication.objects.select_related('institution', 'college', 'program', 'standard_version')
            .filter(application_number__iexact=code)
            .first()
        )
        if not app:
            return _not_found_reply(code, 'طلب اعتماد أكاديمي')
        if not _can_view_institution_private(user, app.institution_id):
            # Allow assigned external reviewer to view their assigned application
            is_assigned = app.external_review_assignments.filter(reviewer=user).exists() if hasattr(app, 'external_review_assignments') else False
            if not is_assigned:
                return _forbidden_reply(code)
        owner_ar, next_ar = _APP_STATUS_GUIDE.get(app.status, ('الأمانة العامة للمجلس', 'متابعة الإجراءات المعتمدة في صفحة الطلب.'))
        scope_name = app.program.name if app.program else (app.college.name if app.college else 'اعتماد مؤسسي شامل')
        answer = (
            f"### 📋 التتبع الحي لطلب الاعتماد الأكاديمي: `{app.application_number}`\n\n"
            f"> **أين وصل الطلب الآن؟** في حالة **{app.get_status_display()}** — بيد: **{owner_ar}**.\n"
            f"> **الخطوة التالية المطلوبة:** {next_ar}\n\n"
            f"| البيان | الحالة الحية من النظام |\n"
            f"|---|---|\n"
            f"| رقم الطلب | `{app.application_number}` |\n"
            f"| الجامعة | {app.institution.name} |\n"
            f"| المسار والنطاق | {app.get_track_display()} — {scope_name} |\n"
            f"| المرحلة الرقمية | المرحلة {app.current_stage} |\n"
            f"| الحالة الحالية | **{app.get_status_display()}** |\n"
            f"| الجهة المسؤولة الآن | {owner_ar} |\n"
            f"| آخر تحديث | {app.updated_at.strftime('%Y-%m-%d %H:%M')} |"
        )
        return {
            'answer': answer,
            'links': [{'label': f'فتح ملف الطلب {app.application_number}', 'url': f'/accreditation/{app.pk}/'}],
            'intent': 'LIVE_TRACKER',
        }

    if kind == 'OPEN':
        req = (
            OpeningRequest.objects.select_related('institution', 'target_college')
            .filter(request_number__iexact=code)
            .first()
        )
        if not req:
            return _not_found_reply(code, 'طلب افتتاح كيان أكاديمي')
        if not _can_view_institution_private(user, req.institution_id):
            return _forbidden_reply(code)
        owner_ar, next_ar = _OPEN_STAGE_GUIDE.get(req.stage, ('الأمانة العامة / الوزارة', 'متابعة مسار طلب الافتتاح.'))
        init_lic = req.initial_license_number or 'لم يصدر بعد'
        final_lic = req.ministerial_license_number or 'لم يصدر بعد'
        answer = (
            f"### 🏛️ التتبع الحي لطلب الافتتاح والترخيص: `{req.request_number}`\n\n"
            f"> **أين وصل الطلب الآن؟** في **{req.get_stage_display()}** — بيد: **{owner_ar}**.\n"
            f"> **الخطوة التالية المطلوبة:** {next_ar}\n\n"
            f"| البيان | الحالة الحية من النظام |\n"
            f"|---|---|\n"
            f"| رقم الطلب | `{req.request_number}` |\n"
            f"| الجامعة | {req.institution.name} |\n"
            f"| الكيان المقترح | {req.get_entity_type_display()}: {req.proposed_name} |\n"
            f"| المرحلة الحالية | **{req.get_stage_display()}** |\n"
            f"| الترخيص الأولي | {init_lic} |\n"
            f"| الترخيص النهائي | {final_lic} |\n"
            f"| الجهة المسؤولة الآن | {owner_ar} |"
        )
        return {
            'answer': answer,
            'links': [{'label': f'فتح طلب الافتتاح {req.request_number}', 'url': f'/institutions/opening/{req.pk}/'}],
            'intent': 'LIVE_TRACKER',
        }

    if kind == 'GRV':
        grv = (
            GrievanceAppeal.objects.select_related('institution', 'decision')
            .filter(grievance_number__iexact=code)
            .first()
        )
        if not grv:
            return _not_found_reply(code, 'طلب تظلم وطعن أكاديمي')
        if not _can_view_institution_private(user, grv.institution_id):
            if getattr(user, 'role', '') != 'GRIEVANCE_COMMITTEE_MEMBER':
                return _forbidden_reply(code)
        owner_ar, next_ar = _GRV_STATUS_GUIDE.get(grv.status, ('الأمانة العامة / الشؤون القانونية', 'متابعة مسار التظلم.'))
        answer = (
            f"### ⚖️ التتبع الحي لطلب التظلم الأكاديمي: `{grv.grievance_number}`\n\n"
            f"> **أين وصل التظلم الآن؟** في حالة **{grv.get_status_display()}** — بيد: **{owner_ar}**.\n"
            f"> **الخطوة التالية المطلوبة:** {next_ar}\n\n"
            f"| البيان | الحالة الحية من النظام |\n"
            f"|---|---|\n"
            f"| رقم التظلم | `{grv.grievance_number}` |\n"
            f"| الجامعة المتظلمة | {grv.institution.name} |\n"
            f"| الحالة الحالية | **{grv.get_status_display()}** |\n"
            f"| الإخلاء المالي | {grv.get_finance_clearance_status_display()} |\n"
            f"| حالة إرجاع الرسوم | {grv.get_refund_status_display()} |\n"
            f"| الجهة المسؤولة الآن | {owner_ar} |"
        )
        return {
            'answer': answer,
            'links': [{'label': f'فتح ملف التظلم {grv.grievance_number}', 'url': f'/grievances/{grv.pk}/'}],
            'intent': 'LIVE_TRACKER',
        }

    if kind == 'IMP':
        cyc = (
            ImprovementSurveillanceCycle.objects.select_related(
                'decision', 'decision__application', 'decision__application__institution'
            )
            .filter(cycle_number__iexact=code)
            .first()
        )
        if not cyc:
            return _not_found_reply(code, 'دورة تحسين ومتابعة')
        inst = cyc.decision.application.institution
        if not _can_view_institution_private(user, inst.pk):
            if getattr(user, 'role', '') != 'SURVEILLANCE_AUDITOR':
                return _forbidden_reply(code)
        owner_ar, next_ar = _SURV_STAGE_GUIDE.get(cyc.current_stage, ('الأمانة العامة / الجامعة', 'متابعة خطة التحسين.'))
        answer = (
            f"### 📈 التتبع الحي لدورة التحسين المستمر: `{cyc.cycle_number}`\n\n"
            f"> **أين وصلت الدورة الآن؟** في **{cyc.get_current_stage_display()}** — بيد: **{owner_ar}**.\n"
            f"> **الخطوة التالية المطلوبة:** {next_ar}\n\n"
            f"| البيان | الحالة الحية من النظام |\n"
            f"|---|---|\n"
            f"| رمز الدورة | `{cyc.cycle_number}` |\n"
            f"| المؤسسة التعليمية | {inst.name} |\n"
            f"| المرحلة الحالية | **{cyc.get_current_stage_display()}** |\n"
            f"| آخر موعد للخطة | {cyc.plan_due_date or 'غير محدد'} |\n"
            f"| زيارة التحقق الميدانية | {'مطلوبة' if cyc.requires_site_visit else 'غير مطلوبة حالياً'} |\n"
            f"| الجهة المسؤولة الآن | {owner_ar} |"
        )
        return {
            'answer': answer,
            'links': [{'label': f'فتح دورة التحسين {cyc.cycle_number}', 'url': f'/surveillance/cycle/{cyc.decision_id}/'}],
            'intent': 'LIVE_TRACKER',
        }

    return None


def _not_found_reply(code: str, entity_label: str) -> dict:
    return {
        'answer': (
            f"### 🔍 نتيجة البحث عن المرجع `{code}`\n\n"
            f"> لم أجد أي **{entity_label}** مسجّل بالرقم `{code}` في قاعدة البيانات الحالية.\n\n"
            f"- تأكد من كتابة الرقم المرجعي بدقة (مثل `CAQA-INST-2026-0005` أو `OPEN-2026-0001` أو `GRV-2026-0001` أو `IMP-2026-0001`)."
        ),
        'links': [{'label': 'السجل الوطني للاعتماد', 'url': '/registry/'}],
        'intent': 'LIVE_TRACKER',
    }


def _forbidden_reply(code: str) -> dict:
    return {
        'answer': (
            f"### 🔒 حماية خصوصية البيانات — المرجع `{code}`\n\n"
            f"> عذراً، لا تملك صلاحية الاطلاع على تفاصيل الملف `{code}` لأنه يتبع مؤسسة تعليمية أخرى خارج نطاق حسابك.\n\n"
            f"- يمكنك فقط تتبّع طلبات مؤسستك أو التحقق من الشهادات المعتمدة المنشورة علناً في **السجل الوطني للاعتماد**."
        ),
        'links': [{'label': 'السجل الوطني للاعتماد العام', 'url': '/registry/'}],
        'intent': 'LIVE_TRACKER',
    }


# ------------------------------------------------------------------------------
# 2. Live Institution / College / Licenses / Accreditation Status Lookup
# ------------------------------------------------------------------------------

_ENTITY_LIVE_CUES = (
    'معتمده', 'معتمد', 'شهادات', 'شهاده اعتماد', 'حاله اعتماد', 'هل جامعه',
    'تراخيص', 'ترخيص', 'خزينه التراخيص', 'عميد كليه', 'مسوول جوده', 'كليات',
    'برامج جامعه', 'طلبات جامعه', 'جامعتي', 'كليتي', 'موسستي', 'بيانات جامعه',
)


def query_institution_entity_live(user, question: str) -> dict | None:
    """
    Resolves live status for a specific university or college mentioned by name
    (or via possessive 'جامعتي' / 'كليتي'), strictly respecting public vs private tenant boundaries.
    """
    norm_q = normalize_arabic(question)
    if not any(cue in norm_q for cue in _ENTITY_LIVE_CUES):
        return None
    # Avoid hijacking procedural / general knowledge questions (e.g. "كيف اعين عميد كليه", "ترخيص اولي ثم نهائي")
    if any(proc in norm_q for proc in (
        'كيف اعين', 'كيف اضيف', 'كيف ارفع', 'كيف انشاء', 'خطوات الحصول',
        'مراحل دوره', 'ما الفرق', 'قارن بين', 'انواع اللوايح', 'انواع خطط',
        'موظفي التعليم', 'موظفي مجلس', 'ما هي مكونات',
    )):
        return None

    from apps.accreditation.models import AccreditationApplication
    from apps.decisions.models import AccreditationCertificate
    from apps.institutions.models import College, HigherEducationLicense, Institution, OpeningRequest

    target_inst = None
    target_college = None

    # A) Possessive lookup ("جامعتي" / "كليتي" / "مؤسستي")
    if any(p in norm_q for p in ('جامعتي', 'كليتي', 'موسستي')):
        if getattr(user, 'institution_id', None):
            target_inst = Institution.objects.filter(pk=user.institution_id).first()
        if 'كليتي' in norm_q and getattr(user, 'college_id', None):
            target_college = College.objects.select_related('institution', 'dean_user', 'quality_officer_user').filter(pk=user.college_id).first()

    # B) Named Institution lookup from live DB
    if target_inst is None:
        all_insts = list(Institution.objects.all())
        # Match longest institution name first to avoid partial collisions
        all_insts.sort(key=lambda inst: len(inst.name or ''), reverse=True)
        for inst in all_insts:
            n_name = normalize_arabic(inst.name)
            if len(n_name) >= 5 and n_name in norm_q:
                target_inst = inst
                break
            # Also match without leading "جامعه " if user wrote "جامعه صنعاء" or short name
            short_name = n_name.replace('جامعه ', '').strip()
            if len(short_name) >= 4 and f'جامعه {short_name}' in norm_q:
                target_inst = inst
                break

    # C) Named College lookup (within target_inst if found, or own university/oversight)
    if target_college is None and any(w in norm_q for w in ('كليه', 'عميد', 'مسوول جوده')):
        col_qs = College.objects.select_related('institution', 'dean_user', 'quality_officer_user')
        if target_inst:
            col_qs = col_qs.filter(institution=target_inst)
        elif not _is_oversight_user(user) and getattr(user, 'institution_id', None):
            col_qs = col_qs.filter(institution_id=user.institution_id)
        for col in sorted(list(col_qs), key=lambda c: len(c.name or ''), reverse=True):
            c_norm = normalize_arabic(col.name)
            if len(c_norm) >= 5 and c_norm in norm_q:
                target_college = col
                target_inst = col.institution
                break

    if target_inst is None and target_college is None:
        return None

    can_see_private = _can_view_institution_private(user, target_inst.pk)
    links = [{'label': 'السجل الوطني ودليل الجامعات', 'url': '/registry/'}]

    # Focused College Report (if a specific college was asked about)
    if target_college is not None:
        if not can_see_private:
            return _forbidden_reply(target_college.name)
        dean_label = (
            target_college.dean_user.get_full_name() or target_college.dean_user.username
            if target_college.dean_user else (target_college.dean_name or 'غير معيّن بعد')
        )
        qo_label = (
            target_college.quality_officer_user.get_full_name() or target_college.quality_officer_user.username
            if target_college.quality_officer_user else 'غير معيّن بعد'
        )
        progs = list(target_college.programs.all()[:10])
        lics = list(HigherEducationLicense.objects.filter(college=target_college).order_by('-created_at')[:6])

        prog_lines = '\n'.join(f'- {p.name} ({p.get_academic_sector_display()} — {p.get_degree_level_display()})' for p in progs) or '- لا توجد برامج مسجّلة حالياً.'
        lic_lines = '\n'.join(
            f'- `{l.license_number}` — {l.get_license_type_display()} ({l.get_status_display()})'
            for l in lics
        ) or '- لا توجد شهادات تراخيص محفوظة في خزينة الكلية بعد.'

        answer = (
            f"### 🏫 البيانات الحية للكلية: {target_college.name} ({target_inst.name})\n\n"
            f"| البيان | القيمة الحية |\n"
            f"|---|---|\n"
            f"| الجامعة | {target_inst.name} |\n"
            f"| عميد الكلية | **{dean_label}** |\n"
            f"| مسؤول جودة الكلية | **{qo_label}** |\n"
            f"| عدد البرامج الأكاديمية | {target_college.programs.count()} برنامج |\n"
            f"| التراخيص المسجّلة بالخزينة | {len(lics)} ترخيص |\n\n"
            f"#### البرامج الأكاديمية في الكلية:\n{prog_lines}\n\n"
            f"#### التراخيص المحفوظة للكلية:\n{lic_lines}"
        )
        links.insert(0, {'label': 'خزينة شهادات التراخيص', 'url': '/institutions/licenses-vault/'})
        return {'answer': answer, 'links': links, 'intent': 'LIVE_ENTITY_LOOKUP'}

    # Institution-Level Live Report
    published_certs = list(
        AccreditationCertificate.objects.select_related('decision', 'decision__application', 'decision__application__program')
        .filter(decision__application__institution=target_inst, is_published_in_registry=True)
        .order_by('-issue_date')[:10]
    )
    active_certs = [c for c in published_certs if not c.is_revoked and c.status in ('ACTIVE', 'VALID')]
    accred_badge = (
        f'معتمدة في السجل الوطني ({len(active_certs)} شهادة سارية ✅)'
        if active_certs else 'لا توجد شهادة اعتماد سارية منشورة حالياً في السجل الوطني'
    )

    colleges_count = target_inst.colleges.count()
    parts = [
        f"### 🏛️ التقرير الحي عن المؤسسة: {target_inst.name}\n",
        f"> **حالة الاعتماد بالسجل الوطني:** {accred_badge}\n",
        f"| البيان | القيمة الحية |\n"
        f"|---|---|\n"
        f"| اسم المؤسسة | {target_inst.name} |\n"
        f"| النوع | {target_inst.get_institution_type_display()} |\n"
        f"| المحافظة / المدينة | {target_inst.governorate or '—'} / {target_inst.city or '—'} |\n"
        f"| رئيس الجامعة | {target_inst.president_name or '—'} |\n"
        f"| عدد الكليات المسجلة | {colleges_count} كلية |\n"
        f"| الشهادات المنشورة بالسجل الوطني | {len(published_certs)} شهادة |",
    ]

    if published_certs:
        cert_rows = ['\n#### شهادات الاعتماد في السجل الوطني:']
        for c in published_certs:
            app = c.decision.application
            scope = app.program.name if app.program else 'اعتماد مؤسسي شامل'
            st = 'مسحوبة/ملغاة' if c.is_revoked else c.get_status_display()
            cert_rows.append(f"- `{c.national_registry_code}` — {scope} (**{st}** — إصدار {c.issue_date})")
        parts.append('\n'.join(cert_rows))

    # Private operational details ONLY if user belongs to this institution or is Oversight/Council/MOHE/Admin
    if can_see_private:
        lics = list(HigherEducationLicense.objects.filter(institution=target_inst).order_by('-created_at')[:8])
        apps = list(AccreditationApplication.objects.filter(institution=target_inst).order_by('-updated_at')[:6])
        opens = list(OpeningRequest.objects.filter(institution=target_inst).order_by('-updated_at')[:6])

        if lics or 'تراخيص' in norm_q or 'ترخيص' in norm_q:
            lic_lines = ['\n#### شهادات التراخيص الأولية والنهائية (خزينة التراخيص):']
            if lics:
                for l in lics:
                    lic_lines.append(
                        f"- `{l.license_number}` — {l.get_license_type_display()} ({l.entity_name}) — **{l.get_status_display()}**"
                    )
            else:
                lic_lines.append('- لا توجد شهادات تراخيص محفوظة في الخزينة لهذه المؤسسة بعد.')
            parts.append('\n'.join(lic_lines))
            links.insert(0, {'label': 'خزينة شهادات التراخيص', 'url': '/institutions/licenses-vault/'})

        if apps:
            app_lines = ['\n#### أحدث طلبات الاعتماد الجارية:']
            for a in apps:
                app_lines.append(f"- `{a.application_number}` ({a.get_track_display()}) — **{a.get_status_display()}**")
            parts.append('\n'.join(app_lines))

        if opens:
            op_lines = ['\n#### أحدث طلبات الافتتاح والترخيص:']
            for o in opens:
                op_lines.append(f"- `{o.request_number}` ({o.proposed_name}) — **{o.get_stage_display()}**")
            parts.append('\n'.join(op_lines))

        if 'كليات' in norm_q or 'عميد' in norm_q:
            cols = list(target_inst.colleges.select_related('dean_user', 'quality_officer_user').all()[:12])
            if cols:
                col_lines = ['\n#### الكليات والقيادات الأكاديمية بالجامعة:']
                for c in cols:
                    d_name = (c.dean_user.get_full_name() or c.dean_user.username) if c.dean_user else (c.dean_name or 'غير معيّن')
                    q_name = (c.quality_officer_user.get_full_name() or c.quality_officer_user.username) if c.quality_officer_user else 'غير معيّن'
                    col_lines.append(f"- **{c.name}:** العميد ({d_name}) • مسؤول الجودة ({q_name})")
                parts.append('\n'.join(col_lines))

        links.insert(0, {'label': f'ملف {target_inst.name}', 'url': f'/institutions/{target_inst.pk}/'})

    return {
        'answer': '\n'.join(parts),
        'links': links[:5],
        'intent': 'LIVE_ENTITY_LOOKUP',
    }


# ------------------------------------------------------------------------------
# 3. Live Sectoral Standards & Indicators Breakdown
# ------------------------------------------------------------------------------

_SECTOR_KEYWORD_MAP = {
    'MEDICAL_HEALTH': ('طبي', 'الطبي', 'الطبيه', 'طب', 'صحي', 'الصحي', 'wfme', 'صيدله', 'اسنان', 'تمريض'),
    'ENGINEERING_TECH': ('هندسي', 'الهندسي', 'الهندسيه', 'هندسه', 'تقني', 'حاسوب', 'abet'),
    'HUMANITIES_ADMIN': ('انساني', 'الانساني', 'الانسانيه', 'اداري', 'تربوي', 'شرعي', 'اداب', 'قانون'),
    'BASIC_SCIENCES': ('علوم اساسيه', 'العلوم الاساسيه', 'تطبيقيه', 'زراعيه'),
    'POSTGRADUATE': ('دراسات عليا', 'ماجستير', 'دكتوراه'),
    'GENERAL': ('موسسي', 'الموسسي', 'عام', 'مشترك'),
}


def live_sectoral_standards_snapshot(user, question: str) -> tuple[str, list[dict]]:
    """
    Live breakdown of active StandardVersion, StandardCategory & StandardIndicator counts
    organized by Academic Sector (Medical, Engineering, Humanities, General, etc.).
    """
    from apps.standards.models import StandardCategory, StandardIndicator, StandardVersion

    norm_q = normalize_arabic(question)
    requested_sector = None
    for sec_code, kws in _SECTOR_KEYWORD_MAP.items():
        if any(k in norm_q for k in kws):
            requested_sector = sec_code
            break

    active_qs = StandardVersion.objects.filter(status='ACTIVE').annotate(
        cat_count=Count('categories', distinct=True),
        ind_count=Count('categories__indicators', distinct=True),
        core_count=Count('categories__indicators', filter=Q(categories__indicators__is_core_standard=True), distinct=True),
    ).order_by('academic_sector', 'track', '-version_number')

    if requested_sector:
        filtered = list(active_qs.filter(academic_sector=requested_sector))
        sector_label = dict(StandardVersion._meta.get_field('academic_sector').choices).get(requested_sector, requested_sector)
        if not filtered:
            return (
                f"### 📚 المعايير القطاعية الحية — {sector_label}\n\n"
                f"> لا توجد إصدارات معايير مفعّلة (`ACTIVE`) حالياً مخصّصة لـ **{sector_label}** في قاعدة البيانات.",
                [{'label': 'استعراض الأدلة والمعايير الوطنية', 'url': '/standards/'}],
            )
        rows = [
            f"### 📚 المعايير والمؤشرات المفعّلة حالياً — {sector_label}\n",
            "| الإصدار | المسار | المعايير | المؤشرات | المؤشرات الجوهرية | عتبة الكامل |",
            "|---|---|---|---|---|---|",
        ]
        for v in filtered:
            pct = f'{float(v.passing_score_threshold):g}%' if v.passing_score_threshold is not None else '—'
            rows.append(
                f"| **{v.title}** (`v{v.version_number}`) | {v.get_track_display()} | {v.cat_count} | {v.ind_count} | {v.core_count} | {pct} |"
            )
        links = [{'label': 'دليل المعايير والمؤشرات الوطنية', 'url': '/standards/'}]
        if getattr(user, 'role', '') in ('ADMIN', 'DG_QUALITY', 'DG_ACCREDITATION', 'COUNCIL_SECRETARY_GENERAL', 'COUNCIL_CHAIRMAN') or getattr(user, 'is_superuser', False):
            links.append({'label': 'لوحة إدارة المعايير والمؤشرات', 'url': '/standards/manage/'})
        return '\n'.join(rows), links

    # Full cross-sector summary table
    all_active = list(active_qs)
    if not all_active:
        return (
            'لا توجد حالياً إصدارات معايير مفعّلة (`ACTIVE`) في قاعدة البيانات.',
            [{'label': 'دليل المعايير الوطنية', 'url': '/standards/'}],
        )

    sector_choices = dict(StandardVersion._meta.get_field('academic_sector').choices)
    sector_stats = {}
    for v in all_active:
        s = sector_stats.setdefault(v.academic_sector, {'versions': 0, 'cats': 0, 'inds': 0, 'cores': 0})
        s['versions'] += 1
        s['cats'] += v.cat_count
        s['inds'] += v.ind_count
        s['cores'] += v.core_count

    total_cats = StandardCategory.objects.filter(is_active=True).count()
    total_inds = StandardIndicator.objects.count()
    lines = [
        f"### 📚 التوزيع الحي لإصدارات المعايير والمؤشرات المفعّلة حسب القطاع ({len(all_active)} إصداراً نشطاً)\n",
        f"> **الإجمالي الحي في النظام:** `{len(all_active)}` إصدارات مفعّلة (`ACTIVE`) • `{total_cats}` معياراً رئيسياً • `{total_inds}` مؤشراً.\n",
        "| القطاع الأكاديمي | الإصدارات المفعّلة | المعايير | إجمالي المؤشرات | المؤشرات الجوهرية |",
        "|---|---|---|---|---|",
    ]
    for sec_code, st in sector_stats.items():
        lines.append(
            f"| **{sector_choices.get(sec_code, sec_code)}** | {st['versions']} | {st['cats']} | {st['inds']} | {st['cores']} |"
        )

    links = [{'label': 'دليل المعايير والمؤشرات الوطنية', 'url': '/standards/'}]
    if getattr(user, 'role', '') in ('ADMIN', 'DG_QUALITY', 'DG_ACCREDITATION', 'COUNCIL_SECRETARY_GENERAL', 'COUNCIL_CHAIRMAN') or getattr(user, 'is_superuser', False):
        links.append({'label': 'إدارة المعايير والمؤشرات', 'url': '/standards/manage/'})
    return '\n'.join(lines), links
