from django.db import models
from django.conf import settings
from apps.standards.models import AccreditationTrackType, StandardIndicator, RubricEvaluationLevel

class StageChoices(models.IntegerChoices):
    STAGE_1 = 1, 'المرحلة 1: التهيئة والدراسة الذاتية ورفع الشواهد'
    STAGE_2 = 2, 'المرحلة 2: الفحص المكتبي الأولي واستيفاء الشروط'
    STAGE_3 = 3, 'المرحلة 3: تشكيل لجان المراجعة والتقييم الخارجي'
    STAGE_4 = 4, 'المرحلة 4: الزيارة الميدانية والمعاينة الواقعية'
    STAGE_5 = 5, 'المرحلة 5: مسودة التقرير، حق الرد، والتقرير النهائي'
    STAGE_6 = 6, 'المرحلة 6: مداولات المجلس وقرار الاعتماد والشهادة'
    STAGE_7 = 7, 'المرحلة 7: المتابعة السنوية الدورية والتحسين المستمر'

class ApplicationStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'مسودة قيد الإعداد'
    PENDING_DEAN_APPROVAL = 'PENDING_DEAN_APPROVAL', 'بانتظار توقيع واعتماد عميد الكلية'
    PENDING_PRESIDENT_APPROVAL = 'PENDING_PRESIDENT_APPROVAL', 'بانتظار توقيع واعتماد رئيس الجامعة'
    PENDING_REVIEW = 'PENDING_REVIEW', 'تم الإرسال لمدير عام الاعتماد والتراخيص (بانتظار التحقق والإحالة للمالية)'
    PENDING_FINANCE_ESTIMATION = 'PENDING_FINANCE_ESTIMATION', 'محال لمدير عام الشؤون المالية والإدارية لتحديد التكلفة'
    PENDING_DG_FINAL_DECISION = 'PENDING_DG_FINAL_DECISION', 'تم تحديد التكلفة - بانتظار موافقة أو رفض مدير عام الاعتماد'
    PRESIDENT_ENDORSED = 'PRESIDENT_ENDORSED', 'معتمد ومصادق عليه من رئيس الجامعة'
    ACCEPTED_PENDING_SELF_EVALUATION = 'ACCEPTED_PENDING_SELF_EVALUATION', 'تمت الموافقة على الطلب وتحديد التكلفة'
    SELF_EVALUATION_IN_PROGRESS = 'SELF_EVALUATION_IN_PROGRESS', 'التقييم الذاتي قيد الإعداد'
    SELF_EVALUATION_SUBMITTED = 'SELF_EVALUATION_SUBMITTED', 'تم تسليم التقييم الذاتي رسمياً'
    REJECTED = 'REJECTED', 'طلب اعتماد مرفوض'
    SUBMITTED = 'SUBMITTED', 'تم التقديم رسمياً للأمانة'
    DESK_UNDER_REVIEW = 'DESK_UNDER_REVIEW', 'قيد الفحص المكتبي'
    DESK_DEFICIENCY = 'DESK_DEFICIENCY', 'نقص وثائق مطلوب استكماله'
    DESK_ACCEPTED = 'DESK_ACCEPTED', 'مستوفي للشروط والأهلية'
    REFERRED_TO_EVALUATION = 'REFERRED_TO_EVALUATION', 'محال إلى مدير عام التقييم والمراجعة الخارجية'
    FINANCIAL_CLEARED = 'FINANCIAL_CLEARED', 'مستوفي السداد والإبراء المالي'
    PANEL_ASSIGNED = 'PANEL_ASSIGNED', 'تم تشكيل لجنة التقييم الخارجي'
    SITE_VISIT_SCHEDULED = 'SITE_VISIT_SCHEDULED', 'الزيارة الميدانية مجدولة'
    SITE_VISIT_COMPLETED = 'SITE_VISIT_COMPLETED', 'اكتملت الزيارة الميدانية'
    DRAFT_REPORT_ISSUED = 'DRAFT_REPORT_ISSUED', 'صدرت مسودة تقرير المراجعة'
    WAITING_INSTITUTION_RESPONSE = 'WAITING_INSTITUTION_RESPONSE', 'بانتظار رد المؤسسة (حق الرد)'
    RESPONSE_SUBMITTED = 'RESPONSE_SUBMITTED', 'تم استلام رد المؤسسة'
    FINAL_REPORT_READY = 'FINAL_REPORT_READY', 'التقرير النهائي معتمد من المحكمين'
    IN_COUNCIL_REVIEW = 'IN_COUNCIL_REVIEW', 'معروض على مجلس الإدارة'
    FULL_ACCREDITATION = 'FULL_ACCREDITATION', 'حاصل على الاعتماد الكامل (5 سنوات)'
    CONDITIONAL_ACCREDITATION = 'CONDITIONAL_ACCREDITATION', 'حاصل على الاعتماد المشروط'
    DENIED = 'DENIED', 'تأجيل أو رفض الاعتماد'


class AccreditationApplication(models.Model):
    application_number = models.CharField(max_length=50, unique=True, verbose_name='رقم الطلب الرسمي')
    track = models.CharField(
        max_length=30,
        choices=AccreditationTrackType.choices,
        verbose_name='نوع ومسار الاعتماد'
    )
    institution = models.ForeignKey(
        'institutions.Institution',
        on_delete=models.CASCADE,
        related_name='accreditation_applications',
        verbose_name='المؤسسة المتقدمة'
    )
    college = models.ForeignKey(
        'institutions.College',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='accreditation_applications',
        verbose_name='الكلية المعنية بالطلب'
    )
    program = models.ForeignKey(
        'institutions.AcademicProgram',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='program_applications',
        verbose_name='البرنامج الأكاديمي المعني (في حال الاعتماد البرامجي أو الطبي)'
    )
    applicant_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='submitted_applications',
        verbose_name='المسؤول مقدم الطلب'
    )
    standard_version = models.ForeignKey(
        'standards.StandardVersion',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='applications',
        verbose_name='إصدار المعايير المطبق على الطلب'
    )
    academic_year = models.CharField(max_length=20, default='2025/2026', verbose_name='العام الأكاديمي')
    current_stage = models.IntegerField(
        choices=StageChoices.choices,
        default=StageChoices.STAGE_1,
        verbose_name='المرحلة الحالية من دورة العمل'
    )
    status = models.CharField(
        max_length=40,
        choices=ApplicationStatus.choices,
        default=ApplicationStatus.DRAFT,
        verbose_name='حالة الطلب التفصيلية'
    )
    submission_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ التقديم الرسمي')
    
    # Pricing & Acceptance by Council Board
    cost_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, verbose_name='تكلفة الاعتماد المعتمدة (ريال يمني/دولار)')
    cost_currency = models.CharField(max_length=15, default='YER', verbose_name='العملة')
    cost_breakdown_notes = models.TextField(blank=True, verbose_name='تفاصيل وبنود تكلفة الاعتماد')
    council_approval_notes = models.TextField(blank=True, verbose_name='رسالة وتوجيهات المجلس للمؤسسة عند القبول')
    
    # Rejection by Council Board
    rejection_reason = models.TextField(blank=True, verbose_name='سبب رفض الطلب الرسمي')
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_applications',
        verbose_name='المسؤول المراجع بالمجلس'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ مراجعة وقرار الطلب')

    # College Dean Endorsement (توقيع واعتماد عميد الكلية - للجامعات متعددة الكليات)
    dean_endorsed = models.BooleanField(default=False, verbose_name='موقّع ومعتمد من عميد الكلية')
    dean_endorsed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dean_endorsed_applications',
        verbose_name='عميد الكلية الموقّع'
    )
    dean_endorsed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ توقيع عميد الكلية')
    dean_decree_ref = models.CharField(max_length=150, blank=True, verbose_name='رقم قرار / إحالة عميد الكلية')
    dean_notes = models.TextField(blank=True, verbose_name='ملاحظات وتوصية عميد الكلية')

    # University President Sovereign Endorsement
    president_endorsed = models.BooleanField(default=False, verbose_name='معتمد وموقع من رئيس الجامعة')
    president_endorsed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='endorsed_applications',
        verbose_name='رئيس الجامعة المعتمد'
    )
    president_endorsed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ اعتماد رئيس الجامعة')
    president_decree_ref = models.CharField(max_length=150, blank=True, verbose_name='قرار / تفويض رئيس الجامعة')

    # DG Accreditation Verification & Referral to Finance (تحقق مدير عام الاعتماد وإحالته للمالية)
    dg_verified_signatures = models.BooleanField(default=False, verbose_name='تم التحقق من التوقيعات واستيفاء التقرير')
    referred_to_finance_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='finance_referred_applications',
        verbose_name='محال للمالية بواسطة (مدير عام الاعتماد)'
    )
    referred_to_finance_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإحالة للشؤون المالية')
    dg_finance_referral_notes = models.TextField(blank=True, verbose_name='ملاحظات مدير عام الاعتماد عند الإحالة للمالية')

    # DG Finance & Admin Cost Determination (تحديد التكلفة المالية بواسطة مدير عام الشؤون المالية والإدارية)
    finance_cost_determined = models.BooleanField(default=False, verbose_name='تم تحديد التكلفة من الشؤون المالية')
    finance_estimated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='finance_estimated_applications',
        verbose_name='محدّد التكلفة (مدير عام الشؤون المالية)'
    )
    finance_estimated_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ تحديد التكلفة المالية')

    # Phase 2: DG Accreditation Referral of SSR + Evidences + App Report to DG Evaluation
    referred_to_evaluation_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='evaluation_referred_applications',
        verbose_name='محال للتقييم الخارجي بواسطة (مدير عام الاعتماد)'
    )
    referred_to_evaluation_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإحالة لمدير عام التقييم')
    dg_evaluation_referral_notes = models.TextField(blank=True, verbose_name='ملاحظات مدير عام الاعتماد عند الإحالة للتقييم الخارجي')

    # Contact & Additional Details
    contact_person_name = models.CharField(max_length=150, blank=True, verbose_name='اسم مسؤول التواصل')
    contact_phone = models.CharField(max_length=50, blank=True, verbose_name='هاتف مسؤول التواصل')
    contact_email = models.EmailField(blank=True, verbose_name='البريد الإلكتروني لمسؤول التواصل')
    notes = models.TextField(blank=True, verbose_name='ملاحظات وبيانات إضافية')
    initial_license_document = models.FileField(upload_to='applications/licenses/%Y/', blank=True, null=True, verbose_name='وثيقة الترخيص أو قرار الإنشاء')
    linked_license = models.ForeignKey(
        'institutions.HigherEducationLicense',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='accreditation_applications',
        verbose_name='شهادة الترخيص الوزاري المرتبطة (من خزنة التراخيص)'
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ إنشاء الطلب')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخر تحديث')

    class Meta:
        verbose_name = 'طلب اعتماد'
        verbose_name_plural = 'طلبات الاعتماد'
        ordering = ['-created_at']

    def __str__(self):
        target = f"{self.program.name} ({self.institution.name})" if self.program else self.institution.name
        return f"[{self.application_number}] {self.get_track_display()} - {target}"

    @property
    def is_programmatic(self):
        return self.track in [AccreditationTrackType.PROGRAMMATIC, AccreditationTrackType.MEDICAL_PROGRAMMATIC]

    @property
    def is_medical(self):
        return self.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC

    @property
    def is_institutional(self):
        return self.track == AccreditationTrackType.INSTITUTIONAL

    @property
    def establishment_decree_number(self):
        """Safe property returning the institution's establishment decree number if present."""
        if self.institution and self.institution.decree_number:
            return self.institution.decree_number
        return ""

    @property
    def license_file(self):
        """Safe property alias for initial_license_document."""
        return self.initial_license_document

    @property
    def effective_college(self):
        """Returns the linked college directly or via the associated academic program."""
        if self.college_id:
            return self.college
        if self.program_id and self.program.college_id:
            return self.program.college
        return None

    @property
    def resolved_academic_sector(self):
        """Resolves the exact AcademicSector for this application (General / Medical / Engineering / Humanities / Postgrad)."""
        from apps.standards.models import AcademicSector
        if self.track == AccreditationTrackType.INSTITUTIONAL:
            return AcademicSector.GENERAL
        if self.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
            return AcademicSector.MEDICAL_HEALTH
        if self.program_id and self.program:
            if getattr(self.program, 'academic_sector', AcademicSector.GENERAL) != AcademicSector.GENERAL:
                return self.program.academic_sector
            if getattr(self.program, 'degree_level', '') in ('MASTER', 'PHD'):
                return AcademicSector.POSTGRADUATE
        return AcademicSector.GENERAL

    def get_applicable_categories(self):
        """
        Returns the exact active StandardCategory queryset bound to this application's
        `standard_version` (strictly isolating disciplinary sectors & versions!).
        Falls back cleanly to the active version for (track, resolved_academic_sector)
        or legacy track-based categories if no version is bound yet.
        """
        from apps.standards.models import StandardCategory, StandardVersion

        if self.standard_version_id:
            qs = StandardCategory.objects.filter(
                version_id=self.standard_version_id,
                is_active=True,
            ).prefetch_related('indicators').order_by('order', 'code')
            if qs.exists():
                return qs

        resolved_ver = StandardVersion.resolve_active_for(self.track, self.resolved_academic_sector)
        if resolved_ver:
            qs = StandardCategory.objects.filter(
                version=resolved_ver,
                is_active=True,
            ).prefetch_related('indicators').order_by('order', 'code')
            if qs.exists():
                return qs

        qs = StandardCategory.objects.filter(
            track=self.track,
            is_active=True,
        ).prefetch_related('indicators').order_by('order', 'code')
        if not qs.exists() and self.track == AccreditationTrackType.MEDICAL_PROGRAMMATIC:
            qs = StandardCategory.objects.filter(
                track=AccreditationTrackType.PROGRAMMATIC,
                is_active=True,
            ).prefetch_related('indicators').order_by('order', 'code')
        return qs

    def get_applicable_indicators(self):
        """Returns the exact ordered StandardIndicator queryset for this application's StandardVersion."""
        cats = self.get_applicable_categories()
        return StandardIndicator.objects.filter(
            category__in=cats
        ).select_related('category').order_by('category__order', 'order', 'code')

    @property
    def requires_dean_approval(self):
        """
        Determines whether this application must first be signed by a College Dean before going to the University President.
        - Single-college institutions (structure_type == SINGLE_COLLEGE): False (goes straight to University President).
        - Multi-college institutions (structure_type == MULTI_COLLEGE): True when linked to a college/program.
        """
        if not self.institution_id:
            return False
        if self.institution.structure_type == self.institution.StructureType.SINGLE_COLLEGE:
            return False
        return self.effective_college is not None

    @property
    def is_phase1_in_progress(self):
        return self.status in [
            ApplicationStatus.DRAFT,
            ApplicationStatus.PENDING_DEAN_APPROVAL,
            ApplicationStatus.PENDING_PRESIDENT_APPROVAL,
            ApplicationStatus.PENDING_REVIEW,
            ApplicationStatus.PENDING_FINANCE_ESTIMATION,
            ApplicationStatus.PENDING_DG_FINAL_DECISION,
        ]

    @property
    def can_start_self_study(self):
        allowed_statuses = [
            ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION,
            ApplicationStatus.SELF_EVALUATION_IN_PROGRESS,
            ApplicationStatus.SELF_EVALUATION_SUBMITTED,
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.DESK_UNDER_REVIEW,
            ApplicationStatus.DESK_DEFICIENCY,
            ApplicationStatus.DESK_ACCEPTED,
        ]
        return self.status in allowed_statuses


class SelfStudyReport(models.Model):
    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='self_study_report',
        verbose_name='طلب الاعتماد المرتبط'
    )
    executive_summary = models.TextField(verbose_name='الملخص التنفيذي للدراسة الذاتية')
    historical_background = models.TextField(blank=True, verbose_name='الخلفية التاريخية والتعريفية')
    internal_committee_names = models.TextField(verbose_name='أعضاء لجنة التقييم الذاتي الداخلية ورتبهم')
    methodology = models.TextField(blank=True, verbose_name='المنهجية المتبعة وآليات جمع وتحليل البيانات')
    strengths_overview = models.TextField(blank=True, verbose_name='أبرز نقاط القوة بحسب التقييم الداخلي')
    weaknesses_and_challenges = models.TextField(blank=True, verbose_name='التحديات ومواطن التحسين المطلوبة')
    is_locked = models.BooleanField(default=False, verbose_name='مغلق بعد التسليم النهائي')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_submitted(self):
        """Returns True if the self study report has been finalized and locked for submission."""
        return self.is_locked

    class Meta:
        verbose_name = 'تقرير الدراسة الذاتية (SSR)'
        verbose_name_plural = 'تقارير الدراسة الذاتية'

    def __str__(self):
        return f"دراسة ذاتية لطلب: {self.application.application_number}"


class SelfStudyIndicatorResponse(models.Model):
    class ComplianceLevel(models.TextChoices):
        MET = 'MET', 'مستوفى بالكامل'
        PARTIALLY_MET = 'PARTIALLY_MET', 'مستوفى جزئياً'
        NOT_MET = 'NOT_MET', 'غير مستوفى'
        INSUFFICIENT_EVIDENCE = 'INSUFFICIENT_EVIDENCE', 'غير متاح له دليل كافٍ'

    report = models.ForeignKey(
        SelfStudyReport,
        on_delete=models.CASCADE,
        related_name='indicator_responses',
        verbose_name='تقرير الدراسة الذاتية'
    )
    indicator = models.ForeignKey(
        StandardIndicator,
        on_delete=models.CASCADE,
        related_name='self_study_responses',
        verbose_name='المؤشر'
    )
    compliance_level = models.CharField(
        max_length=30,
        choices=ComplianceLevel.choices,
        default=ComplianceLevel.MET,
        verbose_name='مستوى تحقق المتطلب'
    )
    justification = models.TextField(blank=True, verbose_name='التبرير وشرح واقع المؤسسة')
    strengths = models.TextField(blank=True, verbose_name='نقاط القوة')
    gaps_and_weaknesses = models.TextField(blank=True, verbose_name='جوانب القصور والفجوات')
    corrective_actions = models.TextField(blank=True, verbose_name='الإجراءات التصحيحية وخطط التحسين')
    responsible_party = models.CharField(max_length=150, blank=True, verbose_name='المسؤول عن التنفيذ')
    target_completion_date = models.DateField(null=True, blank=True, verbose_name='الموعد المستهدف للتحسين')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تقييم مؤشر في الدراسة الذاتية'
        verbose_name_plural = 'تقييمات مؤشرات الدراسة الذاتية'
        unique_together = ('report', 'indicator')

    def __str__(self):
        return f"{self.indicator.code} - {self.get_compliance_level_display()}"


class EvidenceDocument(models.Model):
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='evidences',
        verbose_name='طلب الاعتماد'
    )
    indicator = models.ForeignKey(
        StandardIndicator,
        on_delete=models.CASCADE,
        related_name='uploaded_evidences',
        verbose_name='المؤشر المرتبط بالشاهد'
    )
    code = models.CharField(max_length=50, verbose_name='رمز الشاهد / الوثيقة')
    title = models.CharField(max_length=255, verbose_name='عنوان الشاهد والدليل الثبوتي')
    description = models.TextField(blank=True, verbose_name='شرح الدليل ومحتواه')
    document_file = models.FileField(upload_to='evidences/%Y/%m/', blank=True, null=True, verbose_name='الملف المرفق')
    sha256_hash = models.CharField(max_length=64, blank=True, verbose_name='البصمة الرقمية للتحقق SHA-256')
    file_size_bytes = models.BigIntegerField(default=0, verbose_name='حجم الملف (بايت)')
    mime_type = models.CharField(max_length=100, blank=True, verbose_name='نوع الملف')
    is_verified = models.BooleanField(default=True, verbose_name='متحقق من سلامة البصمة')
    external_url = models.URLField(blank=True, verbose_name='رابط إلكتروني خارجي (إن وجد)')
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الرفع')

    class Meta:
        verbose_name = 'وثيقة شاهد / دليل ثبوتي'
        verbose_name_plural = 'شواهد وأدلة الاعتماد'
        ordering = ['indicator__category__order', 'indicator__order', 'code']

    def save(self, *args, **kwargs):
        if self.document_file and not self.sha256_hash:
            try:
                import hashlib
                hasher = hashlib.sha256()
                for chunk in self.document_file.chunks():
                    hasher.update(chunk)
                self.sha256_hash = hasher.hexdigest()
                self.file_size_bytes = self.document_file.size
            except Exception:
                pass
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.code}] {self.title} - مؤشر ({self.indicator.code})"


class DeskReviewEvaluation(models.Model):
    class DeskDecision(models.TextChoices):
        ACCEPTED = 'ACCEPTED', 'استيفاء الشروط والموافقة على الانتقال للتقييم الميداني'
        NEEDS_COMPLETION = 'NEEDS_COMPLETION', 'وجود نواقص واستيفاءات مطلوبة قبل الاستمرار'
        REJECTED = 'REJECTED', 'عدم استيفاء شروط الأهلية والحد الأدنى ورفض الطلب'

    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='desk_reviews',
        verbose_name='طلب الاعتماد'
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='conducted_desk_reviews',
        verbose_name='عضو الفريق الفني للمجلس'
    )
    decision = models.CharField(
        max_length=25,
        choices=DeskDecision.choices,
        default=DeskDecision.NEEDS_COMPLETION,
        verbose_name='قرار الفحص المكتبي الأولي'
    )
    formal_criteria_met = models.BooleanField(default=True, verbose_name='استيفاء المعايير الشكلية والتنظيمية')
    completeness_percentage = models.PositiveIntegerField(default=75, verbose_name='نسبة اكتمال الوثائق والأدلة (%)')
    technical_remarks = models.TextField(verbose_name='ملاحظات الفحص المكتبي الموضوعية')
    deficiencies_requested = models.TextField(blank=True, verbose_name='قائمة النواقص المطلوب من المؤسسة استكمالها')
    institution_feedback = models.TextField(blank=True, verbose_name='إفادة وتوضيح المؤسسة حول استكمال النواقص')
    is_completed = models.BooleanField(default=False, verbose_name='تم إنجاز واعتماد الفحص')
    reviewed_at = models.DateTimeField(auto_now=True, verbose_name='تاريخ المراجعة')

    class Meta:
        verbose_name = 'فحص مكتبي أولي'
        verbose_name_plural = 'الفحوصات المكتبية الأولية'

    def __str__(self):
        return f"فحص مكتبي ({self.application.application_number}) - {self.get_decision_display()}"


class ReviewTeam(models.Model):
    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='review_team',
        verbose_name='طلب الاعتماد'
    )
    decree_number = models.CharField(max_length=100, verbose_name='رقم وتاريخ قرار تشكيل اللجنة الصادر من الأمانة العامة')
    formation_date = models.DateField(verbose_name='تاريخ التشكيل الرسمي')
    chairperson = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='chaired_panels',
        verbose_name='رئيس فريق المراجعة والتقييم'
    )
    dossier_dispatched_to_team = models.BooleanField(
        default=False,
        verbose_name='تم إرسال خطة الزيارة والتقييم الذاتي والشواهد للفريق'
    )
    dossier_dispatched_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال خطة الزيارة والملفات للفريق')
    dossier_dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dispatched_review_teams',
        verbose_name='مُرسِل خطة الزيارة والملفات (مدير عام التقييم)'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'لجنة المراجعة والتقييم الخارجي'
        verbose_name_plural = 'لجان المراجعة والتقييم الخارجي'

    def __str__(self):
        return f"لجنة المراجعة الخارجية لطلب ({self.application.application_number})"


class ReviewTeamMember(models.Model):
    class PanelRole(models.TextChoices):
        CHAIRPERSON = 'CHAIRPERSON', 'رئيس الفريق'
        QUALITY_EXPERT = 'QUALITY_EXPERT', 'خبير ومحكّم ضمان جودة'
        SUBJECT_SPECIALIST = 'SUBJECT_SPECIALIST', 'خبير ومحكّم في التخصص الدقيق'
        RAPPORTEUR = 'RAPPORTEUR', 'مقرر الفريق'

    team = models.ForeignKey(
        ReviewTeam,
        on_delete=models.CASCADE,
        related_name='members',
        verbose_name='فريق المراجعة'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='team_memberships',
        verbose_name='المحكّم / الخبير'
    )
    role_in_team = models.CharField(
        max_length=30,
        choices=PanelRole.choices,
        default=PanelRole.QUALITY_EXPERT,
        verbose_name='المهمة داخل الفريق'
    )
    conflict_of_interest_signed = models.BooleanField(
        default=False,
        verbose_name='تم توقيع إقرار النزاهة وعدم تعارض المصالح'
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'عضو لجنة التقييم الخارجي'
        verbose_name_plural = 'أعضاء لجنة التقييم الخارجي'
        unique_together = ('team', 'user')

    def __str__(self):
        return f"{self.user} - {self.get_role_in_team_display()}"


class IndicatorEvaluationScore(models.Model):
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='indicator_scores',
        verbose_name='طلب الاعتماد'
    )
    indicator = models.ForeignKey(
        StandardIndicator,
        on_delete=models.CASCADE,
        related_name='scores',
        verbose_name='المؤشر'
    )
    evaluator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='given_scores',
        verbose_name='المحكّم المقيم'
    )
    score_level = models.CharField(
        max_length=25,
        choices=RubricEvaluationLevel.choices,
        default=RubricEvaluationLevel.SUBSTANTIALLY_MET,
        verbose_name='درجة الاستيفاء وفق سلم التقدير'
    )
    strengths = models.TextField(blank=True, verbose_name='نقاط القوة المرصودة')
    weaknesses = models.TextField(blank=True, verbose_name='نقاط الضعف وفرص التحسين')
    evidence_verification_notes = models.TextField(blank=True, verbose_name='ملاحظات التحقق الميداني من الأدلة')
    evaluated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تقييم مؤشر'
        verbose_name_plural = 'تقييمات المؤشرات'
        unique_together = ('application', 'indicator', 'evaluator')

    def __str__(self):
        return f"{self.indicator.code} - {self.get_score_level_display()} بواسطة ({self.evaluator.username})"


class ExternalReviewReport(models.Model):
    class FinalRecommendation(models.TextChoices):
        FULL_ACCREDITATION = 'FULL_ACCREDITATION', 'التوصية بمنح الاعتماد الكامل (5 سنوات)'
        CONDITIONAL_ACCREDITATION = 'CONDITIONAL_ACCREDITATION', 'التوصية بمنح الاعتماد المشروط مع خطة تصحيحية'
        POSTPONE_OR_DENY = 'POSTPONE_OR_DENY', 'التوصية بتأجيل أو حجب الاعتماد لعدم استيفاء المتطلبات الأساسية'

    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='external_report',
        verbose_name='طلب الاعتماد'
    )
    # Draft Phase
    draft_executive_summary = models.TextField(verbose_name='الملخص التنفيذي لمسودة التقرير')
    draft_findings_per_standard = models.TextField(verbose_name='نتائج تقييم المعايير ونقاط القوة والضعف (مسودة)')
    draft_report_file = models.FileField(upload_to='reports/drafts/%Y/', blank=True, null=True, verbose_name='ملف مسودة التقرير الكامل')
    draft_sent_to_institution_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال المسودة للمؤسسة')
    response_deadline = models.DateField(null=True, blank=True, verbose_name='الموعد النهائي لحق الرد للمؤسسة')

    # Right to Reply Phase
    institution_reply_text = models.TextField(blank=True, verbose_name='رد وتوضيحات المؤسسة (حق الرد حول الأخطاء المادية)')
    institution_reply_file = models.FileField(upload_to='reports/replies/%Y/', blank=True, null=True, verbose_name='مرفقات رد المؤسسة')
    institution_reply_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ تسليم رد المؤسسة')

    # Preliminary Findings Phase (المخرج 5: تقرير النتائج الأولية للتقييم الخارجي بعد الزيارة الميدانية وقبل التقرير النهائي)
    preliminary_summary = models.TextField(blank=True, verbose_name='الملخص التنفيذي للنتائج الأولية')
    preliminary_strengths = models.TextField(blank=True, verbose_name='نقاط القوة والممارسات الجيدة المرصودة')
    preliminary_gaps = models.TextField(blank=True, verbose_name='جوانب القصور والفجوات أو النواقص')
    preliminary_critical_issues = models.TextField(blank=True, verbose_name='الملاحظات الجوهرية المؤثرة في التوصية')
    preliminary_report_file = models.FileField(upload_to='reports/preliminary/%Y/', blank=True, null=True, verbose_name='ملف تقرير النتائج الأولية')
    preliminary_submitted_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ اعتماد وتوثيق النتائج الأولية')

    # Final Report Phase
    team_response_to_reply = models.TextField(blank=True, verbose_name='موقف ومناقشة لجنة المحكمين حيال رد المؤسسة')
    final_report_text = models.TextField(blank=True, verbose_name='نص التقرير النهائي المعتمد')
    final_report_file = models.FileField(upload_to='reports/final/%Y/', blank=True, null=True, verbose_name='ملف التقرير النهائي النهائي المعتمد')
    final_recommendation = models.CharField(
        max_length=35,
        choices=FinalRecommendation.choices,
        default=FinalRecommendation.FULL_ACCREDITATION,
        verbose_name='التوصية الختامية لفريق التقييم الخارجي'
    )
    final_submitted_to_council_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرفع النهائي للأمانة والمجلس')

    class Meta:
        verbose_name = 'تقرير المراجعة الخارجية والردود'
        verbose_name_plural = 'تقارير المراجعة الخارجية والردود'

    def __str__(self):
        return f"تقرير المراجعة الخارجية لطلب: {self.application.application_number}"


class ReviewerDeskReport(models.Model):
    """
    المخرج 2: تقرير المراجعة المكتبية الأولي (Preliminary Desk Review Report).
    يعده فريق التقييم الخارجي بعد دراسة الدراسة الذاتية والأدلة وقبل تنفيذ الزيارة الميدانية.
    """
    class ReportStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة داخلية قيد الإعداد'
        SUBMITTED = 'SUBMITTED', 'مرفوع رسمياً للأمانة العامة والإدارة الفنية'
        APPROVED = 'APPROVED', 'معتمد للبدء في ترتيبات النزول الميداني'

    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='reviewer_desk_report',
        verbose_name='طلب الاعتماد'
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='authored_desk_reports',
        verbose_name='المحكّم المعد للتقرير / رئيس الفريق'
    )
    scope_and_basic_data = models.TextField(verbose_name='البيانات الأساسية ونطاق المراجعة')
    received_documents_analysis = models.TextField(verbose_name='قائمة الوثائق المستلمة ومدى كفايتها لكل معيار')
    desk_findings = models.TextField(verbose_name='نتائج فحص المعايير والمؤشرات المكتبية')
    identified_deficiencies = models.TextField(blank=True, verbose_name='النواقص والوثائق والمعلومات غير المتوفرة')
    clarification_inquiries = models.TextField(blank=True, verbose_name='الاستفسارات والأسئلة التي تحتاج إلى إجابات')
    critical_issues_for_visit = models.TextField(blank=True, verbose_name='الموضوعات الحرجة التي تحتاج إلى تحقق ميداني')
    visit_recommendations = models.TextField(blank=True, verbose_name='توصيات الزيارة الميدانية (المقابلات والمرافق المطلوبة)')
    report_file = models.FileField(upload_to='reports/desk_preliminary/%Y/', blank=True, null=True, verbose_name='ملف التقرير المكتبي الكامل')
    status = models.CharField(
        max_length=25,
        choices=ReportStatus.choices,
        default=ReportStatus.DRAFT,
        verbose_name='حالة التقرير المكتبي'
    )
    submitted_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرفع للأمانة العامة')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تقرير المراجعة المكتبية الأولي للمحكمين'
        verbose_name_plural = 'تقارير المراجعة المكتبية الأولية للمحكمين'

    def __str__(self):
        return f"التقرير المكتبي الأولي لطلب ({self.application.application_number})"


class ReviewerClarificationRequest(models.Model):
    """
    المخرج 3: تقرير طلب الأدلة والاستفسارات الإضافية (Additional Evidence & Clarification Request).
    ينشئه فريق التحكيم الخارجي عند اكتشاف نواقص في الأدلة أو الحاجة لإيضاحات قبل أو أثناء الزيارة الميدانية.
    """
    class RequestStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة داخلية للفريق'
        SUBMITTED_TO_COUNCIL = 'SUBMITTED_TO_COUNCIL', 'مرفوع للأمانة العامة لإحالته للجامعة'
        FORWARDED_TO_INSTITUTION = 'FORWARDED', 'محال رسمياً لمنسق المؤسسة التعليمية'
        REPLIED = 'REPLIED', 'تم تقديم الرد والوثائق من الجامعة'
        SATISFIED = 'SATISFIED', 'تم فحص الرد واعتماده من فريق التقييم'

    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='clarification_requests',
        verbose_name='طلب الاعتماد'
    )
    indicator = models.ForeignKey(
        StandardIndicator,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='clarification_requests',
        verbose_name='المعيار / المؤشر المرتبط'
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='filed_clarifications',
        verbose_name='المحكّم مقدم الطلب'
    )
    document_name = models.CharField(max_length=255, verbose_name='اسم الوثيقة أو الإيضاح المطلوب')
    request_reason = models.TextField(verbose_name='سبب وضرورة طلب الوثيقة')
    inquiry_text = models.TextField(verbose_name='السؤال أو الاستفسار المطلوب توضيحه بالتفصيل')
    responsible_department = models.CharField(max_length=200, blank=True, verbose_name='الجهة أو العمادة المسؤولة عن الرد بالجامعة')
    deadline = models.DateField(null=True, blank=True, verbose_name='الموعد النهائي لتقديم المطلوب')
    status = models.CharField(
        max_length=30,
        choices=RequestStatus.choices,
        default=RequestStatus.DRAFT,
        verbose_name='حالة الطلب'
    )
    # رد الجامعة
    institution_response_text = models.TextField(blank=True, verbose_name='إيضاحات ورد الجامعة الرسمي')
    response_attachment = models.FileField(upload_to='clarifications/replies/%Y/', blank=True, null=True, verbose_name='الوثيقة أو المرفق التوضيحي')
    replied_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ استلام رد الجامعة')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'طلب دليل واستفسار إضافي'
        verbose_name_plural = 'طلبات الأدلة والاستفسارات الإضافية'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.application.application_number}] {self.document_name} ({self.get_status_display()})"


class ReviewerVisitMinutes(models.Model):
    """
    المخرج 4: محضر ونتائج الزيارة الميدانية (Site Visit Findings & Minutes).
    يوثق مجريات الزيارة الميدانية والمقابلات والمرافق المفحوصة والملاحظات الميدانية.
    """
    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='visit_minutes',
        verbose_name='طلب الاعتماد'
    )
    visit_schedule = models.ForeignKey(
        'site_visits.SiteVisitSchedule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='minutes_records',
        verbose_name='جدول الزيارة المرتبط'
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='recorded_visit_minutes',
        verbose_name='مقرر / رئيس الفريق المدوّن'
    )
    interviews_summary = models.TextField(verbose_name='محاضر وملخص المقابلات مع القيادات وهيئة التدريس والطلبة')
    facilities_inspected_summary = models.TextField(verbose_name='المرافق والمعامل والمكتبات التي تمت معاينتها')
    audited_records_summary = models.TextField(verbose_name='السجلات الأكاديمية ونماذج الاختبارات التي تم فحصها')
    field_observations = models.TextField(verbose_name='الملاحظات والنتائج الميدانية المباشرة')
    critical_findings_needing_verification = models.TextField(blank=True, verbose_name='المسائل التي تحتاج إلى تحقق إضافي')
    incidents_or_obstacles = models.TextField(blank=True, verbose_name='أي أحداث أو عوائق أثرت في عملية التقييم')
    minutes_document_file = models.FileField(upload_to='site_visits/minutes/%Y/', blank=True, null=True, verbose_name='ملف المحضر الموقّع')
    is_signed_by_chair = models.BooleanField(default=False, verbose_name='معتمد وموقع من رئيس الفريق')
    is_submitted_to_council = models.BooleanField(default=False, verbose_name='مرفوع رسمياً للأمانة العامة')
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'محضر ونتائج الزيارة الميدانية'
        verbose_name_plural = 'محاضر ونتائج الزيارات الميدانية'

    def __str__(self):
        return f"محضر الزيارة الميدانية لطلب ({self.application.application_number})"


class FinalExternalEvaluationReport(models.Model):
    """
    المخرج رقم (7): التقرير النهائي للتقييم الخارجي (Final External Evaluation Report).
    الوثيقة الفنية الختامية الكبرى لفريق المراجعين الخارجيين بعد انتهاء الزيارة واستلام رد المؤسسة وتصحيح الوقائع،
    وتتضمن الأقسام الاثنا عشر المنصوص عليها، وتمر بالمسار التنظيمي الخماسي المعتمد حتى مناقشة مجلس الإدارة.
    """
    class RecommendationType(models.TextChoices):
        FULL_ACCREDITATION = 'FULL_ACCREDITATION', 'التوصية بمنح الاعتماد الأكاديمي الكامل (5 سنوات)'
        CONDITIONAL_ACCREDITATION = 'CONDITIONAL_ACCREDITATION', 'التوصية بمنح الاعتماد الأكاديمي المشروط (سنتان مع خطة تحسين)'
        DENIAL_OR_POSTPONEMENT = 'DENIAL', 'التوصية بحجب أو تأجيل الاعتماد لعدم استيفاء المتطلبات الأساسية'

    class WorkflowStep(models.TextChoices):
        DRAFT = '1_DRAFT', '1. مسودة نهائية قيد الصياغة والتوافق بين أعضاء الفريق'
        SUBMITTED_TO_DG = '2_SUBMITTED_TO_DG', '2. أرسله رئيس الفريق إلى الإدارة العامة للاعتماد والتراخيص / التقييم'
        REGISTERED_AND_REFERRED = '3_REFERRED_TO_SECRETARIAT', '3. استلمته وسجلته الإدارة الفنية وأحالته للأمانة العامة'
        PREPARED_FOR_COUNCIL = '4_PREPARED_FOR_COUNCIL', '4. راجعته الأمانة العامة وأدرجته في جدول أعمال مجلس الإدارة'
        DISCUSSED_IN_COUNCIL = '5_DISCUSSED_IN_COUNCIL', '5. ناقشه مجلس الإدارة بحضور الفريق واستكمل إجراءات اتخاذ القرار'

    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='final_evaluation_report',
        verbose_name='طلب الاعتماد'
    )
    
    # 1. الغلاف والبيانات الأساسية
    cover_title = models.CharField(max_length=255, verbose_name='عنوان التقرير الختامي')
    academic_year = models.CharField(max_length=50, default='2025/2026', verbose_name='العام الأكاديمي')
    
    # 2. الملخص التنفيذي
    executive_summary = models.TextField(verbose_name='الملخص التنفيذي وخلاصة التقييم')
    
    # 3. فريق التقييم
    team_composition_and_expertise = models.TextField(verbose_name='بيان فريق التقييم وتخصصاتهم وخبراتهم ومهمة كل عضو')
    
    # 4. منهجية التقييم
    evaluation_methodology = models.TextField(verbose_name='منهجية التقييم وكيفية تنفيذ المراجعة وفحص الأدلة')
    
    # 5. نتائج المعايير
    standards_evaluation_results = models.TextField(verbose_name='نتائج تقييم جميع المعايير والمؤشرات الوطنية')
    
    # 6. تحليل الأدلة
    evidence_analysis = models.TextField(verbose_name='تحليل الأدلة والشواهد الثبوتية التي استند إليها الفريق')
    
    # 7. نقاط القوة
    key_strengths = models.TextField(verbose_name='نقاط القوة والممارسات الإيجابية المتميزة')
    
    # 8. أوجه القصور
    deficiencies_and_gaps = models.TextField(verbose_name='أوجه القصور والفجوات والملاحظات الحرجة')
    
    # 9. التوصيات الفنية
    actionable_recommendations = models.TextField(verbose_name='التوصيات الفنية والإجراءات التطويرية المطلوبة')
    
    # 10. الرأي الفني والتوصية الختامية
    technical_opinion = models.TextField(verbose_name='الرأي الفني المسبب للفريق وفق معايير الاعتماد')
    final_recommendation = models.CharField(
        max_length=40,
        choices=RecommendationType.choices,
        default=RecommendationType.FULL_ACCREDITATION,
        verbose_name='التوصية الختامية بالاعتماد'
    )
    
    # 11. المرفقات
    attachments_index = models.TextField(blank=True, verbose_name='فهرس المحاضر والأدلة والنماذج المرفقة')
    report_pdf_file = models.FileField(upload_to='reports/final_external/%Y/', blank=True, null=True, verbose_name='ملف التقرير النهائي المعتمد (PDF)')
    
    # 12. التوقيعات والاعتماد الرقمي
    is_signed_by_chair = models.BooleanField(default=False, verbose_name='توقيع واعتماد رئيس الفريق')
    chair_signature_date = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ توقيع رئيس الفريق')
    team_concurrence_confirmed = models.BooleanField(default=False, verbose_name='إقرار توافق ومصادقة أعضاء الفريق')
    
    # المسار التنظيمي الخماسي
    workflow_stage = models.CharField(
        max_length=40,
        choices=WorkflowStep.choices,
        default=WorkflowStep.DRAFT,
        verbose_name='المرحلة في المسار التنظيمي'
    )
    submitted_to_dg_at = models.DateTimeField(null=True, blank=True, verbose_name='1. تاريخ إرسال رئيس الفريق للإدارة الفنية')
    registered_by_dg_at = models.DateTimeField(null=True, blank=True, verbose_name='2. تاريخ تسجيل وإحالة الإدارة الفنية للأمانة')
    docketed_for_council_at = models.DateTimeField(null=True, blank=True, verbose_name='3. تاريخ إدراج الأمانة للتقرير في جدول أعمال المجلس')
    council_discussion_date = models.DateField(null=True, blank=True, verbose_name='4. تاريخ مناقشة المجلس للتقرير')
    council_discussion_notes = models.TextField(blank=True, verbose_name='5. محضر وملاحظات مناقشة المجلس بحضور الفريق')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'التقرير النهائي للتقييم الخارجي (المخرج 7)'
        verbose_name_plural = 'التقارير النهائية للتقييم الخارجي (المخرج 7)'

    def __str__(self):
        return f"التقرير النهائي للتقييم الخارجي - {self.application.application_number} ({self.get_workflow_stage_display()})"


class DeskReviewChecklistItem(models.Model):
    class ItemStatus(models.TextChoices):
        MET = 'MET', 'مستوفى ومكتمل'
        DEFICIENT = 'DEFICIENT', 'ناقص / به ملاحظات'
        NOT_APPLICABLE = 'NOT_APPLICABLE', 'لا ينطبق'

    desk_review = models.ForeignKey(
        DeskReviewEvaluation,
        on_delete=models.CASCADE,
        related_name='checklist_items',
        verbose_name='الفحص المكتبي'
    )
    item_title = models.CharField(max_length=255, verbose_name='بند التحقق الشكلي / القانوني')
    regulatory_reference = models.CharField(max_length=150, blank=True, verbose_name='المرجع اللائحي أو القانوني')
    is_mandatory = models.BooleanField(default=True, verbose_name='متطلب إلزامي شرطي')
    status = models.CharField(
        max_length=20,
        choices=ItemStatus.choices,
        default=ItemStatus.MET,
        verbose_name='حالة الاستيفاء'
    )
    notes = models.TextField(blank=True, verbose_name='ملاحظات الفاحص الفني')
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'بند فحص مكتبي'
        verbose_name_plural = 'بنود الفحص المكتبي التفصيلية'

    def __str__(self):
        return f"{self.item_title} ({self.get_status_display()})"


class ApplicationStatusHistory(models.Model):
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='status_history',
        verbose_name='طلب الاعتماد'
    )
    from_stage = models.IntegerField(choices=StageChoices.choices, verbose_name='من مرحلة')
    to_stage = models.IntegerField(choices=StageChoices.choices, verbose_name='إلى مرحلة')
    from_status = models.CharField(max_length=35, choices=ApplicationStatus.choices, verbose_name='من حالة')
    to_status = models.CharField(max_length=35, choices=ApplicationStatus.choices, verbose_name='إلى حالة')
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='المستخدم المنفذ'
    )
    reason = models.TextField(blank=True, verbose_name='سبب ومبررات الانتقال')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ ووقت الانتقال')

    class Meta:
        verbose_name = 'سجل انتقال حالة الطلب'
        verbose_name_plural = 'سجلات انتقالات حالات الطلبات'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.created_at.strftime('%Y-%m-%d %H:%M')}] {self.application.application_number}: {self.from_status} -> {self.to_status}"


class ConflictOfInterestDeclaration(models.Model):
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='coi_declarations',
        verbose_name='طلب الاعتماد'
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='coi_declarations',
        verbose_name='المحكّم المصرح'
    )
    has_taught_in_institution = models.BooleanField(
        default=False,
        verbose_name='هل سبق لك التدريس أو العمل بالمؤسسة/البرنامج خلال آخر 5 سنوات؟'
    )
    has_relatives_or_graduates = models.BooleanField(
        default=False,
        verbose_name='هل لديك أقارب حتى الدرجة الرابعة أو طلاب أشرفت عليهم بالبرنامج؟'
    )
    has_financial_or_consulting = models.BooleanField(
        default=False,
        verbose_name='هل لديك مصالح مالية، استشارات، أو شراكات بحثية مع المؤسسة؟'
    )
    other_conflict_details = models.TextField(
        blank=True,
        verbose_name='أي مبررات أو روابط أخرى قد تؤثر على الحيدة والموضوعية'
    )
    is_conflict_acknowledged = models.BooleanField(
        default=False,
        verbose_name='يوجد تعارض مصالح فعلي يستوجب الاعتذار عن التحكيم'
    )
    signature_statement = models.CharField(
        max_length=255,
        default='أقر أنا المحكّم المذكور بصحة ما ورد والتزامي بالنزاهة والحياد التام وفق لوائح المجلس.',
        verbose_name='نص الإقرار والتعهد'
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name='عنوان IP أثناء التوقيع')
    signed_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة التوقيع')

    class Meta:
        verbose_name = 'إقرار تعارض المصالح والنزاهة'
        verbose_name_plural = 'إقرارات تعارض المصالح والنزاهة'
        unique_together = ('application', 'reviewer')

    def __str__(self):
        status = "تعارض قائم (معتذر)" if self.is_conflict_acknowledged else "مستوفٍ وخالٍ من التعارض"
        return f"إقرار نزاهة: {self.reviewer.get_full_name() or self.reviewer.username} ({status})"


class GrievanceAppeal(models.Model):
    class AppealStatus(models.TextChoices):
        SUBMITTED = 'SUBMITTED', 'تظلم مقدم قيد القيد'
        UNDER_COMMITTEE_REVIEW = 'UNDER_COMMITTEE_REVIEW', 'قيد دراسة وفحص لجنة التظلمات المستقلة'
        ACCEPTED_RECONSIDERATION = 'ACCEPTED_RECONSIDERATION', 'قبول التظلم وإعادة النظر في التقييم'
        DECISION_MODIFIED = 'DECISION_MODIFIED', 'قبول التظلم مع تعديل قرار الاعتماد'
        RETURNED_ADDITIONAL_REVIEW = 'RETURNED_ADDITIONAL_REVIEW', 'معاد لفريق المحكمين لمراجعة تكميلية'
        REJECTED_DECISION_UPHELD = 'REJECTED_DECISION_UPHELD', 'رفض التظلم وتأييد قرار المجلس السابق'

    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='grievances',
        verbose_name='طلب الاعتماد المتظلم منه'
    )
    appellant_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        verbose_name='مقدم التظلم (ممثل المؤسسة)'
    )
    appeal_number = models.CharField(max_length=60, unique=True, verbose_name='رقم قيد التظلم الرسمي')
    submission_date = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ قيد التظلم')
    grounds_of_appeal = models.TextField(verbose_name='أسباب وحيثيات التظلم (الأخطاء الإجرائية أو الموضوعية المدعاة)')
    supporting_document = models.FileField(
        upload_to='appeals/%Y/',
        blank=True,
        null=True,
        verbose_name='المذكرة القانونية والمستندات الثبوتية المؤيدة للتظلم'
    )
    status = models.CharField(
        max_length=30,
        choices=AppealStatus.choices,
        default=AppealStatus.SUBMITTED,
        verbose_name='حالة نظر التظلم'
    )
    committee_report = models.TextField(blank=True, verbose_name='تقرير وتوصية لجنة التظلمات المحايدة')
    committee_chair_report = models.FileField(
        upload_to='appeals/reports/%Y/',
        blank=True,
        null=True,
        verbose_name='وثيقة تقرير لجنة التظلمات المستقلة'
    )
    final_resolution_notes = models.TextField(blank=True, verbose_name='القرار النهائي للبت في التظلم')
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_grievances',
        verbose_name='المعتمد لقرار البت بالتظلم'
    )
    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الفصل في التظلم')

    class Meta:
        verbose_name = 'تظلم واعتراض رسمي'
        verbose_name_plural = 'التظلمات والاعتراضات الرسمية'
        ordering = ['-submission_date']

    def __str__(self):
        return f"تظلم ({self.appeal_number}) - {self.application.institution.name}"


class SecretariatAssessmentComparisonReport(models.Model):
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='comparison_reports',
        verbose_name='طلب الاعتماد المرتبط'
    )
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='generated_comparisons',
        verbose_name='الموظف / المسؤول معد المقارنة'
    )
    title = models.CharField(max_length=255, verbose_name='عنوان تقرير المقارنة التحليلي')
    comparison_data_json = models.JSONField(
        default=dict,
        verbose_name='بيانات المقارنة ومصفوفة الدرجات التفصيلية (JSON)'
    )
    secretariat_analytical_summary = models.TextField(
        blank=True,
        verbose_name='الملخص التحليلي للأمانة الفنية والفروقات المرصودة'
    )
    attached_to_council_briefing = models.BooleanField(
        default=True,
        verbose_name='مرفق رسمياً ضمن المذكرة المرفوعة للمجلس'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الإنشاء والتوثيق')

    class Meta:
        verbose_name = 'تقرير مقارنة التقييم الذاتي بالمراجعة الخارجية'
        verbose_name_plural = 'تقارير مقارنة التقييم الذاتي بالمراجعة الخارجية'
        ordering = ['-created_at']

    def __str__(self):
        return f"مقارنة تحليلي للطلب ({self.application.application_number}) - {self.created_at.strftime('%Y-%m-%d')}"


class ReviewerTaskAssignment(models.Model):
    """
    تكليفات رئيس فريق التقييم الخارجي لأعضاء الفريق بمهام محددة خلال دورة التقييم،
    ورفع تقارير إنجاز كل عضو إلى رئيس الفريق لتجميعها في التقرير النهائي للتقييم الخارجي.
    """
    class TaskStatus(models.TextChoices):
        ASSIGNED = 'ASSIGNED', 'مكلّف وبانتظار التنفيذ'
        SUBMITTED = 'SUBMITTED', 'تم التنفيذ والإرسال لرئيس الفريق'
        ACCEPTED = 'ACCEPTED', 'معتمد ومضمّن في التقرير النهائي'

    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='reviewer_tasks',
        verbose_name='طلب الاعتماد'
    )
    review_team = models.ForeignKey(
        ReviewTeam,
        on_delete=models.CASCADE,
        related_name='task_assignments',
        verbose_name='فريق التقييم الخارجي'
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='assigned_reviewer_tasks',
        verbose_name='رئيس الفريق المكلِّف'
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='received_reviewer_tasks',
        verbose_name='عضو الفريق المكلَّف'
    )
    standard_category = models.ForeignKey(
        'standards.StandardCategory',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewer_tasks',
        verbose_name='المعيار المرتبط بالتكليف (اختياري)'
    )
    standard_categories = models.ManyToManyField(
        'standards.StandardCategory',
        blank=True,
        related_name='multi_reviewer_tasks',
        verbose_name='المعايير المكلف بها (متعدد)'
    )
    assigned_indicators = models.ManyToManyField(
        'standards.StandardIndicator',
        blank=True,
        related_name='reviewer_tasks',
        verbose_name='المؤشرات المحددة المكلف بها (متعدد)'
    )
    title = models.CharField(max_length=255, verbose_name='عنوان التكليف')
    assigned_works = models.TextField(
        blank=True,
        verbose_name='قائمة الأعمال والمهام التفصيلية المسندة (عمل في كل سطر)'
    )
    instructions = models.TextField(verbose_name='تفاصيل ومطلوبات التكليف')
    include_ssr = models.BooleanField(default=True, verbose_name='إرسال وإتاحة تقرير التقييم الذاتي (SSR)')
    include_evidences = models.BooleanField(default=True, verbose_name='إرسال وإتاحة بنك الأدلة والشواهد')
    include_visit_plan = models.BooleanField(default=True, verbose_name='إرسال وإتاحة خطة الزيارة الأولية')
    due_date = models.DateField(null=True, blank=True, verbose_name='تاريخ التسليم المطلوب')
    status = models.CharField(
        max_length=20,
        choices=TaskStatus.choices,
        default=TaskStatus.ASSIGNED,
        verbose_name='حالة التكليف'
    )
    member_report_content = models.TextField(blank=True, verbose_name='تقرير وإنجاز عضو الفريق')
    member_findings = models.TextField(blank=True, verbose_name='الملاحظات ونقاط القوة والقصور والأدلة المرصودة')
    evidence_title = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='عنوان الدليل / الشاهد المضاف من عضو الفريق'
    )
    member_attachment = models.FileField(
        upload_to='reviewer_tasks/%Y/%m/',
        blank=True,
        null=True,
        verbose_name='ملف الدليل / المرفق من عضو الفريق'
    )
    submitted_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ تسليم التقرير لرئيس الفريق')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ التكليف')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخر تحديث')

    class Meta:
        verbose_name = 'تكليف عضو فريق تقييم خارجي'
        verbose_name_plural = 'تكليفات أعضاء فريق التقييم الخارجي'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.application.application_number}] {self.title} -> {self.assigned_to.get_full_name() or self.assigned_to.username}"

    def get_works_list(self):
        return [line.strip() for line in (self.assigned_works or '').splitlines() if line.strip()]

    def get_target_indicators(self):
        """Returns the distinct ordered list of indicators assigned to this task (explicit indicators + categories)."""
        from apps.standards.models import StandardIndicator
        ind_ids = set(self.assigned_indicators.values_list('id', flat=True))
        cat_ids = set(self.standard_categories.values_list('id', flat=True))
        if self.standard_category_id:
            cat_ids.add(self.standard_category_id)
        if cat_ids:
            ind_ids.update(
                StandardIndicator.objects.filter(category_id__in=cat_ids).values_list('id', flat=True)
            )
        if not ind_ids:
            return StandardIndicator.objects.none()
        return StandardIndicator.objects.filter(id__in=ind_ids).select_related('category').order_by('category__order', 'order')


class SecretariatHubState(models.Model):
    """
    المركز الوسيط الموحد لسكرتارية الأمانة العامة (9 أقسام):
    يتتبع بدقة حركة كل طلب وتقرير عبر سكرتارية الأمانة العامة كوسيط مركزي وحيد
    بين الجامعات والمقيمين الخارجيين ومدراء عموم الأمانة العامة حتى رفعه للأمين العام.
    """
    class AppIntakeStatus(models.TextChoices):
        NONE = 'NONE', 'غير وارد للسكرتارية بعد'
        RECEIVED_FROM_UNI = 'RECEIVED_FROM_UNI', 'وارد من الجامعة — بانتظار إجراء السكرتارية'
        REJECTED_BY_SEC = 'REJECTED_BY_SEC', 'مرفوض من السكرتارية ومُعاد للجامعة'
        SENT_TO_DG_ACC = 'SENT_TO_DG_ACC', 'مُرسل إلى مدير عام الاعتماد والتراخيص للتوقيع'
        DG_ACC_SIGNED = 'DG_ACC_SIGNED', 'موقّع من مدير عام الاعتماد — محفوظ بقسم التكليفات المالية'
        DG_ACC_REJECTED = 'DG_ACC_REJECTED', 'مرفوض التوقيع من مدير عام الاعتماد — عاد للسكرتارية'
        REJECTION_SENT_TO_UNI = 'REJECTION_SENT_TO_UNI', 'تم إرسال إشعار وتقرير الرفض للجامعة'

    class FinanceStatus(models.TextChoices):
        NONE = 'NONE', 'غير محال للقسم المالي بعد'
        READY_FOR_FINANCE = 'READY_FOR_FINANCE', 'جاهز للإرسال إلى مدير عام الشؤون المالية لتحديد التكلفة'
        SENT_TO_DG_FINANCE = 'SENT_TO_DG_FINANCE', 'مُرسل إلى مدير عام الشؤون المالية والإدارية لتحديد التكلفة'
        COST_RECEIVED_FROM_FINANCE = 'COST_RECEIVED_FROM_FINANCE', 'تم تحديد التكلفة وعاد للسكرتارية — جاهز للإرسال للمؤسسة'
        SENT_COST_TO_UNI = 'SENT_COST_TO_UNI', 'تم إرسال التكلفة للمؤسسة — بانتظار التسديد'
        PAID_PENDING_CLEARANCE = 'PAID_PENDING_CLEARANCE', 'تم التسديد من رئيس الجامعة — بانتظار تأكيد الإخلاء المالي'
        FINANCIALLY_CLEARED = 'FINANCIALLY_CLEARED', 'تم التسديد واعتماد الإخلاء المالي رسمياً'

    class UniReportStatus(models.TextChoices):
        NONE = 'NONE', 'لم يرد تقرير تقييم ذاتي بعد'
        SSR_RECEIVED_FROM_UNI = 'SSR_RECEIVED_FROM_UNI', 'وارد من الجامعة (التقييم الذاتي والشواهد) — بانتظار الإحالة للفحص المكتبي'
        REFERRED_TO_DESK_REVIEW = 'REFERRED_TO_DESK_REVIEW', 'تمت الإحالة والحفظ في القسم الرابع (إدارة الفحص المكتبي)'

    class DeskReviewFlowStatus(models.TextChoices):
        NONE = 'NONE', 'غير مدرج بالفحص المكتبي بعد'
        PENDING_DESK_REVIEW = 'PENDING_DESK_REVIEW', 'محال للفحص المكتبي — بانتظار إجراء الفحص'
        DESK_COMPLETED = 'DESK_COMPLETED', 'اكتمل الفحص المكتبي — جاهز للإرسال لمدير عام الاعتماد للتوقيع'
        SENT_TO_DG_ACC_FOR_SIGN = 'SENT_TO_DG_ACC_FOR_SIGN', 'مُرسل لمدير عام الاعتماد والتراخيص للتوقيع'
        DG_ACC_SIGNED_SSR = 'DG_ACC_SIGNED_SSR', 'موقّع من مدير عام الاعتماد وعاد للسكرتارية — جاهز للإرسال لمدير عام التقييم'
        DG_ACC_REJECTED_SSR = 'DG_ACC_REJECTED_SSR', 'رفض مدير عام الاعتماد التوقيع — عاد للسكرتارية'
        SENT_TO_DG_EVAL = 'SENT_TO_DG_EVAL', 'مُرسل لمدير عام التقييم والمراجعة الخارجية لتشكيل الفريق'
        TEAM_ASSIGNED_AT_SEC = 'TEAM_ASSIGNED_AT_SEC', 'تم تعيين رئيس وأعضاء الفريق — جاهز لإرسال التكليف والتوجيه إليهم'
        TEAM_DISPATCHED_FOR_COI = 'TEAM_DISPATCHED_FOR_COI', 'تم إرسال التكليف للفريق — بانتظار القبول وإقرار النزاهة (COI)'
        COI_ACCEPTED_READY_FOR_SSR = 'COI_ACCEPTED_READY_FOR_SSR', 'تم قبول الفريق وإقرار النزاهة — جاهز لإرسال التقييم الذاتي والشواهد للفريق'
        SSR_SENT_TO_TEAM = 'SSR_SENT_TO_TEAM', 'تم إرسال التقييم الذاتي والشواهد للفريق — بانتظار خطة الزيارة'
        VISIT_PLAN_RECEIVED_FROM_DG_EVAL = 'VISIT_PLAN_RECEIVED_FROM_DG_EVAL', 'وصلت خطة الزيارة من مدير عام التقييم — جاهزة للإرسال لرئيس الفريق'
        VISIT_PLAN_SENT_TO_CHAIR = 'VISIT_PLAN_SENT_TO_CHAIR', 'تم إرسال خطة الزيارة إلى رئيس فريق التقييم الخارجي المكلف'

    class ExternalReportBrokerStatus(models.TextChoices):
        NONE = 'NONE', 'لم يرد بعد'
        RECEIVED_FROM_CHAIR = 'RECEIVED_FROM_CHAIR', 'وارد من رئيس فريق التقييم الخارجي'
        ARCHIVED_BY_SEC = 'ARCHIVED_BY_SEC', 'محفوظ وموثق بالتقارير الجاهزة'
        SENT_TO_DG_EVAL = 'SENT_TO_DG_EVAL', 'تم الإرسال إلى مدير عام التقييم والمراجعة الخارجية'

    application = models.OneToOneField(
        AccreditationApplication,
        on_delete=models.CASCADE,
        related_name='secretariat_hub',
        verbose_name='طلب الاعتماد المرتبط'
    )

    # القسم 1: إدارة طلبات الاعتماد من الجامعات
    app_intake_status = models.CharField(
        max_length=35,
        choices=AppIntakeStatus.choices,
        default=AppIntakeStatus.NONE,
        verbose_name='حالة الطلب في القسم 1 (طلبات الجامعات)'
    )
    app_received_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود الطلب للسكرتارية')
    app_sent_to_dg_acc_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال الطلب لمدير عام الاعتماد')
    dg_acc_app_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sec_signed_applications',
        verbose_name='مدير عام الاعتماد الموقّع على الطلب'
    )
    dg_acc_app_signed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ توقيع/رفض مدير عام الاعتماد على الطلب')
    dg_acc_app_notes = models.TextField(blank=True, verbose_name='ملاحظات/قرار مدير عام الاعتماد على الطلب')

    # القسم 8: إدارة التكليفات المالية والإخلاءات
    finance_status = models.CharField(
        max_length=35,
        choices=FinanceStatus.choices,
        default=FinanceStatus.NONE,
        verbose_name='حالة التكليف والإخلاء المالي (القسم 8)'
    )
    sent_to_finance_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإرسال للمدير المالي')
    cost_received_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود التكلفة من المدير المالي')
    cost_sent_to_uni_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال التكلفة للمؤسسة')
    clearance_confirmed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ اعتماد الإخلاء المالي')
    clearance_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sec_confirmed_clearances',
        verbose_name='معتمد الإخلاء المالي'
    )

    # القسم 2: إدارة تقارير الجامعات
    uni_report_status = models.CharField(
        max_length=35,
        choices=UniReportStatus.choices,
        default=UniReportStatus.NONE,
        verbose_name='حالة تقارير الجامعة (القسم 2)'
    )
    ssr_received_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود التقييم الذاتي والشواهد للسكرتارية')
    referred_to_desk_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإحالة للقسم الرابع (الفحص المكتبي)')
    uni_reply_received_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود آخر رد أو ملاحظة من الجامعة')
    uni_reply_notes = models.TextField(blank=True, verbose_name='ملخص ملاحظات وردود الجامعة')

    # القسم 4: إدارة الفحص المكتبي والتنسيق مع التقييم الخارجي
    desk_status = models.CharField(
        max_length=40,
        choices=DeskReviewFlowStatus.choices,
        default=DeskReviewFlowStatus.NONE,
        verbose_name='حالة الفحص المكتبي والتنسيق (القسم 4)'
    )
    dg_acc_ssr_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sec_signed_ssrs',
        verbose_name='مدير عام الاعتماد الموقّع على الفحص المكتبي'
    )
    dg_acc_ssr_signed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ توقيع/رفض مدير عام الاعتماد على الفحص المكتبي')
    dg_acc_ssr_notes = models.TextField(blank=True, verbose_name='ملاحظات مدير عام الاعتماد على الفحص المكتبي والتقييم الذاتي')
    sent_to_dg_eval_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإرسال لمدير عام التقييم والمراجعة')
    team_assigned_notified_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود إشعار تشكيل الفريق للسكرتارية')
    team_dispatched_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال السكرتارية للتكليف للفريق')
    coi_notified_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود إقرار النزاهة والقبول للسكرتارية')
    ssr_sent_to_team_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال التقييم الذاتي والشواهد للفريق')
    visit_plan_received_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ورود خطة الزيارة من مدير عام التقييم')
    visit_plan_sent_to_chair_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال خطة الزيارة لرئيس الفريق المكلف')

    # القسم 3: إدارة تقارير فريق المقيم الخارجي
    prelim_report_status = models.CharField(
        max_length=30,
        choices=ExternalReportBrokerStatus.choices,
        default=ExternalReportBrokerStatus.NONE,
        verbose_name='حالة التقرير الأولي للمقيم الخارجي (القسم 3)'
    )
    site_visit_evidence_status = models.CharField(
        max_length=30,
        choices=ExternalReportBrokerStatus.choices,
        default=ExternalReportBrokerStatus.NONE,
        verbose_name='حالة شواهد ومحاضر الزيارة الميدانية (القسم 3)'
    )
    final_report_status = models.CharField(
        max_length=30,
        choices=ExternalReportBrokerStatus.choices,
        default=ExternalReportBrokerStatus.NONE,
        verbose_name='حالة التقرير النهائي للمقيم الخارجي (القسم 3)'
    )

    # القسم 5 (التقارير الجاهزة والنهائية) والقسم 9 (الملفات الجاهزة للأمين العام)
    archived_in_ready_reports = models.BooleanField(default=False, verbose_name='محفوظ في القسم 5 (التقارير الجاهزة والنهائية)')
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الحفظ بالتقارير الجاهزة')
    ready_for_secgen = models.BooleanField(default=False, verbose_name='جاهز في القسم 9 للإرسال لأمين عام الأمانة')
    sent_to_secgen = models.BooleanField(default=False, verbose_name='تم إرسال الملف الكامل لأمين عام الأمانة')
    sent_to_secgen_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإرسال لأمين عام الأمانة')
    sent_to_secgen_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sec_dispatched_to_secgen',
        verbose_name='موظف السكرتارية المُرسِل للأمين العام'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'سجل وساطة سكرتارية الأمانة العامة'
        verbose_name_plural = 'سجلات وساطة سكرتارية الأمانة العامة (9 أقسام)'
        ordering = ['-updated_at']

    def __str__(self):
        return f"ملف وساطة السكرتارية [{self.application.application_number}]"

    @classmethod
    def for_app(cls, application):
        hub, _ = cls.objects.get_or_create(application=application)
        return hub

    @property
    def is_complete_for_secgen(self):
        return bool(
            self.ready_for_secgen or (
                self.app_intake_status == self.AppIntakeStatus.DG_ACC_SIGNED and
                self.final_report_status in [
                    self.ExternalReportBrokerStatus.ARCHIVED_BY_SEC,
                    self.ExternalReportBrokerStatus.SENT_TO_DG_EVAL,
                ]
            )
        )


class SecretariatItemDispatch(models.Model):
    """
    سجل توجيه وإرسال التظلمات (القسم 6) واللوائح والسياسات والترشيحات (القسم 7)
    عبر سكرتارية الأمانة العامة كوسيط رسمي موحد.
    """
    class ItemKind(models.TextChoices):
        GRIEVANCE_TO_CHAIR = 'GRIEVANCE_TO_CHAIR', 'إرسال تظلم لرئيس لجنة التظلمات والطعون'
        GRIEVANCE_RULING_TO_UNI = 'GRIEVANCE_RULING_TO_UNI', 'إرسال قرار التظلم النهائي للمؤسسة المتظلمة'
        POLICY_DISPATCH = 'POLICY_DISPATCH', 'توجيه وإرسال لائحة أو سياسة لجهة عليا'
        NOMINATION_DISPATCH = 'NOMINATION_DISPATCH', 'توجيه وإرسال ترشيح عضوية مجلس لجهة عليا'

    section_number = models.PositiveSmallIntegerField(default=6, verbose_name='رقم القسم (6 أو 7)')
    item_kind = models.CharField(max_length=35, choices=ItemKind.choices, verbose_name='نوع الإرسال والتوجيه')
    grievance = models.ForeignKey(
        'grievances.GrievanceAppeal',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='secretariat_dispatches',
        verbose_name='التظلم المرتبط'
    )
    policy = models.ForeignKey(
        'decisions.CouncilPolicy',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='secretariat_dispatches',
        verbose_name='اللائحة أو السياسة المرتبطة'
    )
    nomination = models.ForeignKey(
        'decisions.BoardNomination',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='secretariat_dispatches',
        verbose_name='الترشيح المرتبط'
    )
    target_role = models.CharField(max_length=50, blank=True, verbose_name='الدور / الجهة المستلمة')
    target_label = models.CharField(max_length=150, blank=True, verbose_name='مسمى الجهة المستلمة')
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='secretariat_item_dispatches',
        verbose_name='المُرسِل (سكرتارية الأمانة)'
    )
    notes = models.TextField(blank=True, verbose_name='مذكرة وملاحظات التوجيه')
    dispatched_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة الإرسال')

    class Meta:
        verbose_name = 'توجيه سكرتارية (تظلمات / لوائح وترشيحات)'
        verbose_name_plural = 'توجيهات السكرتارية (القسمين 6 و7)'
        ordering = ['-dispatched_at']

    def __str__(self):
        return f"قسم {self.section_number} - {self.get_item_kind_display()} ({self.target_label})"


class SecretariatActionLog(models.Model):
    """سجل تفصيلي لحركات الوساطة والإرسال داخل أقسام سكرتارية الأمانة التسعة."""
    section_number = models.PositiveSmallIntegerField(verbose_name='رقم القسم (1-9)')
    application = models.ForeignKey(
        AccreditationApplication,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='secretariat_action_logs',
        verbose_name='طلب الاعتماد'
    )
    action_code = models.CharField(max_length=60, verbose_name='رمز الإجراء')
    title = models.CharField(max_length=255, verbose_name='وصف الحركة والإجراء')
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='secretariat_actions_performed',
        verbose_name='المنفذ'
    )
    target_role = models.CharField(max_length=60, blank=True, verbose_name='الجهة المرسل إليها')
    notes = models.TextField(blank=True, verbose_name='ملاحظات')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='التاريخ والوقت')

    class Meta:
        verbose_name = 'سجل حركة سكرتارية الأمانة'
        verbose_name_plural = 'سجلات حركات سكرتارية الأمانة'
        ordering = ['-created_at']

    def __str__(self):
        return f"[قسم {self.section_number}] {self.title}"




