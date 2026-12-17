"""
Idempotent Seeder & Entity-Scope + Academic-Sector Resolver for the 7 Opening & Licensing
Readiness Standards:
  - 36 Unified Baseline Indicators (21 Core + 3 Bachelor + 3 Postgrad + 4 Dept + 5 College)
  - 13 Sector-Specific Indicators (5 Medical/Health + 4 Engineering/Tech + 4 Humanities/Admin/Education)
"""
from apps.institutions.models import (
    OpeningReadinessIndicator,
    OpeningReadinessStandard,
    OpeningRequest,
)
from apps.standards.models import AcademicSector

CORE_STANDARDS = [
    ('OPEN-STD-1', 'المعيار 1: المبررات، الجدوى، والرسالة والأهداف', 1),
    ('OPEN-STD-2', 'المعيار 2: الحوكمة، الهيكل التنظيمي، والقيادة الأكاديمية', 2),
    ('OPEN-STD-3', 'المعيار 3: المنهج، الخطة الدراسية، وتوصيف المقررات (NQF / NARS)', 3),
    ('OPEN-STD-4', 'المعيار 4: الكادر الأكاديمي والفني المتفرغ والطاقة الاستيعابية', 4),
    ('OPEN-STD-5', 'المعيار 5: البنية التحتية، القاعات، المعامل، والأمن والسلامة', 5),
    ('OPEN-STD-6', 'المعيار 6: المكتبة ومصادر التعلم وقواعد البيانات العلمية', 6),
    ('OPEN-STD-7', 'المعيار 7: الموازنة التقديرية والاستدامة المالية', 7),
]

Scope = OpeningReadinessIndicator.EntityScope

INDICATORS_SPEC = [
    # --- 21 Core Baseline Indicators (1.1 .. 7.2) ---
    ('OPEN-STD-1', '1.1', 'وجود قرار رسمي معتمد من مجلس الجامعة بإنشاء الكلية أو القسم أو البرنامج.', Scope.ALL_CORE, 1),
    ('OPEN-STD-1', '1.2', 'تقديم دراسة جدوى علمية ومجتمعية تثبت حاجة سوق العمل للتخصص وعدم تكراره غير المبرر.', Scope.ALL_CORE, 2),
    ('OPEN-STD-1', '1.3', 'وضوح الرؤية والرسالة والأهداف للكلية أو البرنامج وانسجامها مع رسالة الجامعة واستراتيجية التعليم العالي.', Scope.ALL_CORE, 3),

    ('OPEN-STD-2', '2.1', 'وجود هيكل تنظيمي واضح للكلية أو القسم يحدد الصلاحيات والمسؤوليات الإدارية والأكاديمية.', Scope.ALL_CORE, 1),
    ('OPEN-STD-2', '2.2', 'تعيين قيادة أكاديمية متفرغة ومؤهلة (عميد للكلية أو رئيس للقسم) يحمل درجة الدكتوراه في التخصص وبخبرة أكاديمية مناسبة.', Scope.ALL_CORE, 2),
    ('OPEN-STD-2', '2.3', 'توفر لوائح داخلية منظمة للقبول والتسجيل، الدراسة والامتحانات، والإرشاد الأكاديمي.', Scope.ALL_CORE, 3),

    ('OPEN-STD-3', '3.1', 'إعداد وثيقة توصيف البرنامج متوافقة مع الإطار الوطني للمؤهلات (NQF) والمعايير المرجعية الوطنية (NARS).', Scope.ALL_CORE, 1),
    ('OPEN-STD-3', '3.2', 'اكتمال الخطة الدراسية وتوزيع الساعات المعتمدة (متطلبات الجامعة، الكلية، التخصص الإجبارية والاختيارية).', Scope.ALL_CORE, 2),
    ('OPEN-STD-3', '3.3', 'توفر توصيف تفصيلي (Course Specifications) لجميع مقررات المستوى الأول والثاني بنسبة 100%، ومخطط عام لبقية المستويات.', Scope.ALL_CORE, 3),
    ('OPEN-STD-3', '3.4', 'تحديد استراتيجيات التدريس والتعلم وأساليب تقويم الطلاب بما يتناسب مع مخرجات التعلم المستهدفة (ILOs).', Scope.ALL_CORE, 4),

    ('OPEN-STD-4', '4.1', 'توفر الحد الأدنى من أعضاء هيئة التدريس المتفرغين (حملة الدكتوراه) في التخصص الدقيق قبل بدء الدراسة (لا يقل عن 3 إلى 5 متفرغين ويزداد في الكليات الطبية والهندسية).', Scope.ALL_CORE, 1),
    ('OPEN-STD-4', '4.2', 'وجود عقود عمل رسمية ومعتمدة للكادر الأكاديمي والفني (معيدين، فنيي مختبرات) تثبت تفرغهم للعمل بالجامعة.', Scope.ALL_CORE, 2),
    ('OPEN-STD-4', '4.3', 'تناسب نسبة أعضاء هيئة التدريس إلى الطاقة الاستيعابية المقترحة للطلبة وفق المعايير المعتمدة لكل تخصص.', Scope.ALL_CORE, 3),

    ('OPEN-STD-5', '5.1', 'توفر قاعات دراسية كافية ومجهزة بوسائل العرض الحديثة والتهوية والإضاءة ومطابقة لمعايير المساحة لكل طالب.', Scope.ALL_CORE, 1),
    ('OPEN-STD-5', '5.2', 'تجهيز المختبرات والمعامل والورش التخصصية بالأجهزة والأدوات والمواد التشغيلية للمستويين الأول والثاني على الأقل، مع خطة زمنية للمستويات المتقدمة.', Scope.ALL_CORE, 2),
    ('OPEN-STD-5', '5.3', 'توفر معامل حاسوب مجهزة بالبرمجيات التخصصية والإنترنت، وتوفر العيادات أو المستشفيات التعليمية (في الكليات الطبية والصحية).', Scope.ALL_CORE, 3),
    ('OPEN-STD-5', '5.4', 'استيفاء اشتراطات الأمن والسلامة المهنية في المباني والمعامل والمخازن الكيميائية.', Scope.ALL_CORE, 4),

    ('OPEN-STD-6', '6.1', 'توفر مكتبة مركزية أو فرعية تحتوي على مراجع وكتب حديثة (ورقية وإلكترونية) تغطي كافة مقررات البرنامج بالعربية والإنجليزية.', Scope.ALL_CORE, 1),
    ('OPEN-STD-6', '6.2', 'الاشتراك في قواعد بيانات علمية رقمية وتوفير قاعات مطالعة تتناسب مع أعداد الطلبة المتوقعة.', Scope.ALL_CORE, 2),

    ('OPEN-STD-7', '7.1', 'وجود موازنة تقديرية معتمدة ومخصصة للبرنامج أو الكلية للسنوات الأربع/الخمس الأولى تغطي رواتب الكادر والصيانة وتطوير المعامل.', Scope.ALL_CORE, 1),
    ('OPEN-STD-7', '7.2', 'ضمان الاستدامة المالية وعدم الاعتماد الكلي على رسوم الطلاب في السنة الأولى لتغطية التجهيزات الأساسية.', Scope.ALL_CORE, 2),

    # --- 3 Additional Program-Specific Indicators ---
    ('OPEN-STD-3', 'PROG-1', 'مصفوفة اتساق مخرجات التعلم المستهدفة (ILOs) للبرنامج مع المعايير المرجعية الوطنية (NARS).', Scope.BACHELOR_PROGRAM, 10),
    ('OPEN-STD-5', 'PROG-2', 'خطة التدريب الميداني أو السريري (التدريب الصيفي / الامتياز) واتفاقيات المستشفيات أو المصانع المستضيفة.', Scope.BACHELOR_PROGRAM, 10),
    ('OPEN-STD-1', 'PROG-3', 'إثبات عدم الازدواجية الأكاديمية للبرنامج مع برامج قائمة في نفس الكلية.', Scope.BACHELOR_PROGRAM, 10),

    # --- 3 Additional Postgraduate-Specific Indicators ---
    ('OPEN-STD-1', 'PG-1', 'حصول برنامج البكالوريوس المناظر على الاعتماد الأكاديمي أو مرور دفعتين على تخرجه على الأقل.', Scope.POSTGRAD_PROGRAM, 20),
    ('OPEN-STD-4', 'PG-2', 'توفر كادر أكاديمي متفرغ برتبة أستاذ (Professor) وأستاذ مشارك (Associate Professor) للإشراف على الرسائل العلمية.', Scope.POSTGRAD_PROGRAM, 20),
    ('OPEN-STD-6', 'PG-3', 'توفر مختبرات بحثية متقدمة وقواعد بيانات بحثية عالمية ومجلة علمية محكمة.', Scope.POSTGRAD_PROGRAM, 20),

    # --- 4 Additional Department-Specific Indicators ---
    ('OPEN-STD-2', 'DEPT-1', 'تعيين رئيس قسم متفرغ يحمل درجة الدكتوراه في التخصص الدقيق.', Scope.DEPARTMENT, 30),
    ('OPEN-STD-2', 'DEPT-2', 'تشكيل مجلس القسم ولجانه الفرعية (لجنة المناهج، لجنة الجودة، لجنة المعامل).', Scope.DEPARTMENT, 31),
    ('OPEN-STD-4', 'DEPT-3', 'توفر الحد الأدنى للكادر التأسيسي للقسم (لا يقل عن 4 إلى 5 أعضاء هيئة تدريس متفرغين من حملة الدكتوراه لتغطية مجالات القسم).', Scope.DEPARTMENT, 30),
    ('OPEN-STD-5', 'DEPT-4', 'تخصيص جناح إداري ومكاتب لأعضاء هيئة التدريس بالقسم ومخازن للمواد المختبرية.', Scope.DEPARTMENT, 30),

    # --- 5 Additional College-Specific Sovereign Indicators ---
    ('OPEN-STD-2', 'COL-1', 'القيادة والحوكمة: تعيين عميد للكلية ونواب للعميد (الشؤون الأكاديمية وشؤون الطلاب) وأمين عام للكلية وتشكيل مجلس الكلية.', Scope.COLLEGE, 40),
    ('OPEN-STD-2', 'COL-2', 'وحدة ضمان الجودة: إنشاء وحدة لضمان الجودة والتطوير الأكاديمي داخل الكلية وتعيين مدير لها.', Scope.COLLEGE, 41),
    ('OPEN-STD-5', 'COL-3', 'البنية التحتية المستقلة: مبنى متكامل للكلية، مدرجات كبرى، مكتبة فرعية، مرافق خدمية وصحية، وأنظمة إطفاء وسلامة معتمدة من الدفاع المدني.', Scope.COLLEGE, 40),
    ('OPEN-STD-3', 'COL-4', 'تعدد الأقسام والبرامج: وجود خطة واضحة لافتتاح قسمين أو برنامجين أكاديميين على الأقل في آن واحد أو وفق جدول زمني ملزم.', Scope.COLLEGE, 40),
    ('OPEN-STD-7', 'COL-5', 'الملاءة المالية المستقلة: وجود حساب وموازنة تشغيلية واستثمارية مستقلة للكلية تغطي تجهيزات 4 سنوات دراسية كاملة.', Scope.COLLEGE, 40),
]

# --- 13 Sector-Specific Opening Readiness Indicators (Medical / Engineering / Humanities) ---
SECTOR_INDICATORS_SPEC = [
    # 1. Medical & Health Sciences Sector (5 specialized indicators)
    (
        'OPEN-STD-5', 'MED-OPEN-1',
        'توفر مستشفى تعليمي تابع للجامعة أو اتفاقية تدريب سريري رسمية وموثقة مع مستشفى معتمد بسعة سريرية تتناسب مع الطاقة الاستيعابية.',
        Scope.ALL_CORE, AcademicSector.MEDICAL_HEALTH, 50,
        'ملكية المستشفى التعليمي أو اتفاقية التدريب السريري المعتمدة من وزارة الصحة والسعة السريرية المخصصة.'
    ),
    (
        'OPEN-STD-5', 'MED-OPEN-2',
        'تجهيز معامل العلوم الطبية الأساسية (التشريح، الأنسجة، الفسيولوجيا، الكيمياء الحيوية، الأحياء الدقيقة) ومعمل المهارات والمحاكاة السريرية (Skills Lab).',
        Scope.ALL_CORE, AcademicSector.MEDICAL_HEALTH, 51,
        'كشوفات جرد أجهزة ومجسمات معامل التشريح والمحاكاة السريرية وفواتير التوريد ومحاضر المعاينة.'
    ),
    (
        'OPEN-STD-4', 'MED-OPEN-3',
        'توفر الكادر الأكاديمي والسريري المتفرغ (أطباء استشاريون واختصاصيون وحملة الدكتوراه في العلوم الأساسية والسريرية) وفق النسب المعتمدة من المجلس الطبي والوزارة.',
        Scope.ALL_CORE, AcademicSector.MEDICAL_HEALTH, 50,
        'كشوفات الكادر الطبي المتفرغ، تراخيص مزاولة المهنة من المجلس الطبي الأعلى، وعقود التفرغ.'
    ),
    (
        'OPEN-STD-5', 'MED-OPEN-4',
        'استيفاء معايير السلامة الحيوية (Biosafety) والتخلص الآمن من النفايات الطبية والكيماوية والتهوية المعملية وأنظمة التعقيم.',
        Scope.ALL_CORE, AcademicSector.MEDICAL_HEALTH, 52,
        'شهادة السلامة الحيوية، عقود التخلص من النفايات الطبية، وتجهيزات خزانات الأمان الحيوي.'
    ),
    (
        'OPEN-STD-3', 'MED-OPEN-5',
        'تضمين خطة التدريب السريري وسنة الامتياز (Internship / Clinical Rotations) وسجل المهارات السريرية (Logbook) ونظام التقييم الإكلينيكي (OSCE/OSPE).',
        Scope.ALL_CORE, AcademicSector.MEDICAL_HEALTH, 50,
        'دليل التدريب السريري وسنة الامتياز، نماذج سجل المهارات (Logbook)، ولائحة اختبارات OSCE.'
    ),

    # 2. Engineering & Technology Sector (4 specialized indicators)
    (
        'OPEN-STD-5', 'ENG-OPEN-1',
        'تجهيز الورش الهندسية والمختبرات التخصصية ومعامل الحاسوب والبرمجيات الهندسية المرخصة (CAD/Simulation) بما يغطي مساقات التخصص.',
        Scope.ALL_CORE, AcademicSector.ENGINEERING_TECH, 60,
        'كشوفات الأجهزة الهندسية والورش، تراخيص البرمجيات التخصصية، ومخططات توزيع المعامل.'
    ),
    (
        'OPEN-STD-4', 'ENG-OPEN-2',
        'توفر مهندسي معامل وفنيي ورش متفرغين ومؤهلين لتشغيل وصيانة الأجهزة الهندسية والإشراف على السلامة أثناء التطبيق العملي.',
        Scope.ALL_CORE, AcademicSector.ENGINEERING_TECH, 60,
        'عقود توظيف مهندسي وفنيي المعامل، مؤهلاتهم، وجداول الإشراف المخبري.'
    ),
    (
        'OPEN-STD-5', 'ENG-OPEN-3',
        'تطبيق اشتراطات السلامة المهنية والصناعية ومعايرة الأجهزة القياسية في الورش والمعامل الكهربائية والميكانيكية والكيميائية.',
        Scope.ALL_CORE, AcademicSector.ENGINEERING_TECH, 61,
        'دليل السلامة المهنية بالورش، شهادات معايرة الأجهزة، وتجهيزات الإطفاء والإسعاف الأولي.'
    ),
    (
        'OPEN-STD-3', 'ENG-OPEN-4',
        'تضمين الخطة الدراسية لمقررات العلوم الأساسية والرياضيات والتصميم الهندسي ومشروع التخرج (Capstone Design) والتدريب الميداني الهندسي وفق NARS الهندسي.',
        Scope.ALL_CORE, AcademicSector.ENGINEERING_TECH, 60,
        'مصفوفة الساعات المعتمدة للعلوم الأساسية والتصميم الهندسي، لائحة مشروع التخرج، واتفاقيات التدريب.'
    ),

    # 3. Humanities, Education, Administration & Sharia/Law Sector (4 specialized indicators)
    (
        'OPEN-STD-6', 'HUM-OPEN-1',
        'توفر مكتبة تخصصية غنية بالمراجع العربية والأجنبية والدوريات المحكمة وقواعد البيانات التربوية أو القانونية أو الإدارية الحديثة.',
        Scope.ALL_CORE, AcademicSector.HUMANITIES_ADMIN, 70,
        'فهرس المقتنيات الورقية والرقمية التخصصية واشتراكات قواعد البيانات العربية والعالمية.'
    ),
    (
        'OPEN-STD-5', 'HUM-OPEN-2',
        'توفر مرافق التطبيق العملي المناسبة للتخصص (معامل لغات، اتفاقيات مدارس للتربية العملية، محكمة صورية للقانون، أو معامل محاسبة وإحصاء للإدارة).',
        Scope.ALL_CORE, AcademicSector.HUMANITIES_ADMIN, 70,
        'اتفاقيات المدارس والمؤسسات للتدريب الميداني أو كشوفات معامل اللغات/المحاكاة الإدارية والقانونية.'
    ),
    (
        'OPEN-STD-3', 'HUM-OPEN-3',
        'مواءمة مخرجات التعلم ومواصفات الخريج مع المعايير المرجعية الوطنية (NARS الإنساني/الإداري/التربوي) واحتياجات سوق العمل المحلي والإقليمي.',
        Scope.ALL_CORE, AcademicSector.HUMANITIES_ADMIN, 70,
        'وثيقة مواصفات الخريج ومصفوفة المواءمة مع NARS واستطلاعات أرباب العمل والمستفيدين.'
    ),
    (
        'OPEN-STD-1', 'HUM-OPEN-4',
        'وجود خطة واضحة لتنمية مهارات البحث النوعي والكمي والتفكير النقدي وخدمة المجتمع والتوجيه المهني والتربوي للطلبة.',
        Scope.ALL_CORE, AcademicSector.HUMANITIES_ADMIN, 70,
        'خطة البحث العلمي وخدمة المجتمع للكلية/القسم وبرامج الأنشطة والتطبيق الميداني.'
    ),
]


def ensure_opening_standards_seeded():
    """Idempotently seeds all 7 Opening Readiness Standards, 36 Baseline Indicators, and 13 Sector-Specific Indicators."""
    std_map = {}
    for code, title, order in CORE_STANDARDS:
        obj, _ = OpeningReadinessStandard.objects.get_or_create(
            code=code,
            defaults={'title': title, 'order': order, 'is_active': True},
        )
        std_map[code] = obj

    for std_code, ind_code, ind_title, scope, order in INDICATORS_SPEC:
        OpeningReadinessIndicator.objects.get_or_create(
            code=ind_code,
            defaults={
                'standard': std_map[std_code],
                'title': ind_title,
                'entity_scope': scope,
                'academic_sector': AcademicSector.GENERAL,
                'is_mandatory': True,
                'is_active': True,
                'order': order,
            },
        )

    for std_code, ind_code, ind_title, scope, sector, order, evidences in SECTOR_INDICATORS_SPEC:
        OpeningReadinessIndicator.objects.get_or_create(
            code=ind_code,
            defaults={
                'standard': std_map[std_code],
                'title': ind_title,
                'entity_scope': scope,
                'academic_sector': sector,
                'suggested_evidences': evidences,
                'is_mandatory': True,
                'is_active': True,
                'order': order,
            },
        )


def get_indicators_for_entity_type(entity_type, academic_sector=None):
    """
    Returns the exact tailored queryset of active OpeningReadinessIndicators for the given
    (entity_type, academic_sector):
      - Base scopes: ALL_CORE + entity-specific scope (BACHELOR_PROGRAM / POSTGRAD_PROGRAM / DEPARTMENT / COLLEGE)
      - Sector filter:
          * When academic_sector is None or GENERAL -> returns GENERAL baseline indicators (100% backward compatible).
          * When academic_sector is MEDICAL_HEALTH / ENGINEERING_TECH / HUMANITIES_ADMIN -> returns GENERAL + that sector's indicators!
    """
    ensure_opening_standards_seeded()
    scopes = [Scope.ALL_CORE]
    if entity_type == OpeningRequest.EntityType.BACHELOR_PROGRAM:
        scopes.append(Scope.BACHELOR_PROGRAM)
    elif entity_type == OpeningRequest.EntityType.POSTGRAD_PROGRAM:
        scopes.extend([Scope.BACHELOR_PROGRAM, Scope.POSTGRAD_PROGRAM])
    elif entity_type == OpeningRequest.EntityType.DEPARTMENT:
        scopes.append(Scope.DEPARTMENT)
    elif entity_type == OpeningRequest.EntityType.COLLEGE:
        scopes.append(Scope.COLLEGE)

    allowed_sectors = [AcademicSector.GENERAL]
    if academic_sector and academic_sector != AcademicSector.GENERAL:
        allowed_sectors.append(academic_sector)

    qs = OpeningReadinessIndicator.objects.select_related('standard').filter(
        is_active=True,
        standard__is_active=True,
        entity_scope__in=scopes,
        academic_sector__in=allowed_sectors,
    ).order_by('standard__order', 'order', 'code')

    # For single program opening inside an existing college, lighten full-college org structure (2.1)
    if entity_type in [OpeningRequest.EntityType.BACHELOR_PROGRAM, OpeningRequest.EntityType.POSTGRAD_PROGRAM]:
        qs = qs.exclude(code='2.1')
    return qs
