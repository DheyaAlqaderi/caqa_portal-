"""
CAQA Smart Assistant — Advanced Arabic NLP, Typo & Fuzzy Recovery, Bigrams & Intent Classifier
معالج اللغة العربية المتقدم: توحيد الحروف، تصحيح الأخطاء الإملائية (القاموسي والتقريبي)، الثنائيات المفهومية، وتصنيف النية
"""
import difflib
import re

# Arabic diacritics (tashkeel) and tatweel
_DIACRITICS_RE = re.compile(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]')
_NON_WORD_RE = re.compile(r'[^\w\u0621-\u064A0-9]+')

# Multi-word & single-word colloquial / typographical canonicalization map
_PHRASE_REPLACEMENTS = {
    'الوق ان': 'تسجيل الدخول',
    'اللوق ان': 'تسجيل الدخول',
    'تعليم اعالي': 'تعليم عالي',
    'التعليم الاعالي': 'التعليم العالي',
    'لتعليم الاعالي': 'للتعليم العالي',
    'الامين الاعام': 'الامين العام',
    'الامين العلم': 'الامين العام',
    'الاعتماد العالي': 'الاعتماد الاكاديمي',
    'الديل الوطني': 'السجل الوطني',
    'والديل الوطني': 'والسجل الوطني',
    'الدليل الوطني': 'السجل الوطني',
    'والدليل الوطني': 'والسجل الوطني',
    'ومن من': 'ومن يصدر',
    'من من': 'من يصدر',
    'ماهي': 'ما هي',
    'ماهو': 'ما هو',
    'وماهي': 'و ما هي',
    'وماهو': 'و ما هو',
    'واذا يرسل': 'و ماذا يرسل',
    'واو': 'او',
}

_RAW_TOKEN_REPLACEMENTS = {
    'تضلم': 'تظلم',
    'التضلم': 'التظلم',
    'تضلمات': 'تظلمات',
    'التضلمات': 'التظلمات',
    'تضلمت': 'تظلمت',
    'يتضلم': 'يتظلم',
    'مسول': 'مسؤول',
    'المسول': 'المسؤول',
    'مسولين': 'مسؤولين',
    'موضف': 'موظف',
    'الموضف': 'الموظف',
    'موضفي': 'موظفي',
    'موضفين': 'موظفين',
    'الموضفين': 'الموظفين',
    'اعظاء': 'اعضاء',
    'الاعظاء': 'الاعضاء',
    'الوائح': 'اللوائح',
    'اللوئح': 'اللوائح',
    'اللؤاىح': 'اللوائح',
    'اللواىح': 'اللوائح',
    'اللوايح': 'اللوائح',
    'لؤاىح': 'لوائح',
    'لوئح': 'لوائح',
    'لئحه': 'لائحه',
    'لاىحه': 'لائحه',
    'اللئحه': 'اللائحه',
    'موسسه': 'مؤسسه',
    'موسستي': 'مؤسستي',
    'موسسات': 'مؤسسات',
    'الاعالي': 'العالي',
    'اشح': 'اشرح',
    'اشرحلي': 'اشرح',
    'يصطره': 'يصدره',
    'يصطرها': 'يصدرها',
    'يصطر': 'يصدر',
    'والديل': 'والسجل',
    'الديل': 'السجل',
    'القييم': 'التقييم',
    'القيىم': 'التقييم',
    'تقيىم': 'تقييم',
    'تنذ': 'تنفذ',
    'تنفد': 'تنفذ',
    'مكونها': 'مكوناتها',
    'مكونتها': 'مكوناتها',
    'شاهدات': 'شهادات',
    'شاهده': 'شهاده',
    'افتتحاح': 'افتتاح',
    'افتتح': 'افتتاح',
    'توقيه': 'توقيع',
    'تواقيع': 'توقيع',
    'ختومات': 'ختم',
    'اختام': 'ختم',
    'الختومات': 'الختم',
    'اشعاره': 'شعار',
    'اشعاراتم': 'شعار',
    'اشعارهم': 'شعار',
    'لوقو': 'شعار',
    'لوغو': 'شعار',
    'بتن': 'زر',
    'نهاىي': 'نهائي',
    'الوثاىق': 'الوثائق',
    'صتطيع': 'استطيع',
    'اصتطيع': 'استطيع',
    'تصتطيع': 'تستطيع',
    'يصتطيع': 'يستطيع',
    'ملاحضه': 'ملاحظه',
    'انشئ': 'انشاء',
    'انشء': 'انشاء',
    'مقيم': 'محكم',
    'المقيم': 'المحكم',
    'مقيمين': 'محكمين',
    'المقيمين': 'المحكمين',
    'استرجاع': 'ارجاع',
    'استرداد': 'ارجاع',
    'وين': 'اين',
    'فين': 'اين',
    'ايش': 'ما',
    'وش': 'ما',
    'شو': 'ما',
    'ابي': 'اريد',
    'ابغي': 'اريد',
    'ابغا': 'اريد',
    'صحح': 'صحيح',
    'المستعد': 'المساعد',
    'واذكر': 'اذكر',
    'وعدد': 'عدد',
    'وصف': 'وصف',
    'وكيف': 'كيف',
    'ومتي': 'متي',
    'وكم': 'كم',
    'وماذا': 'ماذا',
    'واين': 'اين',
    'ومن': 'من',
}

_ARABIC_STOPWORDS = {
    'في', 'من', 'علي', 'الي', 'عن', 'ان', 'او', 'و', 'ثم', 'مع', 'هذا', 'هذه', 'هؤلاء',
    'ذلك', 'تلك', 'التي', 'الذي', 'الذين', 'هو', 'هي', 'هم', 'هن', 'انا', 'نحن', 'انت',
    'ما', 'هل', 'لا', 'لم', 'لن', 'قد', 'كل', 'بعض', 'اي', 'ايه', 'بين', 'حتي', 'عند',
    'منذ', 'حيث', 'لكن', 'بل', 'فقط', 'جدا', 'حول', 'بشان', 'اريد', 'ممكن', 'لو', 'سمحت',
    'رجاء', 'اخبرني', 'قلي', 'قل', 'لي', 'لنا', 'فيه', 'فيها', 'منه', 'منها',
    'بها', 'به', 'عليه', 'عليها', 'اليه', 'اليها', 'كان', 'يكون', 'تكون', 'تم', 'يتم',
    'شي', 'شيء', 'حاجه', 'ذا', 'هاذا', 'هاذه', 'واحد', 'منهم', 'اذا', 'اذ', 'كلان',
    'عدد', 'اذكر', 'اعطني', 'اشرح', 'وضح', 'بين', 'الي', 'عن', 'في',
}


def _unify_chars(s: str) -> str:
    return (
        s.replace('أ', 'ا')
         .replace('إ', 'ا')
         .replace('آ', 'ا')
         .replace('ٱ', 'ا')
         .replace('ة', 'ه')
         .replace('ى', 'ي')
         .replace('ؤ', 'و')
         .replace('ئ', 'ي')
    )


# Pre-unify all typo keys & values so lookups match AFTER _unify_chars() runs
_TOKEN_REPLACEMENTS = {_unify_chars(k): _unify_chars(v) for k, v in _RAW_TOKEN_REPLACEMENTS.items()}
_ARABIC_STOPWORDS = {_unify_chars(w) for w in _ARABIC_STOPWORDS}


def normalize_arabic(text: str) -> str:
    """Normalizes Arabic letters, strips diacritics & punctuation, and canonicalizes common typos."""
    if not text:
        return ''
    s = str(text).strip().lower()
    s = _DIACRITICS_RE.sub('', s)
    s = _unify_chars(s)
    # Replace punctuation/slashes/pipes with spaces BEFORE phrase matching
    s = _NON_WORD_RE.sub(' ', s)
    s = ' '.join(s.split())

    # Apply multi-word phrase canonicalizations
    for src, dst in _PHRASE_REPLACEMENTS.items():
        nsrc = _unify_chars(src)
        if nsrc in s:
            s = re.sub(r'(?:^|\s)' + re.escape(nsrc) + r'(?=\s|$)', ' ' + _unify_chars(dst) + ' ', s)
    s = ' '.join(s.split())

    tokens = []
    for tok in s.split():
        fixed = _TOKEN_REPLACEMENTS.get(tok, tok)
        fixed = _unify_chars(fixed)
        for sub in fixed.split():
            tokens.append(sub)
    return ' '.join(tokens)


def light_stem_arabic(token: str) -> str:
    """Safe lightweight Arabic stemmer preserving core 3+ char roots."""
    t = token
    if len(t) <= 3:
        return t
    # Strip definite article & conjunction prefixes
    for prefix in ('وال', 'بال', 'كال', 'فال', 'لل', 'ال'):
        if t.startswith(prefix) and len(t) - len(prefix) >= 3:
            t = t[len(prefix):]
            break
    else:
        for prefix in ('و', 'ف', 'ب', 'ل', 'ك'):
            if t.startswith(prefix) and len(t) - 1 >= 4:
                t = t[1:]
                break
    # Strip common plural / possessive / feminine suffixes
    for suffix in ('هما', 'هم', 'ها', 'كم', 'نا', 'ات', 'ون', 'ين', 'ان', 'يه', 'ه', 'ي'):
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            t = t[:-len(suffix)]
            break
    return t


def tokenize_arabic(text: str) -> tuple[list[str], set[str]]:
    """Returns (ordered_meaningful_tokens, expanded_stem_set) from normalized Arabic text."""
    norm = normalize_arabic(text)
    tokens = [t for t in norm.split() if len(t) >= 2 and t not in _ARABIC_STOPWORDS]
    stems = set()
    for t in tokens:
        stems.add(t)
        stems.add(light_stem_arabic(t))
    return tokens, stems


def extract_bigrams(tokens: list[str]) -> set[str]:
    """Extracts both raw and stemmed meaningful bigrams for high-precision concept matching."""
    bigrams = set()
    for i in range(len(tokens) - 1):
        a, b = tokens[i], tokens[i + 1]
        bigrams.add(f'{a} {b}')
        bigrams.add(f'{light_stem_arabic(a)} {light_stem_arabic(b)}')
    return bigrams


def recover_fuzzy_tokens(tokens: list[str], vocab_stems: list[str]) -> list[str]:
    """
    Character-level fuzzy typo recovery against known KB vocabulary stems.
    Recovers unseen Arabic typos (e.g. 'الاعمتاد' -> 'اعتماد', 'المكليف' -> 'مكلف').
    """
    if not tokens or not vocab_stems:
        return tokens
    vocab_set = set(vocab_stems)
    recovered = []
    for tok in tokens:
        stem = light_stem_arabic(tok)
        if tok in vocab_set or stem in vocab_set or len(stem) < 4:
            recovered.append(tok)
            continue
        # Only search candidates of similar length for speed & precision
        candidates = [v for v in vocab_stems if abs(len(v) - len(stem)) <= 2]
        matches = difflib.get_close_matches(stem, candidates, n=1, cutoff=0.80)
        if matches:
            recovered.append(matches[0])
        else:
            recovered.append(tok)
    return recovered


def detect_intent(raw_text: str) -> str:
    """
    High-precision Arabic intent detector distinguishing live personal DB queries
    from encyclopedia, structure, classification, routing, and workflow queries.
    """
    norm = normalize_arabic(raw_text)
    tokens = norm.split()

    # 1. Pure greeting / thanks
    greetings = {'مرحبا', 'اهلا', 'السلام', 'هلا', 'صباح', 'مساء', 'شكرا', 'يعطيك', 'تسلم', 'مشكور', 'hello', 'hi'}
    if len(tokens) <= 4 and any(t in greetings for t in tokens):
        return 'GREETING'

    # 2. Live DB queries: My personal tasks / pending items / actionable next step
    if any(phrase in norm for phrase in (
        'مهامي', 'طلباتي', 'اين وصل طلبي', 'حاله طلبي', 'معلق عندي', 'مهام معلقه',
        'ماذا علي', 'ما علي فعله', 'ماذا افعل الان', 'ما هي خطوتي', 'خطوتي القادمه',
        'طلباتي الحاليه', 'احصايياتي', 'ملفاتي المعلقه', 'ملفاتي الحاليه',
    )):
        return 'LIVE_MY_TASKS'

    # 3. Live DB queries: My personal role & permissions (STRICTLY first-person!)
    if any(phrase in norm for phrase in (
        'ما هو دوري', 'ما دوري', 'ما هي صلاحياتي', 'صلاحياتي الحاليه', 'ماذا استطيع ان افعل',
        'ما صلاحيات حسابي', 'ما مهامي بدوري', 'دوري الحالي',
    )):
        return 'LIVE_MY_ROLE'

    # 4. Live DB queries: Current Fees & Cost schedules
    if any(phrase in norm for phrase in (
        'كم رسوم', 'ما هي رسوم', 'قيمه الرسوم', 'لايحه الرسوم الحاليه', 'لوايح الرسوم الحاليه',
        'تكلفه التظلم', 'رسوم التظلم الحاليه', 'رسوم الاعتماد الحاليه', 'كم سعر', 'كم المبلغ',
        'كم لوايح الرسوم',
    )):
        return 'LIVE_FEES'

    # 5. Live DB queries: Active Standard Versions & Sectoral Indicators (must NOT trigger on bylaw adoption or comparison)
    if (
        not any(ex in norm for ex in ('قارن', 'الفرق', 'مراحل دوره', 'اعتماد لايحه'))
        and any(phrase in norm for phrase in (
            'كم عدد المعايير', 'كم عدد الموشرات', 'المعايير المفعله', 'المعايير النشطه',
            'اصدارات المعايير الحاليه', 'اصدارات المعايير المعتمده', 'كم معيار',
            'عدد المعايير والرسوم', 'المعايير الطبيه المفعله', 'المعايير الهندسيه المفعله',
            'المعايير الانسانيه المفعله', 'المعايير القطاعيه المفعله', 'الموشرات الجوهريه',
        ))
    ):
        return 'LIVE_STANDARDS'

    # 5.5. Comparative questions ("قارن بين ..." / "ما الفرق بين ...")
    if any(phrase in norm for phrase in (
        'قارن بين', 'قارن', 'مقارنه بين', 'ما الفرق بين', 'الفرق بين',
        'ما الفارق بين', 'الفارق بين', 'تفرق بين', 'الاختلاف بين', 'ما الاختلاف بين', 'مقابل',
    )):
        return 'COMPARE'

    # 6. Types / classification questions ("ما هي أنواع ...")
    if any(phrase in norm for phrase in (
        'انواع اللوايح', 'انواع خطط', 'انواع الزيارات', 'انواع الاعتماد', 'انواع التراخيص',
        'ما هي انواع', 'اذكر انواع', 'عدد انواع', 'كم نوع',
    )):
        return 'TYPES_CLASSIFICATION'

    # 7. Files & reports routing questions
    if any(phrase in norm for phrase in (
        'الملفات', 'التقارير التي تصل', 'ماذا يستلم', 'ما هو الذي يستلمه', 'الذي يستلمه',
        'ماذا يرسل', 'الي من يرسل',
    )):
        return 'FILES_ROUTING'

    # 8. Staff & organizational structure questions
    if any(phrase in norm for phrase in (
        'موظفي', 'هيكل', 'قيادات', 'ادارات', 'وصف دور كل موظف', 'وصف عمل كل',
    )):
        return 'LIST_STAFF'

    # 9. Next stage / workflow progression questions
    if any(phrase in norm for phrase in (
        'المرحله التاليه', 'المرحله التي تلي', 'ماذا بعد', 'ما الذي يلي', 'الخطوه التاليه',
        'بعد ذلك', 'اين يذهب', 'بعد توقيع', 'بعد رفع', 'بعد موافقه', 'بعد استلام',
        'ما هو الذي يحصل بعد', 'ماذا يحصل بعد', 'بعد التحسين',
    )):
        return 'NEXT_STAGE'

    # 10. Who has permission / authority questions
    if any(phrase in norm for phrase in (
        'من المسوول', 'من له صلاحيه', 'من يحق له', 'من يملك صلاحيه', 'من يوقع', 'من يصدر',
        'من يشكل', 'من يعين', 'من يعتمد', 'من يرفع', 'من يوافق', 'هل يحق', 'هل يستطيع', 'صلاحيه من',
    )):
        return 'WHO_CAN'

    # 11. Where / navigation location questions
    if any(phrase in norm for phrase in (
        'اين اجد', 'اين يوجد', 'اين تقع', 'اين مكان', 'كيف اصل', 'مكان قسم', 'رابط صفحه',
        'اين صفحه', 'اين قسم', 'اين خزينه', 'اين سجل', 'اين لوحه',
    )):
        return 'WHERE_IS'

    # 12. How-to / procedural / steps questions
    if any(phrase in norm for phrase in (
        'كيف انشاء', 'كيف اقدم', 'كيف ارفع', 'كيف اضيف', 'كيف اغير', 'كيف اعدل',
        'كيف اعين', 'كيف اسجل', 'كيف اصدر', 'كيف اوقع', 'كيف ارسم', 'كيف يتم',
        'كيف يكلف', 'كيف تمر', 'كيف تنفذ', 'كيف تسلم', 'كيفيه', 'طريقه', 'خطوات', 'مراحل',
    )):
        return 'HOW_TO'

    return 'GENERAL_INFO'
