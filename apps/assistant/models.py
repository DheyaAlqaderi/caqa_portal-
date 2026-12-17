"""
CAQA Smart Assistant — Models
نماذج قاعدة المعرفة الشاملة وسجل محادثات المساعد الذكي
"""
from django.conf import settings
from django.db import models


class KnowledgeArticle(models.Model):
    """
    Structured Arabic knowledge-base entry covering Yemeni Higher Education,
    CAQA regulations, all 8 portal workflows, all 26 roles/permissions,
    how-to guides, and direct smart navigation links.
    """

    class KnowledgeCategory(models.TextChoices):
        HIGHER_ED_YEMEN = 'HIGHER_ED_YEMEN', 'التعليم العالي والتشريعات في اليمن'
        CAQA_COUNCIL = 'CAQA_COUNCIL', 'مجلس الاعتماد الأكاديمي وضمان الجودة (CAQA)'
        WORKFLOW_CYCLE = 'WORKFLOW_CYCLE', 'دورات ومسارات العمل في النظام'
        ROLES_PERMISSIONS = 'ROLES_PERMISSIONS', 'الأدوار والصلاحيات والمسؤوليات'
        HOW_TO_GUIDE = 'HOW_TO_GUIDE', 'أدلة الإجراءات (كيف أنشئ / كيف أنفذ)'
        NAVIGATION_PLACES = 'NAVIGATION_PLACES', 'خريطة النظام وأماكن الوصول'
        STANDARDS_INDICATORS = 'STANDARDS_INDICATORS', 'المعايير والمؤشرات والأدلة الإرشادية'
        FINANCE_FEES = 'FINANCE_FEES', 'الشؤون المالية والرسوم والاسترداد'
        GOVERNANCE_LAWS = 'GOVERNANCE_LAWS', 'الحوكمة واللوائح والقرارات والتراخيص'
        FAQ = 'FAQ', 'أسئلة شائعة ومتنوعة'

    slug = models.SlugField(
        max_length=100,
        unique=True,
        db_index=True,
        verbose_name='المعرّف المرجعي للموضوع',
    )
    category = models.CharField(
        max_length=35,
        choices=KnowledgeCategory.choices,
        default=KnowledgeCategory.WORKFLOW_CYCLE,
        db_index=True,
        verbose_name='التصنيف المعرفي',
    )
    title = models.CharField(
        max_length=255,
        verbose_name='عنوان الموضوع المعرفي',
    )
    summary = models.TextField(
        verbose_name='الإجابة المختصرة والمباشرة',
    )
    content = models.TextField(
        verbose_name='التفاصيل الكاملة والخطوات والمراحل',
    )
    keywords = models.TextField(
        blank=True,
        verbose_name='الكلمات المفتاحية والمرادفات (مفصولة بفاصلة)',
        help_text='تُستخدم لتعزيز دقة البحث العربي وفهم الصياغات المختلفة والأخطاء الإملائية الشائعة.',
    )
    sample_questions = models.JSONField(
        default=list,
        blank=True,
        verbose_name='أسئلة نموذجية يجيب عنها هذا الموضوع',
    )
    action_links = models.JSONField(
        default=list,
        blank=True,
        verbose_name='روابط التنقل المباشر المرتبطة (Deep Links)',
        help_text='قائمة عناصر بصيغة {"label": "...", "url": "...", "roles": [...]}',
    )
    target_roles = models.JSONField(
        default=list,
        blank=True,
        verbose_name='الأدوار المستهدفة (فارغ = كافة الأدوار)',
    )
    priority = models.PositiveSmallIntegerField(
        default=50,
        verbose_name='أولوية الظهور والترجيح (1–100)',
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='مفعّل في المساعد الذكي',
    )
    is_builtin = models.BooleanField(
        default=True,
        verbose_name='مقال أساسي مدمج بالنظام',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_knowledge_articles',
        verbose_name='آخر محدّث',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'مقال معرفي للمساعد الذكي'
        verbose_name_plural = 'قاعدة معرفة المساعد الذكي'
        ordering = ['-priority', 'category', 'title']

    def __str__(self):
        return f"[{self.get_category_display()}] {self.title}"


class AssistantConversation(models.Model):
    """Per-user private conversation session with the CAQA Smart Assistant."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='assistant_conversations',
        verbose_name='المستخدم',
    )
    title = models.CharField(
        max_length=200,
        default='محادثة مع المساعد الذكي',
        verbose_name='عنوان المحادثة',
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='جلسة نشطة',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'محادثة المساعد الذكي'
        verbose_name_plural = 'محادثات المساعد الذكي'
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.user.username} — {self.title}"


class AssistantMessage(models.Model):
    """Individual question or answer exchanged inside an AssistantConversation."""

    class SenderType(models.TextChoices):
        USER = 'USER', 'سؤال المستخدم'
        ASSISTANT = 'ASSISTANT', 'إجابة المساعد الذكي'

    conversation = models.ForeignKey(
        AssistantConversation,
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name='المحادثة',
    )
    sender = models.CharField(
        max_length=15,
        choices=SenderType.choices,
        db_index=True,
        verbose_name='المرسل',
    )
    content = models.TextField(
        verbose_name='نص الرسالة',
    )
    detected_intent = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='النية المكتشفة للسؤال',
    )
    matched_articles = models.ManyToManyField(
        KnowledgeArticle,
        blank=True,
        related_name='cited_in_messages',
        verbose_name='المقالات المعرفية المرجعية',
    )
    suggested_links = models.JSONField(
        default=list,
        blank=True,
        verbose_name='روابط الإجراء المقترحة في الإجابة',
    )
    confidence_score = models.FloatField(
        default=0.0,
        verbose_name='درجة الثقة في المطابقة',
    )
    was_helpful = models.BooleanField(
        null=True,
        blank=True,
        verbose_name='تقييم المستخدم للإجابة (مفيدة؟)',
    )
    gap_resolved = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='تمت معالجة فجوة المعرفة؟',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'رسالة المساعد الذكي'
        verbose_name_plural = 'رسائل المساعد الذكي'
        ordering = ['created_at', 'pk']

    def __str__(self):
        return f"[{self.get_sender_display()}] {self.content[:60]}"


class AssistantRuntimeSettings(models.Model):
    """
    Singleton runtime settings for CAQA Smart Assistant (100% Local — Zero External Cloud Dependency).
    Optionally integrates with a strictly local / private-LAN Ollama server for Grounded Local RAG.
    """
    ollama_enabled = models.BooleanField(
        default=False,
        verbose_name='تفعيل الصياغة اللغوية المحلية عبر Ollama (داخل الشبكة فقط)',
    )
    ollama_base_url = models.CharField(
        max_length=255,
        default='http://127.0.0.1:11434',
        verbose_name='عنوان خادم Ollama المحلي (Loopback / LAN فقط)',
    )
    ollama_model = models.CharField(
        max_length=120,
        default='qwen2.5:7b',
        verbose_name='اسم النموذج المحلي المثبت على Ollama',
    )
    ollama_timeout_seconds = models.PositiveSmallIntegerField(
        default=8,
        verbose_name='المهلة القصوى للاستجابة قبل الرجوع التلقائي للمحرك المحلي (ثانية)',
    )
    ollama_use_grounded_rag = models.BooleanField(
        default=True,
        verbose_name='تقييد النموذج المحلي حرفياً بمصادر الموسوعة والبيانات الحية (منع الهلوسة)',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_assistant_settings',
        verbose_name='آخر تحديث بواسطة',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'إعدادات محرك المساعد الذكي المحلي'
        verbose_name_plural = 'إعدادات محرك المساعد الذكي المحلي'

    def __str__(self):
        mode = f"هجين محلي ({self.ollama_model})" if self.ollama_enabled else "محلي 100% (الموسوعة الذكية)"
        return f"إعدادات المساعد الذكي — {mode}"

    @classmethod
    def get_solo(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj
