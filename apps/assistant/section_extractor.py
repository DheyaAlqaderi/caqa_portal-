"""
CAQA Smart Assistant — Section-Level Pinpoint Answer Extractor (Phase 1)
مستخرج الفقرات الدقيقة: يبرز الإجابة المباشرة للجزئية المسؤول عنها فقط مع إبقاء الدليل الكامل قابلاً للتوسيع
"""
import re

from apps.assistant.arabic_nlp import light_stem_arabic, normalize_arabic, tokenize_arabic


# Explicit cues showing the user wants the FULL list / full lifecycle (do NOT collapse!)
_BROAD_OVERVIEW_CUES = (
    'عدد لي', 'اذكر لي', 'اذكر جميع', 'كل موظف', 'كل واحد', 'كافه', 'جميع مراحل',
    'ما هي مراحل', 'مراحل دوره', 'خطوات الحصول', 'انواع خطط', 'انواع اللوايح',
    'انواع الزيارات', 'مكونات النظام', 'عمل ومكونات', 'كيف تمر', 'بعد استلام خطه',
    'كيف يكلف رئيس', 'ما هو الذي يستلمه', 'ملفات والتقارير التي تصل',
)

# Arabic ordinal / numeric stage mapping
_ARABIC_ORDINAL_TO_NUM = {
    'الاولي': 1, 'الاول': 1, '1': 1,
    'الثانيه': 2, 'الثاني': 2, '2': 2,
    'الثالثه': 3, 'الثالث': 3, '3': 3,
    'الرابعه': 4, 'الرابع': 4, '4': 4,
    'الخامسه': 5, 'الخامس': 5, '5': 5,
    'السادسه': 6, 'السادس': 6, '6': 6,
    'السابعه': 7, 'السابع': 7, '7': 7,
    'الثامنه': 8, 'الثامن': 8, '8': 8,
    'التاسعه': 9, 'التاسع': 9, '9': 9,
    'العاشره': 10, 'العاشر': 10, '10': 10,
    'الحاديه عشر': 11, '11': 11,
    'الثانيه عشر': 12, '12': 12,
    'الثالثه عشر': 13, '13': 13,
    'الرابعه عشر': 14, '14': 14,
}

_STAGE_QUERY_RE = re.compile(
    r'(?:المرحله|الخطوه|مرحله|خطوه)\s*(?:رقم\s*)?'
    r'(1[0-4]|[1-9]|الاولي|الاول|الثانيه|الثاني|الثالثه|الثالث|الرابعه|الرابع|'
    r'الخامسه|الخامس|السادسه|السادس|السابعه|السابع|الثامنه|الثامن|التاسعه|التاسع|العاشره|العاشر)'
)

_NUMBERED_ITEM_RE = re.compile(r'^(\d+)\.\s+(.*)$')


def split_article_into_blocks(content: str) -> list[dict]:
    """
    Splits structured Markdown article content into fine-grained semantic blocks:
    - Each numbered item (e.g. '1. **المرحلة 1 ...**' + indented sub-bullets)
    - Each section under '### ' or '#### ' if not numbered
    Returns list of dicts: {'heading': str, 'item_num': int|None, 'text': str}
    """
    lines = (content or '').splitlines()
    blocks = []
    current_section = ''
    buf = []
    current_num = None

    def flush():
        nonlocal buf, current_num
        text = '\n'.join(buf).strip()
        if text:
            blocks.append({
                'heading': current_section,
                'item_num': current_num,
                'text': text,
            })
        buf = []
        current_num = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith('### ') or stripped.startswith('#### '):
            flush()
            current_section = stripped.lstrip('#').strip()
            continue

        num_match = _NUMBERED_ITEM_RE.match(stripped)
        if num_match:
            flush()
            current_num = int(num_match.group(1))
            buf.append(raw_line)
            continue

        if not stripped:
            # Blank line closes a standalone bullet block, keeps numbered block grouped only if next line is indented
            if buf and current_num is None:
                flush()
            elif buf:
                buf.append('')
            continue

        # Indented sub-bullet belongs to current numbered item
        if current_num is not None and (raw_line.startswith('   ') or raw_line.startswith('\t') or stripped.startswith('- ')):
            buf.append(raw_line)
            continue

        # Standalone bullet under a section
        if current_num is None and stripped.startswith('- '):
            flush()
            buf.append(raw_line)
            continue

        buf.append(raw_line)

    flush()
    return blocks


def extract_pinpoint_answer(
    question: str,
    article,
    is_followup: bool = False,
    followup_aspect: str = '',
) -> dict | None:
    """
    Determines if `question` targets a specific stage, role, or narrow fact inside `article`.
    If so, returns:
        {
            'direct_heading': str,
            'direct_excerpt': str,
            'reason': 'STAGE' | 'NARROW_FACT' | 'FOLLOWUP',
        }
    Otherwise returns None (meaning the full article should be displayed directly).
    """
    content = (article.content or '').strip()
    if len(content) < 600:
        return None

    norm_q = normalize_arabic(question)

    # Respect full-overview questions unless this is a targeted follow-up
    if not is_followup and any(cue in norm_q for cue in _BROAD_OVERVIEW_CUES):
        return None

    blocks = split_article_into_blocks(content)
    if len(blocks) < 3:
        return None

    # 1. Explicit Stage / Step Number Match (e.g. "اشرح لي المرحلة الرابعة" / "الخطوة 2")
    stage_match = _STAGE_QUERY_RE.search(norm_q)
    if stage_match:
        key = stage_match.group(1)
        target_num = _ARABIC_ORDINAL_TO_NUM.get(key)
        if target_num:
            # Match by explicit "المرحلة N" inside text first, then by item_num
            for blk in blocks:
                bnorm = normalize_arabic(blk['text'])
                if (
                    f'المرحله {target_num}' in bnorm
                    or f'مرحله {target_num}' in bnorm
                    or f'الخطوه {target_num}' in bnorm
                    or blk['item_num'] == target_num
                ):
                    return {
                        'direct_heading': f'الإجابة المباشرة — المرحلة/الخطوة رقم ({target_num})',
                        'direct_excerpt': blk['text'],
                        'reason': 'STAGE',
                    }

    # 2. Narrow Specific Fact / Single-Role Pinpoint (e.g. "ما دور القاضي فقط؟", "كم مدة ...؟", "ما هي المادة ...؟")
    narrow_triggers = (
        'فقط', 'ما دور ', 'ما مهام ', 'ما اختصاص ', 'كم مده', 'كم عدد اعضاء', 'الماده القانونيه',
        'النصاب القانوني', 'متي ترجع', 'متي يتم ارجاع', 'متي يعلق', 'متي تسحب', 'ما هو شرط',
        'كم نسبه', 'ما هي رسوم', 'الضمان البنكي', 'اقرار النزاهه', 'سند الاخلاء',
    )
    is_narrow = is_followup or any(nt in norm_q for nt in narrow_triggers)
    if not is_narrow:
        return None

    q_tokens, q_stems = tokenize_arabic(question)
    if not q_stems:
        return None

    # Remove generic article title stems so we score strictly on the SPECIFIC part the user asked about
    _, title_stems = tokenize_arabic(article.title)
    specific_stems = q_stems - title_stems
    eval_stems = specific_stems if specific_stems else q_stems

    # Compute within-article block frequency (local IDF) so unique discriminators
    # (e.g. 'القانونيه', 'البعثات', 'النصاب') outweigh repeated prefixes ('مدير', 'عام', 'الشوون')
    block_stems_list = []
    block_df = {}
    for blk in blocks:
        _, b_stems = tokenize_arabic(blk['heading'] + ' ' + blk['text'])
        block_stems_list.append(b_stems)
        for st in b_stems:
            block_df[st] = block_df.get(st, 0) + 1
    n_blocks = max(len(blocks), 1)

    scored_blocks = []
    for blk, b_stems in zip(blocks, block_stems_list):
        if not b_stems:
            continue
        first_line = blk['text'].splitlines()[0] if blk['text'] else ''
        _, fl_stems = tokenize_arabic(first_line)
        score = 0.0
        for st in (eval_stems & b_stems):
            df = block_df.get(st, 1)
            local_idf = 1.0 + (n_blocks / (df + 0.5))
            score += 2.5 * local_idf
            if st in fl_stems:
                score += 3.5 * local_idf
        score += len(q_stems & b_stems) * 0.5
        if score > 0:
            scored_blocks.append((score, blk))

    if not scored_blocks:
        return None

    scored_blocks.sort(key=lambda pair: pair[0], reverse=True)
    top_sc, top_blk = scored_blocks[0]
    second_sc = scored_blocks[1][0] if len(scored_blocks) > 1 else 0.0

    # Activate pinpoint excerpt when top block clearly beats the rest
    if top_sc >= 8.0 and (second_sc == 0.0 or top_sc >= second_sc * 1.25):
        heading = top_blk['heading'] or 'الإجابة المباشرة المحددة لسؤالك'
        return {
            'direct_heading': f'الإجابة المباشرة — {heading}',
            'direct_excerpt': top_blk['text'],
            'reason': 'FOLLOWUP' if is_followup else 'NARROW_FACT',
        }

    return None
