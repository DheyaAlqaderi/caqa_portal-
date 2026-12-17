"""
CAQA Smart Assistant — Conversational Context Memory & Follow-Up Resolution (Phase 1)
الذاكرة السياقية للمحادثة وفهم أسئلة المتابعة والضمائر والإشارات للمراحل السابقة
"""
import re

from apps.assistant.arabic_nlp import normalize_arabic, tokenize_arabic
from apps.assistant.models import AssistantMessage


# Explicit back-reference / follow-up cues in Arabic (unified forms: ة->ه, ئ->ي, ؤ->و, ى->ي)
_FOLLOWUP_PHRASES = (
    'هذه المرحله', 'هذي المرحله', 'المرحله الاولي', 'المرحله الثانيه', 'المرحله الثالثه',
    'المرحله الرابعه', 'المرحله الخامسه', 'المرحله السادسه', 'المرحله السابعه',
    'الخطوه الاولي', 'الخطوه الثانيه', 'الخطوه الثالثه', 'الخطوه الرابعه', 'الخطوه الخامسه',
    'فيها', 'منها', 'عنها', 'عنه', 'بها', 'بعدها', 'بعد ذلك', 'وماذا بعدها', 'ماذا بعدها',
    'رسومها', 'رسومه', 'تكلفتها', 'مدتها', 'شروطها', 'انواعها', 'مكوناتها', 'مراحلها', 'خطواتها',
    'دوره', 'دورها', 'مهامه', 'مهامها', 'صلاحياته', 'صلاحياتها', 'مسوولياته',
    'اشرحها', 'اشرحه', 'وضحها', 'وضحه', 'فصلها', 'فصل اكثر', 'تفصيل اكثر', 'توسع', 'المزيد',
    'طيب', 'حسنا', 'تمام', 'اكمل', 'كمل', 'وبالنسبه ل', 'وماذا عن', 'ماذا عن', 'طيب و',
    'نفس الموضوع', 'في نفس', 'السابقه', 'السابق', 'المذكوره', 'المذكور',
)

# Standalone domain anchors that signal the user is starting a NEW independent topic
_STANDALONE_DOMAIN_ANCHORS = (
    'التعليم العالي', 'وزاره التعليم', 'مجلس الاعتماد', 'التظلم', 'تظلم', 'الافتتاح', 'افتتاح',
    'التحسين', 'تحسين', 'التقييم الخارجي', 'الفريق الخارجي', 'المراجعه الخارجيه',
    'الزيارات الخارجيه', 'خطه الزياره', 'الزياره الميدانيه', 'الترخيص الاولي', 'الترخيص النهايي',
    'لايحه معايير', 'انواع اللوايح', 'مكونات النظام', 'السجل الوطني', 'البيانات الصحفيه',
    'شعار', 'توقيع', 'ختم', 'عميد كليه', 'مسوول الجوده', 'حذف المسوده', 'جلسه التصويت',
    'النصاب القانوني', 'لجنه التظلم', 'قرارات المجلس', 'المحكمين',
)

_STAGE_NUM_RE = re.compile(
    r'(?:المرحله|الخطوه|مرحله|خطوه)\s*(?:رقم\s*)?([1-9]|1[0-4]|الاولي|الثانيه|الثالثه|الرابعه|الخامسه|السادسه|السابعه|الثامنه|التاسعه|العاشره)'
)


_LEADING_QUESTION_PHRASES = (
    'كيف تمر ', 'كيف يكلف ', 'كيف ينفذ ', 'كيف يعمل ', 'كيف ', 'ما هي ', 'ما هو ',
    'ماذا يستلم ', 'ماذا يفعل ', 'من يعين ', 'من يملك ', 'عدد لي ', 'اذكر لي ',
    'اشرح لي ', 'اعطني ', 'بعد استلام ', 'مراحل دوره ', 'انواع ',
)


def _extract_topic_keywords(article) -> str:
    """
    Extracts a pure domain noun anchor from the previous matched article
    (stripping leading interrogative verbs so aspect-pivoting follow-ups like
    'وما هي أنواعها؟' don't get pulled back by 'كيف تمر ...').
    """
    title = (article.title or '').strip()
    short = re.split(r'[:؟?—–(]', title)[0].strip()
    base = short if len(short) >= 8 else title[:90]
    norm_base = normalize_arabic(base)
    for prefix in _LEADING_QUESTION_PHRASES:
        if norm_base.startswith(prefix):
            norm_base = norm_base[len(prefix):].strip()
            break
    # Keep first 5 meaningful words as clean topic anchor
    words = norm_base.split()[:5]
    return ' '.join(words) if words else norm_base


def resolve_conversational_followup(question: str, conversation, intent: str) -> dict:
    """
    Inspects recent turns in `conversation` to detect whether `question` is a follow-up
    to the previously discussed topic, resolving pronouns and stage/aspect references.

    Returns dict:
        is_followup: bool
        prev_article: KnowledgeArticle | None
        prev_topic_label: str
        augmented_query: str
        context_note: str
        followup_aspect: str ('STAGE' | 'FEES' | 'TYPES' | 'WHO' | 'DETAILS' | 'NEXT' | '')
    """
    empty = {
        'is_followup': False,
        'prev_article': None,
        'prev_topic_label': '',
        'augmented_query': question,
        'context_note': '',
        'followup_aspect': '',
    }
    if not conversation or not question:
        return empty
    # Never hijack greetings or personal live queries
    if intent in ('GREETING', 'LIVE_MY_TASKS', 'LIVE_MY_ROLE'):
        return empty

    norm_q = normalize_arabic(question)
    tokens, _ = tokenize_arabic(question)
    if not norm_q:
        return empty

    # Fetch last 3 assistant messages (most recent first) to find active topic article
    recent_bot_msgs = list(
        AssistantMessage.objects.filter(
            conversation=conversation,
            sender=AssistantMessage.SenderType.ASSISTANT,
        )
        .prefetch_related('matched_articles')
        .order_by('-created_at', '-id')[:3]
    )
    prev_article = None
    for msg in recent_bot_msgs:
        arts = list(msg.matched_articles.all())
        if arts:
            prev_article = arts[0]
            break

    if prev_article is None:
        return empty

    # Does the user explicitly name a new standalone domain?
    has_new_anchor = any(anchor in norm_q for anchor in _STANDALONE_DOMAIN_ANCHORS)
    has_followup_cue = any(cue in norm_q for cue in _FOLLOWUP_PHRASES) or bool(_STAGE_NUM_RE.search(norm_q))
    is_very_short_elliptical = len(tokens) <= 4 and not has_new_anchor

    # If the question clearly introduces a standalone domain AND has no explicit pronoun/back-ref cue, treat as new topic
    if has_new_anchor and not (len(tokens) <= 5 and has_followup_cue):
        return empty

    if not (has_followup_cue or is_very_short_elliptical):
        return empty

    # Identify what aspect the follow-up is asking about
    aspect = 'DETAILS'
    if _STAGE_NUM_RE.search(norm_q):
        aspect = 'STAGE'
    elif any(w in norm_q for w in ('رسوم', 'تكلفه', 'مبلغ', 'سعر', 'دفع', 'ارجاع')):
        aspect = 'FEES'
    elif any(w in norm_q for w in ('انواع', 'اقسام', 'تصنيف', 'كم نوع')):
        aspect = 'TYPES'
    elif any(w in norm_q for w in ('من يوقع', 'من يوافق', 'من يصدر', 'من المسوول', 'من ينفذ', 'من يعين', 'صلاحيه')):
        aspect = 'WHO'
    elif any(w in norm_q for w in ('بعدها', 'بعد ذلك', 'الخطوه التاليه', 'المرحله التاليه', 'ماذا بعد')):
        aspect = 'NEXT'

    topic_label = _extract_topic_keywords(prev_article)

    # Build augmented query blending the user's follow-up with the active topic anchor
    # Strip vague pronouns cleanly while keeping full user wording
    augmented_query = f'{question} {topic_label}'
    context_note = f'استكمالاً لسياق محادثتك حول: **{prev_article.title}**'

    return {
        'is_followup': True,
        'prev_article': prev_article,
        'prev_topic_label': topic_label,
        'augmented_query': augmented_query,
        'context_note': context_note,
        'followup_aspect': aspect,
    }
