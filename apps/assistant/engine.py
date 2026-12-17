"""
CAQA Smart Assistant — High-Precision Hybrid Semantic Engine (BM25-IDF + Bigrams + Fuzzy Typo Recovery + Domain Disambiguation + Multi-Facet Synthesis)
محرك المساعد الذكي المتطور: فهم عربي دقيق، تصحيح تلقائي للأخطاء الإملائية، ترجيح IDF والثنائيات المفهومية، إجابة الأسئلة المركبة، والاستعلام الحي والآمن
"""
import math
from django.db import transaction

from apps.accounts.models import User, RolePermissionAssignment
from apps.assistant.arabic_nlp import (
    detect_intent,
    extract_bigrams,
    light_stem_arabic,
    normalize_arabic,
    recover_fuzzy_tokens,
    tokenize_arabic,
)
from apps.assistant.comparisons import (
    is_comparison_question,
    match_curated_comparison,
    synthesize_dynamic_comparison,
)
from apps.assistant.context_memory import resolve_conversational_followup
from apps.assistant.knowledge_base import BUILTIN_KNOWLEDGE_ARTICLES, ROLE_QUICK_PROMPTS
from apps.assistant.live_queries import (
    live_sectoral_standards_snapshot,
    query_institution_entity_live,
    track_reference_code_live,
)
from apps.assistant.local_ollama import refine_with_local_ollama
from apps.assistant.models import AssistantConversation, AssistantMessage, AssistantRuntimeSettings, KnowledgeArticle
from apps.assistant.section_extractor import extract_pinpoint_answer
from apps.assistant.workflow_flows import get_workflow_flow_markup


ROLE_HOME_HUBS = {
    'COUNCIL_SECRETARY': ('بوابة سكرتارية الأمانة العامة الموحدة (10 أقسام)', '/accreditation/secretariat-hub/'),
    'COUNCIL_SECRETARY_GENERAL': ('بوابة أمين عام المجلس (4 أقسام)', '/accreditation/secgen-hub/'),
    'DG_ACCREDITATION': ('بوابة مدير عام الاعتماد والتراخيص (4 أقسام)', '/accreditation/dg-accreditation-hub/'),
    'DG_EVALUATION': ('بوابة مدير عام التقييم والمراجعة الخارجية (5 أقسام)', '/accreditation/dg-evaluation-hub/'),
    'DG_QUALITY': ('بوابة مدير عام ضمان الجودة والتأهيل (5 أقسام)', '/accreditation/dg-quality-hub/'),
    'DG_FINANCE_ADMIN': ('بوابة مدير عام الشؤون المالية والإدارية (4 أقسام)', '/accreditation/dg-finance-hub/'),
    'LEGAL_DIRECTOR': ('بوابة مدير عام الشؤون القانونية والطعون (4 أقسام)', '/accreditation/legal-hub/'),
    'MEDIA_DIRECTOR': ('بوابة مدير الإعلام والعلاقات العامة (4 أقسام)', '/decisions/media-hub/'),
    'IT_DIRECTOR': ('بوابة مدير نظم المعلومات والتحول الرقمي (5 أقسام)', '/accounts/it-director-hub/'),
    'COUNCIL_CHAIRMAN': ('بوابة رئيس مجلس الاعتماد الأكاديمي (6 أقسام)', '/decisions/chairman-hub/'),
    'COUNCIL_VICE_CHAIRMAN': ('بوابة عضو مجلس الإدارة (4 أقسام)', '/decisions/board-member-hub/'),
    'BOARD_MEMBER': ('بوابة عضو مجلس الإدارة (4 أقسام)', '/decisions/board-member-hub/'),
    'MINISTER': ('بوابة معالي وزير التعليم العالي (5 أقسام)', '/decisions/minister-hub/'),
    'PRIME_MINISTER': ('بوابة دولة رئيس مجلس الوزراء (4 أقسام)', '/decisions/pm-hub/'),
    'MOHE_EDUCATIONAL_SECTOR': ('بوابة قطاعات وزارة التعليم العالي', '/decisions/mohe-hub/'),
    'SUPREME_COUNCIL_HE': ('بوابة المجلس الأعلى للتعليم العالي', '/decisions/mohe-hub/'),
    'MOHE_ADMISSIONS_DIRECTOR': ('بوابة القبول والتسجيل والتنسيق الموحد', '/decisions/mohe-hub/'),
    'EXTERNAL_REVIEWER': ('بوابة المحكّم وخبير التقييم الخارجي', '/accreditation/reviewer-hub/'),
    'SURVEILLANCE_AUDITOR': ('تكليفات الرقابة الميدانية والتحسين', '/surveillance/reviewer/assignments/'),
    'GRIEVANCE_COMMITTEE_MEMBER': ('سجل التظلمات والطعون الأكاديمية', '/grievances/'),
    'UNIVERSITY_PRESIDENT': ('إدارة الجامعة والكليات والموظفين', '/institutions/university-management/'),
    'COLLEGE_DEAN': ('إدارة الكلية والطلبات', '/institutions/university-management/'),
    'INSTITUTION_OFFICER': ('لوحة مركز ضمان الجودة بالجامعة', '/'),
    'COLLEGE_QUALITY_OFFICER': ('لوحة وحدة الجودة بالكلية', '/'),
    'ADMIN': ('لوحة مدير النظام المركزية', '/accounts/sysadmin/dashboard/'),
    'PUBLIC_VERIFIER': ('السجل الوطني للاعتماد ودليل الجامعات', '/registry/'),
}

_INTENT_CATEGORY_BONUS = {
    'HOW_TO': {'HOW_TO_GUIDE': 2.5, 'WORKFLOW_CYCLE': 1.5},
    'WHERE_IS': {'NAVIGATION_PLACES': 3.5, 'HOW_TO_GUIDE': 1.5},
    'WHO_CAN': {'ROLES_PERMISSIONS': 2.8, 'GOVERNANCE_LAWS': 1.5, 'WORKFLOW_CYCLE': 1.0},
    'NEXT_STAGE': {'WORKFLOW_CYCLE': 2.8, 'HOW_TO_GUIDE': 1.2},
    'TYPES_CLASSIFICATION': {'GOVERNANCE_LAWS': 2.0, 'WORKFLOW_CYCLE': 2.0},
    'FILES_ROUTING': {'HIGHER_ED_YEMEN': 2.0, 'HOW_TO_GUIDE': 2.0},
    'LIST_STAFF': {'HIGHER_ED_YEMEN': 2.0, 'CAQA_COUNCIL': 2.0, 'ROLES_PERMISSIONS': 1.5},
    'LIVE_FEES': {'FINANCE_FEES': 3.0},
    'LIVE_STANDARDS': {'STANDARDS_INDICATORS': 3.0},
    'GENERAL_INFO': {'CAQA_COUNCIL': 1.2, 'HIGHER_ED_YEMEN': 1.2, 'WORKFLOW_CYCLE': 1.0},
}


def ensure_kb_seeded() -> None:
    """Guarantees built-in knowledge articles exist even on a fresh/test database."""
    if KnowledgeArticle.objects.filter(is_active=True).exists():
        return
    for item in BUILTIN_KNOWLEDGE_ARTICLES:
        KnowledgeArticle.objects.get_or_create(
            slug=item['slug'],
            defaults={
                'category': item['category'],
                'priority': item.get('priority', 50),
                'title': item['title'],
                'summary': item['summary'],
                'content': item['content'],
                'keywords': item.get('keywords', ''),
                'sample_questions': item.get('sample_questions', []),
                'action_links': item.get('action_links', []),
                'target_roles': item.get('target_roles', []),
                'is_active': True,
                'is_builtin': True,
            },
        )


def get_quick_prompts_for_user(user) -> list[str]:
    role = getattr(user, 'role', '')
    return list(ROLE_QUICK_PROMPTS.get(role, ROLE_QUICK_PROMPTS['DEFAULT']))


def _filter_links_for_user(links: list, user) -> list[dict]:
    """Filters deep links strictly by user's role so forbidden (403) links are never offered."""
    role = getattr(user, 'role', '')
    is_super = bool(getattr(user, 'is_superuser', False))
    seen = set()
    allowed = []
    for lk in links or []:
        url = lk.get('url', '').strip()
        label = lk.get('label', '').strip()
        roles = lk.get('roles') or []
        if not url or not label or url in seen:
            continue
        if not roles or is_super or role in roles:
            seen.add(url)
            allowed.append({'label': label, 'url': url})
    return allowed


# ------------------------------------------------------------------------------
# Live Tenant-Safe & Role-Aware Database Introspection Handlers
# ------------------------------------------------------------------------------

def _live_fees_snapshot(user) -> tuple[str, list[dict]]:
    from apps.operations.models import FeeSchedule

    schedules = list(
        FeeSchedule.objects.filter(is_active=True).order_by('fee_category', 'track', 'service_name')
    )
    if not schedules:
        text = 'لا توجد حالياً لوائح رسوم مفعّلة مسجلة في قاعدة البيانات. يمكن لمدير عام الشؤون المالية إضافتها من القسم 3 في بوابة الشؤون المالية.'
    else:
        lines = ['### لوائح الرسوم المعتمدة حالياً في النظام (بيانات حية):']
        grouped = {}
        for fs in schedules:
            grouped.setdefault(fs.get_fee_category_display(), []).append(fs)
        for cat_label, items in grouped.items():
            lines.append(f'\n**{cat_label}:**')
            for fs in items:
                track_lbl = fs.get_track_display() if fs.track else 'عام'
                lines.append(
                    f'- {fs.service_name} ({track_lbl}): **{fs.amount_yer:,.0f} ر.ي**'
                    + (f' — المرجع: {fs.regulatory_reference}' if fs.regulatory_reference else '')
                )
        text = '\n'.join(lines)

    links = _filter_links_for_user([
        {'label': 'بوابة مدير عام الشؤون المالية', 'url': '/accreditation/dg-finance-hub/?section=3', 'roles': ['DG_FINANCE_ADMIN', 'ADMIN']},
        {'label': 'سجل الفواتير والمطالبات المالية', 'url': '/operations/invoices/', 'roles': []},
        {'label': 'سجل التظلمات (ورسوم التظلم)', 'url': '/grievances/', 'roles': []},
    ], user)
    return text, links


def _live_standards_snapshot(user, question: str = '') -> tuple[str, list[dict]]:
    text, links = live_sectoral_standards_snapshot(user, question)
    return text, links


def _live_my_role_and_permissions(user) -> tuple[str, list[dict]]:
    role = getattr(user, 'role', '')
    role_label = user.get_role_display()
    hub_label, hub_url = ROLE_HOME_HUBS.get(role, ('لوحة التحكم الرئيسية', '/'))

    lines = [
        '### ملف دورك وصلاحياتك الحالية في النظام:',
        f'- **الاسم:** {user.get_full_name() or user.username}',
        f'- **الدور المعتمد:** {role_label} (`{role}`)',
    ]
    if getattr(user, 'institution_id', None):
        lines.append(f'- **المؤسسة التعليمية:** {user.institution.name}')
    if getattr(user, 'college_id', None):
        lines.append(f'- **الكلية:** {user.college.name}')
    lines.append(f'- **بوابة العمل المخصصة لك:** {hub_label}')

    granted = list(
        RolePermissionAssignment.objects.filter(role=role, is_granted=True)
        .select_related('permission')
        .values_list('permission__name', flat=True)[:12]
    )
    if granted:
        lines.append('\n**أبرز الصلاحيات الممنوحة لدورك:**')
        for perm_name in granted:
            lines.append(f'- {perm_name}')

    links = _filter_links_for_user([
        {'label': f'الانتقال إلى {hub_label}', 'url': hub_url, 'roles': []},
        {'label': 'الملف الشخصي (التوقيع والختم)', 'url': '/accounts/profile/', 'roles': []},
        {'label': 'مركز الإشعارات', 'url': '/accounts/notifications/', 'roles': []},
    ], user)
    return '\n'.join(lines), links


def _live_my_tasks_snapshot(user) -> tuple[str, list[dict]]:
    """
    Strictly tenant-isolated and role-scoped live workload summary for the current user.
    NEVER reveals another institution's or unauthorized role's records!
    """
    from apps.accreditation.models import AccreditationApplication, SecretariatHubState
    from apps.decisions.models import CouncilEvaluationDossier, CouncilMeeting, CouncilMeetingAttendance
    from apps.grievances.models import GrievanceAppeal, GrievanceCommitteeMember
    from apps.institutions.models import OpeningRequest
    from apps.surveillance.models import ImprovementSurveillanceCycle

    role = getattr(user, 'role', '')
    hub_label, hub_url = ROLE_HOME_HUBS.get(role, ('لوحة التحكم الرئيسية', '/'))
    unread_raw = getattr(user, 'unread_notifications_count', 0)
    unread = unread_raw() if callable(unread_raw) else (unread_raw or 0)

    lines = [
        f'### ملخص مهامك وحالة ملفاتك الحالية ({user.get_role_display()}):',
        f'- الإشعارات غير المقروءة: **{unread}** إشعار.',
    ]
    links = [{'label': hub_label, 'url': hub_url, 'roles': []}]

    if role in ('UNIVERSITY_PRESIDENT', 'INSTITUTION_OFFICER', 'COLLEGE_DEAN', 'COLLEGE_QUALITY_OFFICER'):
        inst = getattr(user, 'institution', None)
        if inst:
            acc_qs = AccreditationApplication.objects.filter(institution=inst).order_by('-updated_at')
            open_qs = OpeningRequest.objects.filter(institution=inst).order_by('-updated_at')
            grv_qs = GrievanceAppeal.objects.filter(institution=inst).order_by('-updated_at')
            surv_qs = ImprovementSurveillanceCycle.objects.filter(decision__application__institution=inst).order_by('-updated_at')
            lines.extend([
                f'- مؤسسة: **{inst.name}**',
                f'- طلبات الاعتماد (مؤسسي/برامجي): **{acc_qs.count()}**',
                f'- طلبات افتتاح الكليات والأقسام والبرامج: **{open_qs.count()}**',
                f'- التظلمات المسجلة لمؤسستكم: **{grv_qs.count()}**',
                f'- دورات التحسين المستمر النشطة: **{surv_qs.count()}**',
            ])
            latest_refs = []
            for a in acc_qs[:3]:
                latest_refs.append(f'- `{a.application_number}` (اعتماد) — **{a.get_status_display()}**')
            for o in open_qs[:2]:
                latest_refs.append(f'- `{o.request_number}` (افتتاح: {o.proposed_name}) — **{o.get_stage_display()}**')
            for g in grv_qs[:2]:
                latest_refs.append(f'- `{g.grievance_number}` (تظلم) — **{g.get_status_display()}**')
            if latest_refs:
                lines.append('\n**أحدث ملفاتك الجارية (اسألني برقم أي طلب لتتبعه لحظياً):**')
                lines.extend(latest_refs)
            links.extend([
                {'label': 'طلبات الاعتماد المؤسسي', 'url': '/accreditation/institutional/', 'roles': []},
                {'label': 'طلبات الافتتاح والجاهزية', 'url': '/institutions/opening/', 'roles': []},
                {'label': 'خزينة شهادات التراخيص', 'url': '/institutions/licenses-vault/', 'roles': []},
                {'label': 'سجل التظلمات', 'url': '/grievances/', 'roles': []},
            ])
        else:
            lines.append('- حسابك غير مرتبط بمؤسسة تعليمية بعد؛ يرجى التواصل مع مدير النظام أو رئيس الجامعة.')

    elif role == 'COUNCIL_SECRETARY':
        sec1 = SecretariatHubState.objects.filter(app_intake_status=SecretariatHubState.AppIntakeStatus.RECEIVED_FROM_UNI).count()
        sec6_new = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.SUBMITTED).count()
        sec6_signed = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.LEGAL_SIGNED_RETURNED_SEC).count()
        lines.extend([
            f'- القسم 1 (طلبات جامعات واردة جديدة): **{sec1}**',
            f'- القسم 6 (تظلمات جديدة بانتظار الإحالة للقانونية): **{sec6_new}**',
            f'- القسم 6 (تظلمات موقّعة قانونياً بانتظار الإرسال للأمين العام): **{sec6_signed}**',
        ])
        links.append({'label': 'القسم 6 — التظلمات بالسكرتارية', 'url': '/accreditation/secretariat-hub/?section=6', 'roles': ['COUNCIL_SECRETARY', 'ADMIN']})

    elif role == 'LEGAL_DIRECTOR':
        p_adm = GrievanceAppeal.objects.filter(status__in=[GrievanceAppeal.AppealStatus.SENT_TO_LEGAL, GrievanceAppeal.AppealStatus.UNDER_LEGAL_REVIEW, GrievanceAppeal.AppealStatus.SUBMITTED]).count()
        p_rep = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_PENDING_LEGAL).count()
        p_rul = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.RULING_PENDING_LEGAL_SIGN).count()
        lines.extend([
            f'- تظلمات بانتظار الفحص الشكلي والتوقيع الأولي: **{p_adm}**',
            f'- تقارير لجان التظلم بانتظار توقيعك القانوني: **{p_rep}**',
            f'- قرارات تظلم نهائية بانتظار توقيعك وإرسالها للجامعة: **{p_rul}**',
        ])
        links.append({'label': 'بوابة الشؤون القانونية — القسم 1', 'url': '/accreditation/legal-hub/?section=1', 'roles': ['LEGAL_DIRECTOR', 'ADMIN']})

    elif role == 'DG_FINANCE_ADMIN':
        p_grv_clr = GrievanceAppeal.objects.exclude(status=GrievanceAppeal.AppealStatus.DRAFT).filter(finance_clearance_status=GrievanceAppeal.FinanceClearanceStatus.PENDING).count()
        p_grv_ref = GrievanceAppeal.objects.filter(refund_status=GrievanceAppeal.RefundStatus.PENDING_REFUND).count()
        p_cost = SecretariatHubState.objects.filter(finance_status=SecretariatHubState.FinanceStatus.SENT_TO_DG_FINANCE).count()
        lines.extend([
            f'- طلبات اعتماد بانتظار تحديد التكلفة المالية: **{p_cost}**',
            f'- سندات رسوم تظلمات بانتظار سند الإخلاء المالي: **{p_grv_clr}**',
            f'- توجيهات إرجاع رسوم تظلم لرؤساء الجامعات بانتظار التنفيذ: **{p_grv_ref}**',
        ])
        links.append({'label': 'بوابة المالية — القسم 2 (الإخلاءات والاسترداد)', 'url': '/accreditation/dg-finance-hub/?section=2', 'roles': ['DG_FINANCE_ADMIN', 'ADMIN']})

    elif role == 'COUNCIL_SECRETARY_GENERAL':
        grv_sg = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.SENT_TO_SECGEN).count()
        grv_doss = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.COI_COMPLETED_AWAITING_DOSSIER).count()
        lines.extend([
            f'- تظلمات واردة للرفع لرئيس المجلس: **{grv_sg}**',
            f'- لجان تظلم أتمت النزاهة بانتظار إرسال ملفات التقييم الـ 4: **{grv_doss}**',
        ])
        links.append({'label': 'بوابة الأمين العام — القسم 2', 'url': '/accreditation/secgen-hub/?section=2', 'roles': ['COUNCIL_SECRETARY_GENERAL', 'ADMIN']})

    elif role == 'COUNCIL_CHAIRMAN':
        doss = CouncilEvaluationDossier.objects.filter(status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN).count()
        grv_form = GrievanceAppeal.objects.filter(status__in=[GrievanceAppeal.AppealStatus.SENT_TO_CHAIRMAN, GrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED]).count()
        grv_vote = GrievanceAppeal.objects.filter(status=GrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED).count()
        in_sess = CouncilMeeting.objects.filter(status=CouncilMeeting.MeetingStatus.IN_SESSION).count()
        lines.extend([
            f'- ملفات تقييم جامعة واردة من الأمين العام: **{doss}**',
            f'- تظلمات بانتظار تشكيل لجنة التظلم من أعضاء المجلس: **{grv_form}**',
            f'- تظلمات موقّع تقرير لجنتها وجاهزة لجلسة تصويت: **{grv_vote}**',
            f'- جلسات مجلس إدارة منعقدة حالياً: **{in_sess}**',
        ])
        links.append({'label': 'بوابة رئيس المجلس — القسم 4 (التظلمات)', 'url': '/decisions/chairman-hub/?section=4', 'roles': ['COUNCIL_CHAIRMAN', 'ADMIN']})

    elif role in ('BOARD_MEMBER', 'COUNCIL_VICE_CHAIRMAN'):
        inv = CouncilMeetingAttendance.objects.filter(member=user, status=CouncilMeetingAttendance.RSVPStatus.INVITED).count()
        coi_pending = GrievanceCommitteeMember.objects.filter(user=user, coi_signed=False).count()
        lines.extend([
            f'- دعوات جلسات بانتظار تأكيد الحضور: **{inv}**',
            f'- تكليفات لجان تظلم بانتظار توقيع إقرار النزاهة (COI): **{coi_pending}**',
        ])
        links.append({'label': 'بوابة عضو مجلس الإدارة', 'url': '/decisions/board-member-hub/', 'roles': ['BOARD_MEMBER', 'COUNCIL_VICE_CHAIRMAN']})

    elif role == 'DG_ACCREDITATION':
        p_acc = AccreditationApplication.objects.filter(status__in=['PENDING_REVIEW', 'PENDING_DG_FINAL_DECISION', 'DESK_UNDER_REVIEW']).count()
        p_open = OpeningRequest.objects.filter(stage='STAGE_3_DESK_REVIEW').count()
        lines.extend([
            f'- طلبات اعتماد بانتظار المراجعة أو الفحص المكتبي: **{p_acc}**',
            f'- طلبات افتتاح بانتظار الفحص المكتبي لمؤشرات الجاهزية: **{p_open}**',
        ])

    elif role == 'DG_EVALUATION':
        p_eval = AccreditationApplication.objects.filter(status__in=['REFERRED_TO_EVALUATION', 'PANEL_ASSIGNED', 'SITE_VISIT_COMPLETED']).count()
        p_open_visit = OpeningRequest.objects.filter(stage='STAGE_4_SITE_VISIT').count()
        lines.extend([
            f'- طلبات اعتماد قيد التقييم الخارجي أو بانتظار تشكيل الفريق/الاعتماد: **{p_eval}**',
            f'- طلبات افتتاح في مرحلة الزيارة الميدانية للجاهزية: **{p_open_visit}**',
        ])

    elif role == 'DG_QUALITY':
        p_surv = ImprovementSurveillanceCycle.objects.filter(current_stage__in=['STAGE_2_PLAN_REVIEW', 'STAGE_3_DESK_REVIEW', 'STAGE_5_COMPARATIVE_ANALYSIS']).count()
        lines.append(f'- دورات تحسين ومتابعة بانتظار المراجعة أو التحليل المقارن: **{p_surv}**')

    elif role == 'MINISTER':
        p_final_lic = OpeningRequest.objects.filter(stage='STAGE_6_MINISTRY_FINAL_LICENSE').count()
        lines.append(f'- طلبات افتتاح جاهزة لإصدار قرار الترخيص النهائي الوزاري: **{p_final_lic}**')

    elif role == 'MOHE_EDUCATIONAL_SECTOR':
        p_screen = OpeningRequest.objects.filter(stage__in=['STAGE_2_MINISTRY_SCREENING', 'STAGE_2_PENDING_INITIAL_LICENSE']).count()
        lines.append(f'- طلبات افتتاح بانتظار الفحص الوزاري أو إصدار الترخيص الأولي: **{p_screen}**')

    elif role == 'GRIEVANCE_COMMITTEE_MEMBER':
        total_grv = GrievanceAppeal.objects.exclude(status=GrievanceAppeal.AppealStatus.DRAFT).count()
        lines.append(f'- التظلمات المقيدة في سجل التظلمات: **{total_grv}** (دوركم مخصص لدائرة التظلمات فقط ومعزول عن دورة التقييم).')

    else:
        lines.append('- يمكنك استعراض كافة مهامك الحالية مباشرة من بوابتك المخصصة أو عبر مركز الإشعارات.')

    links.append({'label': 'مركز الإشعارات', 'url': '/accounts/notifications/', 'roles': []})
    return '\n'.join(lines), _filter_links_for_user(links, user)


# ------------------------------------------------------------------------------
# Corpus Indexing (IDF + Stems + Bigrams) & Domain Precision Disambiguator
# ------------------------------------------------------------------------------

def _build_corpus_index(articles: list[KnowledgeArticle]) -> tuple[list[dict], dict[str, float], list[str]]:
    """Precomputes per-article field stems, bigrams, and true corpus-wide IDF weights."""
    indexed = []
    doc_freq: dict[str, int] = {}

    for art in articles:
        title_toks, title_stems = tokenize_arabic(art.title)
        kw_toks, kw_stems = tokenize_arabic(art.keywords)
        samples_text = ' '.join(art.sample_questions or [])
        sample_toks, sample_stems = tokenize_arabic(samples_text)
        _, summary_stems = tokenize_arabic(art.summary)
        _, content_stems = tokenize_arabic(art.content)

        all_doc_stems = title_stems | kw_stems | sample_stems | summary_stems | content_stems
        for st in all_doc_stems:
            doc_freq[st] = doc_freq.get(st, 0) + 1

        title_bigrams = extract_bigrams(title_toks)
        sample_bigrams = extract_bigrams(sample_toks)
        kw_phrases = [normalize_arabic(kp) for kp in (art.keywords or '').split(',') if len(normalize_arabic(kp)) >= 3]
        kw_bigrams = set()
        for kp in kw_phrases:
            kp_toks, _ = tokenize_arabic(kp)
            kw_bigrams |= extract_bigrams(kp_toks)

        indexed.append({
            'article': art,
            'title_norm': normalize_arabic(art.title),
            'samples_norm': normalize_arabic(samples_text),
            'title_stems': title_stems,
            'kw_stems': kw_stems,
            'sample_stems': sample_stems,
            'summary_stems': summary_stems,
            'content_stems': content_stems,
            'title_bigrams': title_bigrams,
            'sample_bigrams': sample_bigrams,
            'kw_bigrams': kw_bigrams,
            'kw_phrases': kw_phrases,
        })

    n_docs = max(len(articles), 1)
    idf_map = {st: math.log((n_docs + 1.0) / (df + 1.0)) + 1.0 for st, df in doc_freq.items()}
    vocab_stems = [st for st in doc_freq.keys() if len(st) >= 4]
    return indexed, idf_map, vocab_stems


def _domain_disambiguation_adjustment(slug: str, norm_q: str, q_stems: set[str]) -> float:
    """
    Fine-grained semantic disambiguation rules so closely related Yemeni HE / CAQA
    questions NEVER cross-wire with each other, while supporting compound multi-part queries.
    All phrases use unified Arabic forms (matching normalize_arabic output: ة->ه, ئ->ي, ؤ->و, ى->ي).
    """
    adj = 0.0
    has_mohe = any(p in norm_q for p in ('التعليم العالي', 'وزاره التعليم', 'موسسه التعليم العالي', 'موسسات التعليم العالي', 'الوزاره'))
    has_caqa = any(p in norm_q for p in ('مجلس الاعتماد', 'هييه الاعتماد', 'caqa'))
    has_staff = any(st in q_stems for st in ('موظف', 'موظفي', 'موظفين', 'قياد', 'هيكل', 'ادار', 'كادر', 'عامل'))
    has_files_routing = any(p in norm_q for p in ('الملفات', 'التقارير التي تصل', 'ملفات', 'تصل الي', 'يرسل', 'تروح'))

    # 1. MOHE Staff vs MOHE Files vs CAQA Staff (also supports compound Staff+Files queries)
    if has_mohe and has_files_routing and not ('فريق' in norm_q or 'خارجي' in norm_q):
        if slug == 'mohe-yemen-files-reports-routing':
            adj += 22.0
        elif slug == 'mohe-yemen-employees-structure':
            # If user ALSO explicitly asked to list/describe MOHE employees alongside files, boost both
            if has_staff and any(p in norm_q for p in ('موظفي التعليم', 'موظفي وزاره', 'وصف دور', 'عدد')):
                adj += 18.0
            else:
                adj += 4.0
    elif has_mohe and has_staff and not has_caqa:
        if slug == 'mohe-yemen-employees-structure':
            adj += 20.0
        elif slug == 'caqa-yemen-employees-structure':
            adj -= 8.0
    elif has_caqa and has_staff and not has_mohe:
        if slug == 'caqa-yemen-employees-structure':
            adj += 20.0
        elif slug == 'mohe-yemen-employees-structure':
            adj -= 8.0

    # 2. Bylaws types ("أنواع اللوائح") vs New Standards Bylaw Adoption ("اعتماد لائحة معايير جديدة")
    if 'لوايح' in norm_q or 'لايحه' in norm_q:
        if 'انواع' in norm_q and 'معايير جديده' not in norm_q:
            if slug == 'bylaws-regulations-types-and-issuers-yemen':
                adj += 22.0
        if 'معايير' in norm_q and any(w in norm_q for w in ('جديده', 'مراحل', 'دوره', 'اعتماد')):
            if slug == 'standards-bylaw-adoption-stages-yemen':
                adj += 22.0

    # 3. Initial -> Final License Steps
    if 'ترخيص اولي' in norm_q or 'ترخيص نهايي' in norm_q or ('ترخيص' in norm_q and 'نهايي' in norm_q):
        if slug == 'initial-to-final-license-steps-yemen':
            adj += 18.0

    # 4. Improvement Plans: Types vs Lifecycle/Aftermath in CAQA & National Registry
    if 'تحسين' in norm_q:
        if 'انواع' in norm_q or ('متي' in norm_q and 'كل خطه' in norm_q):
            if slug == 'improvement-plans-types-and-timing':
                adj += 24.0
        if any(p in norm_q for p in ('كيف تمر', 'يصدر', 'بعد التحسين', 'يحصل بعد', 'السجل الوطني', 'الدليل الوطني')):
            if slug == 'improvement-plan-lifecycle-and-aftermath':
                adj += 22.0

    # 5. External Evaluation Team: Chair Delegation vs Member Workflow vs Appointment/Stages
    if any(p in norm_q for p in ('التقييم الخارجي', 'الفريق الخارجي', 'فريق التقييم', 'المراجعه الخارجيه', 'المحكمين الخارجيين')):
        if any(p in norm_q for p in ('يستلمه', 'يستلم المكلف', 'المكلف في فريق', 'ينفذه ويرسله', 'يرسله الي رئيس', 'عضو فريق')):
            if slug == 'external-member-receives-executes-submits':
                adj += 26.0
        if any(p in norm_q for p in ('يكلف رئيس', 'يوزع رئيس', 'تكليف رئيس', 'يكلف فريقه', 'يوزع المعايير')):
            if slug == 'external-chair-delegating-team-tasks':
                adj += 26.0
        if any(p in norm_q for p in ('يعين الفريق', 'من يعين', 'تشكيل الفريق', 'مراحل التقييم الخارجي', 'يختار المحكمين')):
            if slug == 'external-team-appointment-and-evaluation-stages':
                adj += 22.0

    # 6. External Visit Plans: Types/Components vs Execution/Delivery After Receipt
    if any(p in norm_q for p in ('خطط الزيارات', 'خطه الزياره', 'الزيارات الخارجيه', 'الزياره الخارجيه', 'الزيارات الميدانيه')):
        if any(p in norm_q for p in ('بعد استلام', 'كيف تنفذ وتسلم', 'تنفذ وتسلم', 'تسليم خطه', 'تسليم التقرير النهايي')):
            if slug == 'external-visit-plan-execution-and-delivery':
                adj += 26.0
        if any(p in norm_q for p in ('انواع', 'مكوناتها', 'مكونات', 'متي ومن ينفذها', 'كم نوع', 'عناصر خطه')):
            if slug == 'external-visit-plans-types-and-components':
                adj += 26.0

    # 7. System Architecture & Components
    if any(p in norm_q for p in ('مكونات النظام', 'عمل ومكونات النظام', 'وحدات النظام', 'اقسام النظام', 'هيكل النظام', 'كيف يعمل النظام')):
        if slug == 'system-architecture-and-components':
            adj += 22.0

    # 8. Logos, Signatures & Stamps
    if any(w in norm_q for w in ('شعار', 'توقيع', 'ختم')) and any(w in norm_q for w in ('اضيف', 'ارسم', 'ارفع', 'اختار', 'ملف شخصي', 'تقارير')):
        if slug == 'howto-logos-signatures-stamps':
            adj += 16.0

    return adj


def _score_indexed_article(
    entry: dict,
    norm_q: str,
    q_tokens: list[str],
    q_stems: set[str],
    q_bigrams: set[str],
    idf_map: dict[str, float],
    intent: str,
    user_role: str,
) -> float:
    art = entry['article']
    if not q_stems:
        return 0.0

    score = 0.0

    # 1. Exact full-query or long-phrase hits in title / sample questions / keywords
    if len(norm_q) >= 6:
        if norm_q in entry['title_norm']:
            score += 18.0
        if norm_q in entry['samples_norm']:
            score += 16.0

    for kp in entry['kw_phrases']:
        if kp in norm_q:
            word_cnt = len(kp.split())
            score += 5.0 + min(word_cnt * 2.5, 9.0)

    # 2. Bigram conceptual precision matching
    if q_bigrams:
        t_bg = len(q_bigrams & entry['title_bigrams'])
        s_bg = len(q_bigrams & entry['sample_bigrams'])
        k_bg = len(q_bigrams & entry['kw_bigrams'])
        score += (t_bg * 6.5) + (s_bg * 5.0) + (k_bg * 4.5)

    # 3. IDF-weighted token/stem matching across weighted fields
    matched_q_tokens = 0
    total_idf = 0.0
    matched_idf = 0.0
    for tok in q_tokens:
        stem = light_stem_arabic(tok)
        idf = max(idf_map.get(stem, idf_map.get(tok, 1.8)), 1.0)
        total_idf += idf
        tok_hit = False
        if tok in entry['title_stems'] or stem in entry['title_stems']:
            score += 3.2 * idf
            tok_hit = True
        if tok in entry['kw_stems'] or stem in entry['kw_stems']:
            score += 2.8 * idf
            tok_hit = True
        if tok in entry['sample_stems'] or stem in entry['sample_stems']:
            score += 2.2 * idf
            tok_hit = True
        if tok in entry['summary_stems'] or stem in entry['summary_stems']:
            score += 1.3 * idf
            tok_hit = True
        if tok in entry['content_stems'] or stem in entry['content_stems']:
            score += 0.65 * idf
            tok_hit = True
        if tok_hit:
            matched_q_tokens += 1
            matched_idf += idf

    if matched_q_tokens == 0 and score < 5.0:
        return 0.0

    # IDF-weighted coverage multiplier
    idf_coverage = matched_idf / max(total_idf, 1.0)
    score *= (0.70 + 0.70 * idf_coverage)

    # 4. Intent-to-category alignment bonus
    cat_bonuses = _INTENT_CATEGORY_BONUS.get(intent, {})
    score += cat_bonuses.get(art.category, 0.0)
    if intent == 'NEXT_STAGE' and art.slug == 'next-step-quick-reference' and not any(
        k in norm_q for k in ('تحسين', 'خطه الزياره', 'زياره')
    ):
        score += 4.5

    # 5. Domain precision disambiguator
    score += _domain_disambiguation_adjustment(art.slug, norm_q, q_stems)

    # 6. User role relevance boost
    if user_role and art.target_roles and user_role in art.target_roles:
        score += 1.5

    # 7. Small priority tie-breaker
    score += (art.priority or 50) / 100.0
    return round(max(score, 0.0), 3)


def generate_assistant_reply(user, raw_question: str, conversation=None) -> dict:
    """
    Core synchronous answer generator combining:
      1. Conversational Context Memory & Follow-Up Resolution (Phase 1)
      2. Arabic NLP Normalization, Typo Canonicalization & Fuzzy Vocab Recovery
      3. Role-Aware & Tenant-Safe Live DB Introspection
      4. Smart Structured Comparison Tables (Curated + Dynamic Fallback)
      5. Corpus-Wide IDF + Bigram + Domain Disambiguation Search over KnowledgeArticle
      6. Section-Level Pinpoint Extraction + Multi-Facet Synthesis + Role-Filtered Deep Links
    """
    ensure_kb_seeded()
    question = (raw_question or '').strip()
    role = getattr(user, 'role', '')
    display_name = user.get_full_name() or user.username

    if not question:
        return {
            'answer': f'مرحباً {display_name}! يرجى كتابة سؤالك حول مجلس الاعتماد الأكاديمي أو التعليم العالي في اليمن أو أي دورة أو صلاحية في النظام.',
            'detected_intent': 'GREETING',
            'confidence': 1.0,
            'matched_articles': [],
            'suggested_links': [],
            'related_questions': get_quick_prompts_for_user(user)[:4],
            'context_used': False,
            'comparison_mode': False,
            'pinpoint_mode': False,
        }

    intent = detect_intent(question)

    # ── 1. Pure Greeting ───────────────────────────────────────────────────────
    if intent == 'GREETING':
        hub_label, hub_url = ROLE_HOME_HUBS.get(role, ('لوحة التحكم الرئيسية', '/'))
        answer = (
            f'أهلاً ومرحباً بك **{display_name}** ({user.get_role_display()})! 👋\n\n'
            f'أنا **المساعد الذكي لبوابة مجلس الاعتماد الأكاديمي (CAQA اليمن)**. '
            f'كيف يمكنني مساعدتك اليوم؟ يمكنك سؤالي عن:\n'
            f'- **التعليم العالي ومجلس الاعتماد في اليمن:** الهياكل التنظيمية والموظفون، الملفات والتقارير المتبادلة، القوانين وأنواع اللوائح، والترخيص الأولي والنهائي.\n'
            f'- **دورات العمل ومراحلها:** الاعتماد (7 مراحل)، الافتتاح (6 مراحل)، التقييم الخارجي وتوزيع المهام وخطط الزيارات، التحسين المستمر وأنواع خططه (6 مراحل)، التظلمات (14 خطوة)، واعتماد لائحة معايير جديدة.\n'
            f'- **المقارنات الذكية:** اسأل *«قارن بين الاعتماد المؤسسي والبرامجي»* أو *«ما الفرق بين الترخيص الأولي والنهائي؟»*.\n'
            f'- **أسئلة المتابعة التفاعلية:** يمكنك متابعة الحديث مباشرة مثل *«اشرح المرحلة الثالثة»* أو *«ومن يوقّع فيها؟»*.'
        )
        return {
            'answer': answer,
            'detected_intent': intent,
            'confidence': 1.0,
            'matched_articles': [],
            'suggested_links': _filter_links_for_user([{'label': hub_label, 'url': hub_url, 'roles': []}], user),
            'related_questions': get_quick_prompts_for_user(user)[:4],
            'context_used': False,
            'comparison_mode': False,
            'pinpoint_mode': False,
        }

    # ── 1.2. Deep Live Reference Code Tracker (CAQA-*, OPEN-*, GRV-*, IMP-*, CERT-*) ──
    ref_hit = track_reference_code_live(user, question)
    if ref_hit:
        return {
            'answer': ref_hit['answer'],
            'detected_intent': ref_hit['intent'],
            'confidence': 0.99,
            'matched_articles': [],
            'suggested_links': ref_hit.get('links', [])[:5],
            'related_questions': get_quick_prompts_for_user(user)[:4],
            'context_used': False,
            'comparison_mode': False,
            'pinpoint_mode': False,
        }

    # ── 1.3. Deep Live Entity Lookup (University / College / Licenses / Accreditation) ──
    if intent not in ('LIVE_MY_TASKS', 'LIVE_MY_ROLE', 'LIVE_FEES', 'LIVE_STANDARDS', 'COMPARE'):
        entity_hit = query_institution_entity_live(user, question)
        if entity_hit:
            return {
                'answer': entity_hit['answer'],
                'detected_intent': entity_hit['intent'],
                'confidence': 0.98,
                'matched_articles': [],
                'suggested_links': entity_hit.get('links', [])[:5],
                'related_questions': get_quick_prompts_for_user(user)[:4],
                'context_used': False,
                'comparison_mode': False,
                'pinpoint_mode': False,
            }

    # ── 1.5. Conversational Context Memory (Resolve Follow-Up References) ──────
    ctx = resolve_conversational_followup(question, conversation, intent)
    effective_question = ctx['augmented_query'] if ctx['is_followup'] else question
    if ctx['is_followup'] and intent == 'GENERAL_INFO':
        # Re-detect intent with resolved topic if user asked a short elliptical follow-up
        intent = detect_intent(effective_question)

    norm_q = normalize_arabic(effective_question)
    raw_tokens, _ = tokenize_arabic(effective_question)

    # ── 2. Live DB Introspection (when intent requires live data) ──────────────
    live_text = ''
    live_links = []
    if intent == 'LIVE_MY_TASKS':
        live_text, live_links = _live_my_tasks_snapshot(user)
    elif intent == 'LIVE_MY_ROLE':
        live_text, live_links = _live_my_role_and_permissions(user)
    elif intent == 'LIVE_FEES':
        live_text, live_links = _live_fees_snapshot(user)
    elif intent == 'LIVE_STANDARDS':
        live_text, live_links = _live_standards_snapshot(user, question)

    # ── 3. Load KB Corpus + Check Curated Structured Comparisons First ─────────
    articles = list(KnowledgeArticle.objects.filter(is_active=True))
    articles_by_slug = {a.slug: a for a in articles}
    indexed, idf_map, vocab_stems = _build_corpus_index(articles)

    q_tokens = recover_fuzzy_tokens(raw_tokens, vocab_stems)
    q_stems = set()
    for t in q_tokens:
        q_stems.add(t)
        q_stems.add(light_stem_arabic(t))
    q_bigrams = extract_bigrams(q_tokens)
    recovered_norm = ' '.join(q_tokens)
    combined_norm_q = norm_q + (' ' + recovered_norm if recovered_norm != norm_q else '')

    curated_cmp = match_curated_comparison(combined_norm_q, articles_by_slug)
    if curated_cmp:
        parts = []
        if ctx['context_note']:
            parts.append(f"> 💡 {ctx['context_note']}\n")
        if live_text:
            parts.append(live_text)
            parts.append('\n---\n')
        parts.append(curated_cmp['answer_md'])
        matched_arts = [curated_cmp['matched_article']] if curated_cmp['matched_article'] else []
        if matched_arts:
            full_art = matched_arts[0]
            parts.append(
                f"\n[[DETAILS_START:عرض الدليل المرجعي الكامل — {full_art.title}]]\n"
                f"{full_art.content}\n"
                f"[[DETAILS_END]]"
            )
        suggested_links = list(live_links) + _filter_links_for_user(curated_cmp['links'], user)
        related_questions = []
        for art in matched_arts:
            suggested_links.extend(_filter_links_for_user(art.action_links, user))
            for sq in (art.sample_questions or []):
                if sq not in related_questions and normalize_arabic(sq) != norm_q:
                    related_questions.append(sq)
        dedup_links, seen_urls = [], set()
        for lk in suggested_links:
            if lk['url'] not in seen_urls:
                seen_urls.add(lk['url'])
                dedup_links.append(lk)
        return {
            'answer': '\n'.join(parts),
            'detected_intent': 'COMPARE',
            'confidence': 0.99,
            'matched_articles': matched_arts,
            'suggested_links': dedup_links[:6],
            'related_questions': (related_questions or get_quick_prompts_for_user(user))[:4],
            'context_used': bool(ctx['is_followup']),
            'comparison_mode': True,
            'pinpoint_mode': False,
        }

    # ── 4. Score All KB Articles with IDF + Bigrams + Disambiguation + Memory ──
    scored = []
    for entry in indexed:
        art = entry['article']
        sc = _score_indexed_article(
            entry=entry,
            norm_q=combined_norm_q,
            q_tokens=q_tokens,
            q_stems=q_stems,
            q_bigrams=q_bigrams,
            idf_map=idf_map,
            intent=intent,
            user_role=role,
        )
        # Conversational continuity boost for follow-up questions targeting the active article
        if ctx['is_followup'] and ctx['prev_article'] and art.pk == ctx['prev_article'].pk:
            if ctx['followup_aspect'] in ('STAGE', 'DETAILS', 'WHO', 'NEXT'):
                sc += 35.0
            elif ctx['followup_aspect'] == 'FEES':
                sc += 12.0
        if sc > 0:
            scored.append((sc, art))
    scored.sort(key=lambda pair: pair[0], reverse=True)

    # Dynamic Comparison Fallback for 'قارن بين X و Y' outside the curated catalog
    if is_comparison_question(combined_norm_q):
        def _side_search(side_text: str):
            s_norm = normalize_arabic(side_text)
            s_toks, _ = tokenize_arabic(side_text)
            s_toks = recover_fuzzy_tokens(s_toks, vocab_stems)
            s_stems = {st for t in s_toks for st in (t, light_stem_arabic(t))}
            s_bg = extract_bigrams(s_toks)
            res = []
            for ent in indexed:
                val = _score_indexed_article(
                    entry=ent,
                    norm_q=s_norm,
                    q_tokens=s_toks,
                    q_stems=s_stems,
                    q_bigrams=s_bg,
                    idf_map=idf_map,
                    intent='GENERAL_INFO',
                    user_role=role,
                )
                if val > 0:
                    res.append((val, ent['article']))
            res.sort(key=lambda pair: pair[0], reverse=True)
            return res

        dyn_cmp = synthesize_dynamic_comparison(combined_norm_q, scored, side_search_fn=_side_search)
        if dyn_cmp:
            parts = []
            if ctx['context_note']:
                parts.append(f"> 💡 {ctx['context_note']}\n")
            parts.append(dyn_cmp['answer_md'])
            matched_arts = dyn_cmp['matched_articles']
            suggested_links = list(live_links)
            related_questions = []
            for art in matched_arts:
                suggested_links.extend(_filter_links_for_user(art.action_links, user))
                for sq in (art.sample_questions or []):
                    if sq not in related_questions and normalize_arabic(sq) != norm_q:
                        related_questions.append(sq)
            dedup_links, seen_urls = [], set()
            for lk in suggested_links:
                if lk['url'] not in seen_urls:
                    seen_urls.add(lk['url'])
                    dedup_links.append(lk)
            return {
                'answer': '\n'.join(parts),
                'detected_intent': 'COMPARE',
                'confidence': 0.94,
                'matched_articles': matched_arts,
                'suggested_links': dedup_links[:6],
                'related_questions': (related_questions or get_quick_prompts_for_user(user))[:4],
                'context_used': bool(ctx['is_followup']),
                'comparison_mode': True,
                'pinpoint_mode': False,
            }

    # Detect whether the question is genuinely compound (asking two distinct aspects at once)
    is_compound_q = (not ctx['is_followup']) and len(q_tokens) >= 8 and (
        any(
            sep in norm_q
            for sep in ('وايضا', 'مع وصف', 'والملفات', 'ثم بعدها', 'و ما هي', 'وما هي', 'وكيف', 'ومن يصدر', 'ومتي', 'اذكر الملفات')
        )
        or ('موظفي' in norm_q and 'الملفات' in norm_q)
    )

    top_matches = []
    top_score = scored[0][0] if scored else 0.0
    if scored and top_score >= 6.0:
        top_matches.append(scored[0][1])
        if len(scored) > 1:
            sec_score, sec_art = scored[1]
            third_score = scored[2][0] if len(scored) > 2 else 0.0
            if is_compound_q:
                stands_out = (sec_score >= max(top_score * 0.42, 80.0)) and (sec_score >= third_score * 1.50)
                if sec_score >= max(top_score * 0.65, 18.0) or stands_out:
                    top_matches.append(sec_art)
            else:
                if sec_score >= max(top_score * 0.82, 12.0):
                    top_matches.append(sec_art)

    # ── 5. Compose Final Answer (with Section-Level Pinpoint Extraction) ───────
    suggested_links = list(live_links)
    related_questions = []

    if live_text and not top_matches:
        return {
            'answer': live_text,
            'detected_intent': intent,
            'confidence': 0.95,
            'matched_articles': [],
            'suggested_links': suggested_links[:5],
            'related_questions': get_quick_prompts_for_user(user)[:4],
            'context_used': bool(ctx['is_followup']),
            'comparison_mode': False,
            'pinpoint_mode': False,
        }

    if top_matches:
        primary = top_matches[0]
        parts = []
        if ctx['context_note']:
            parts.append(f"> 💡 {ctx['context_note']}\n")
        if live_text:
            parts.append(live_text)
            parts.append('\n---\n')

        pinpoint = extract_pinpoint_answer(
            question=question,
            article=primary,
            is_followup=ctx['is_followup'],
            followup_aspect=ctx['followup_aspect'],
        )

        if pinpoint and not is_compound_q:
            parts.append(f"### 🎯 {pinpoint['direct_heading']}\n")
            quoted_lines = '\n'.join(f"> {ln}" if ln.strip() else ">" for ln in pinpoint['direct_excerpt'].splitlines())
            parts.append(quoted_lines)
            parts.append(
                f"\n[[DETAILS_START:عرض الدليل والتفاصيل الكاملة — {primary.title}]]\n"
                f"**الخلاصة:** {primary.summary}\n\n"
                f"{primary.content}\n"
                f"[[DETAILS_END]]"
            )
            pinpoint_mode = True
        else:
            parts.append(f'### {primary.title}\n')
            parts.append(f'**الخلاصة:** {primary.summary}\n')
            flow_markup = get_workflow_flow_markup(primary.slug)
            if flow_markup:
                parts.append(flow_markup + '\n')
            parts.append(primary.content)
            pinpoint_mode = False

        if len(top_matches) > 1:
            secondary = top_matches[1]
            if is_compound_q:
                parts.append(f'\n---\n### تفصيل مكمل مرتبط بسؤالك: {secondary.title}\n')
                parts.append(f'**الخلاصة:** {secondary.summary}\n')
                parts.append(secondary.content)
            else:
                parts.append(f'\n---\n### موضوع مرتبط: {secondary.title}\n{secondary.summary}')

        for art in top_matches:
            suggested_links.extend(_filter_links_for_user(art.action_links, user))
            for sq in (art.sample_questions or []):
                if sq not in related_questions and normalize_arabic(sq) != norm_q:
                    related_questions.append(sq)

        dedup_links = []
        seen_urls = set()
        for lk in suggested_links:
            if lk['url'] not in seen_urls:
                seen_urls.add(lk['url'])
                dedup_links.append(lk)

        if top_score < 14.0:
            confidence = round(0.28 + (top_score / 55.0), 2)
        else:
            confidence = min(0.99, round(0.55 + (top_score / 65.0), 2))
        final_answer = '\n'.join(parts)
        engine_mode = 'LOCAL_DETERMINISTIC'

        # Optional strictly-local Ollama Grounded RAG refinement (if enabled by Admin; instant fallback on failure)
        try:
            runtime_cfg = AssistantRuntimeSettings.objects.first()
            if runtime_cfg and runtime_cfg.ollama_enabled:
                refined = refine_with_local_ollama(
                    question=question,
                    grounded_context=final_answer,
                    user_role_label=user.get_role_display(),
                    settings_obj=runtime_cfg,
                )
                if refined:
                    final_answer = refined
                    engine_mode = 'LOCAL_OLLAMA_RAG'
        except Exception:
            pass

        return {
            'answer': final_answer,
            'detected_intent': intent,
            'confidence': confidence,
            'matched_articles': top_matches,
            'suggested_links': dedup_links[:6],
            'related_questions': (related_questions or get_quick_prompts_for_user(user))[:4],
            'context_used': bool(ctx['is_followup']),
            'comparison_mode': False,
            'pinpoint_mode': pinpoint_mode,
            'engine_mode': engine_mode,
        }

    # ── 6. Graceful Low-Confidence Fallback ────────────────────────────────────
    hub_label, hub_url = ROLE_HOME_HUBS.get(role, ('لوحة التحكم الرئيسية', '/'))
    fallback_answer = (
        f'لم أجد تطابقاً مباشراً لسؤالك: **«{question}»**، ولكن يمكنك إعادة صياغته بذكر اسم الجهة أو الدورة أو الإجراء المطلوب.\n\n'
        f'### أبرز المجالات التي أجيبك عنها بدقة وتفصيل:\n'
        f'- **وزارة التعليم العالي باليمن:** موظفو القطاعات والديوان ودور كل موظف، الملفات والتقارير المتبادلة، أنواع اللوائح، والترخيص الأولي والنهائي.\n'
        f'- **مجلس الاعتماد الأكاديمي (CAQA):** موظفو المجلس والإدارات الـ 9، اعتماد لائحة معايير جديدة، التقييم الخارجي وتوزيع المهام، أنواع خطط الزيارات وتنفيذها، وأنواع خطط التحسين.\n'
        f'- **المقارنات الذكية:** قارن بين الاعتماد المؤسسي والبرامجي، الترخيص الأولي والنهائي، التعليق والسحب، أو الوزارة والمجلس.\n'
        f'- **عمل ومكونات النظام والاستعلام الحي:** جميع الدورات الـ 8، الأدوار الـ 26، ومهامك والرسوم والمعايير الحالية.'
    )
    return {
        'answer': fallback_answer,
        'detected_intent': intent,
        'confidence': 0.2,
        'matched_articles': [],
        'suggested_links': _filter_links_for_user([
            {'label': hub_label, 'url': hub_url, 'roles': []},
            {'label': 'السجل الوطني ودليل الجامعات', 'url': '/registry/', 'roles': []},
            {'label': 'الأدلة والمعايير الوطنية', 'url': '/standards/', 'roles': []},
        ], user),
        'related_questions': get_quick_prompts_for_user(user)[:4],
        'context_used': False,
        'comparison_mode': False,
        'pinpoint_mode': False,
    }


@transaction.atomic
def ask_assistant(user, question: str, conversation_id=None) -> dict:
    """
    Persists a user question and the generated assistant reply in AssistantConversation
    and returns a JSON-serializable payload.
    """
    conv = None
    if conversation_id:
        conv = AssistantConversation.objects.filter(pk=conversation_id, user=user).first()
    if conv is None:
        conv = AssistantConversation.objects.filter(user=user, is_active=True).order_by('-updated_at').first()
    if conv is None:
        title_snippet = (question or 'محادثة جديدة').strip()[:80]
        conv = AssistantConversation.objects.create(user=user, title=title_snippet, is_active=True)
    elif conv.title == 'محادثة مع المساعد الذكي' and question.strip():
        conv.title = question.strip()[:80]
        conv.save(update_fields=['title', 'updated_at'])

    user_msg = AssistantMessage.objects.create(
        conversation=conv,
        sender=AssistantMessage.SenderType.USER,
        content=(question or '').strip(),
    )

    result = generate_assistant_reply(user, question, conversation=conv)

    bot_msg = AssistantMessage.objects.create(
        conversation=conv,
        sender=AssistantMessage.SenderType.ASSISTANT,
        content=result['answer'],
        detected_intent=result['detected_intent'],
        suggested_links=result['suggested_links'],
        confidence_score=result['confidence'],
    )
    if result['matched_articles']:
        bot_msg.matched_articles.set(result['matched_articles'])

    conv.save(update_fields=['updated_at'])

    return {
        'ok': True,
        'conversation_id': conv.pk,
        'user_message_id': user_msg.pk,
        'message_id': bot_msg.pk,
        'answer': result['answer'],
        'detected_intent': result['detected_intent'],
        'confidence': result['confidence'],
        'suggested_links': result['suggested_links'],
        'related_questions': result['related_questions'],
        'matched_titles': [a.title for a in result['matched_articles']],
        'context_used': result.get('context_used', False),
        'comparison_mode': result.get('comparison_mode', False),
        'pinpoint_mode': result.get('pinpoint_mode', False),
        'created_at': bot_msg.created_at.strftime('%H:%M'),
    }


def get_smart_autocomplete_suggestions(user, raw_query: str, limit: int = 6) -> list[dict]:
    """
    Fast, typo-tolerant, tenant-safe live autocomplete suggestions while typing:
    combines active KB sample questions, curated comparisons, role quick prompts,
    and the user's own active workflow reference numbers.
    """
    ensure_kb_seeded()
    q = (raw_query or '').strip()
    if len(q) < 2:
        return []

    norm_q = normalize_arabic(q)
    q_tokens, q_stems = tokenize_arabic(q)
    q_lower = q.lower()

    candidates: list[tuple[float, str, str]] = []
    seen_norm = set()

    def add_cand(score: float, text: str, badge: str):
        nt = normalize_arabic(text)
        if not nt or nt in seen_norm:
            return
        seen_norm.add(nt)
        candidates.append((score, text.strip(), badge))

    # 1. Tenant-safe live reference code suggestions when typing CAQA / OPEN / GRV / IMP / "أين وصل" / "تتبع"
    if any(k in q_lower for k in ('caqa', 'open', 'grv', 'imp')) or any(
        k in norm_q for k in ('اين وصل', 'تتبع', 'طلب', 'حاله', 'تظلم')
    ):
        from apps.accreditation.models import AccreditationApplication
        from apps.institutions.models import OpeningRequest
        from apps.assistant.live_queries import _is_oversight_user

        is_oversight = _is_oversight_user(user)
        inst_id = getattr(user, 'institution_id', None)
        app_qs = AccreditationApplication.objects.order_by('-updated_at')
        open_qs = OpeningRequest.objects.order_by('-updated_at')
        if not is_oversight:
            if inst_id:
                app_qs = app_qs.filter(institution_id=inst_id)
                open_qs = open_qs.filter(institution_id=inst_id)
            else:
                app_qs = app_qs.none()
                open_qs = open_qs.none()

        for app in app_qs[:5]:
            code = app.application_number
            if code and (q_lower in code.lower() or any(k in norm_q for k in ('اين وصل', 'تتبع', 'طلب'))):
                sc = 45.0 if q_lower in code.lower() else 16.0
                add_cand(sc, f'أين وصل الطلب {code} وما الخطوة التالية؟', 'تتبع حي')
        for oreq in open_qs[:4]:
            code = oreq.request_number
            if code and (q_lower in code.lower() or any(k in norm_q for k in ('اين وصل', 'تتبع', 'افتتاح'))):
                sc = 45.0 if q_lower in code.lower() else 15.0
                add_cand(sc, f'تتبع طلب الافتتاح {code}', 'تتبع حي')

    # 2. Curated comparison suggestions
    comparison_prompts = [
        'قارن بين الاعتماد المؤسسي والبرامجي',
        'ما الفرق بين الترخيص الأولي والترخيص النهائي في اليمن؟',
        'ما الفرق بين وزارة التعليم العالي ومجلس الاعتماد الأكاديمي في اليمن؟',
        'قارن بين تعليق الشهادة وسحب الشهادة',
        'قارن بين خطة التحسين للاعتماد المشروط وخطة التطوير المستمر للاعتماد الكامل',
        'ما الفرق بين رئيس فريق التقييم الخارجي وعضو فريق التقييم الخارجي؟',
        'قارن بين القطاع الطبي والهندسي والإنساني في المعايير',
        'قارن بين صلاحيات رئيس الجامعة وعميد الكلية ومسؤول الجودة',
    ]
    for cp in comparison_prompts:
        nc = normalize_arabic(cp)
        sc = _autocomplete_match_score(norm_q, q_tokens, q_stems, nc)
        if sc > 0:
            add_cand(sc + (4.0 if any(w in norm_q for w in ('قارن', 'الفرق', 'مقارن')) else 0.0), cp, 'مقارنة')

    # 3. Role-tailored quick prompts
    for qp in get_quick_prompts_for_user(user):
        nq = normalize_arabic(qp)
        sc = _autocomplete_match_score(norm_q, q_tokens, q_stems, nq)
        if sc > 0:
            add_cand(sc + 3.0, qp, 'مقترح لدورك')

    # 4. Active KB sample questions & titles
    for art in KnowledgeArticle.objects.filter(is_active=True).only('slug', 'title', 'sample_questions', 'category', 'priority'):
        for sq in (art.sample_questions or []):
            ns = normalize_arabic(sq)
            sc = _autocomplete_match_score(norm_q, q_tokens, q_stems, ns)
            if sc > 0:
                badge = 'ماذا لو؟' if art.slug.startswith('whatif-') else 'موسوعة'
                add_cand(sc + (art.priority / 100.0), sq, badge)
        nt = normalize_arabic(art.title)
        sc_t = _autocomplete_match_score(norm_q, q_tokens, q_stems, nt)
        if sc_t >= 8.0:
            add_cand(sc_t, art.title, 'دليل')

    candidates.sort(key=lambda item: item[0], reverse=True)
    return [{'text': text, 'badge': badge} for _, text, badge in candidates[:limit]]


def _autocomplete_match_score(norm_q: str, q_tokens: list[str], q_stems: set[str], norm_target: str) -> float:
    if not norm_q or not norm_target:
        return 0.0
    score = 0.0
    if norm_target.startswith(norm_q):
        score += 24.0
    elif norm_q in norm_target:
        score += 18.0

    if q_tokens:
        _, t_stems = tokenize_arabic(norm_target)
        hits = 0
        for tok in q_tokens:
            if tok in norm_target or light_stem_arabic(tok) in t_stems:
                hits += 1
        if hits > 0:
            score += (hits * 5.0) + (hits / len(q_tokens)) * 6.0
    return score
