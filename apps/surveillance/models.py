from django.db import models
from django.conf import settings
from django.utils import timezone


class ContinuousImprovementPlan(models.Model):
    class PlanStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة قيد الإعداد'
        SUBMITTED = 'SUBMITTED', 'تم التقديم وبانتظار المراجعة الفنية'
        UNDER_REVIEW = 'UNDER_REVIEW', 'قيد الفحص والمراجعة الفنية من الأمانة'
        NEEDS_REVISION = 'NEEDS_REVISION', 'معاد للمؤسسة للتعديل أو استكمال الشواهد'
        RESUBMITTED = 'RESUBMITTED', 'معاد تسليمه بعد التعديل'
        TECHNICALLY_REVIEWED = 'TECHNICALLY_REVIEWED', 'تمت المراجعة الفنية ومستوفٍ'
        REFERRED_TO_COUNCIL = 'REFERRED_TO_COUNCIL', 'مرفوع لمجلس الإدارة للاعتماد والبت'
        APPROVED_BY_COUNCIL = 'APPROVED_BY_COUNCIL', 'معتمد رسمياً من مجلس الإدارة'
        FOLLOWUP_REQUIRED = 'FOLLOWUP_REQUIRED', 'يتطلب متابعة استطلاعية ميدانية'
        COMPLETED = 'COMPLETED', 'مكتمل ومغلق'

    decision = models.OneToOneField(
        'decisions.AccreditationDecision',
        on_delete=models.CASCADE,
        related_name='improvement_plan',
        verbose_name='قرار الاعتماد المرتبط'
    )
    plan_title = models.CharField(max_length=255, verbose_name='عنوان خطة التحسين المستمر')
    status = models.CharField(
        max_length=35,
        choices=PlanStatus.choices,
        default=PlanStatus.DRAFT,
        verbose_name='حالة خطة التحسين'
    )
    submission_date = models.DateField(auto_now_add=True, verbose_name='تاريخ تسليم الخطة')
    implementation_timeframe = models.CharField(max_length=100, verbose_name='الفترة الزمنية لتنفيذ الخطة')
    corrective_actions_matrix = models.TextField(verbose_name='مصفوفة معالجة الملاحظات ونقاط التحسين')
    budget_allocated = models.CharField(max_length=100, blank=True, verbose_name='الميزانية التقديرية للتحسين')
    is_approved_by_council = models.BooleanField(default=False, verbose_name='معتمدة رسمياً من المجلس')
    approval_notes = models.TextField(blank=True, verbose_name='ملاحظات وتوجيهات المجلس على الخطة')

    # Secretariat Review Fields
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_improvement_plans',
        verbose_name='مقدم الخطة'
    )
    submitted_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ووقت التقديم')
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_improvement_plans',
        verbose_name='المراجع الفني (الأمانة)'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ووقت المراجعة الفنية')
    secretariat_review_notes = models.TextField(blank=True, verbose_name='ملاحظات ومخرجات المراجعة الفنية للأمانة')

    # Council Decision Fields
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='decided_improvement_plans',
        verbose_name='المسؤول المعتمد بقرار المجلس'
    )
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ قرار المجلس')

    class Meta:
        verbose_name = 'خطة تحسين مستمر'
        verbose_name_plural = 'خطط التحسين المستمر'

    def __str__(self):
        return f"خطة تحسين: {self.plan_title} ({self.get_status_display()})"

    @property
    def is_editable_by_institution(self):
        """Institution can edit only while in DRAFT or NEEDS_REVISION states."""
        return self.status in [self.PlanStatus.DRAFT, self.PlanStatus.NEEDS_REVISION]


class AnnualMonitoringReport(models.Model):
    class ReviewStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة قيد الإعداد'
        SUBMITTED = 'SUBMITTED', 'مقدم وبانتظار المراجعة'
        UNDER_REVIEW = 'UNDER_REVIEW', 'قيد المراجعة الفنية من الأمانة'
        NEEDS_CORRECTION = 'NEEDS_CORRECTION', 'ملاحظات ومعاد للمؤسسة للتعديل والتوضيح'
        RESUBMITTED = 'RESUBMITTED', 'معاد تسليمه بعد التعديل'
        TECHNICALLY_ACCEPTED = 'TECHNICALLY_ACCEPTED', 'مقبول فنياً من الأمانة ومرفوع للمجلس'
        REFERRED_TO_COUNCIL = 'REFERRED_TO_COUNCIL', 'معروض على مجلس الإدارة'
        SATISFACTORY = 'SATISFACTORY', 'مستوفٍ ومعتمد من المجلس (استمرار سريان الاعتماد)'
        TRIGGER_SITE_AUDIT = 'TRIGGER_SITE_AUDIT', 'يتطلب تنفيذ زيارة استطلاعية تحققية'
        ACTION_REQUIRED = 'ACTION_REQUIRED', 'توجيه إنذار أو اشتراطات تصحيحية من المجلس'

    decision = models.ForeignKey(
        'decisions.AccreditationDecision',
        on_delete=models.CASCADE,
        related_name='annual_reports',
        verbose_name='وثيقة الاعتماد'
    )
    year_number = models.PositiveIntegerField(default=1, verbose_name='رقم سنة المتابعة (1، 2، 3، 4)')
    reporting_period = models.CharField(max_length=50, verbose_name='فترة التقرير (مثلاً 2026 / 2027)')
    submission_date = models.DateField(auto_now_add=True, verbose_name='تاريخ الرفع')
    progress_summary = models.TextField(verbose_name='ملخص التقدم المحرز في تنفيذ توصيات الاعتماد')
    quality_improvements_achieved = models.TextField(verbose_name='أبرز التحسينات المضافة على البنية والعمليات الأكاديمية')
    report_file = models.FileField(upload_to='surveillance/reports/%Y/', blank=True, null=True, verbose_name='ملف التقرير السنوي المرفق')
    review_status = models.CharField(
        max_length=30,
        choices=ReviewStatus.choices,
        default=ReviewStatus.UNDER_REVIEW,
        verbose_name='حالة تقييم المجلس للتقرير'
    )
    council_feedback_comments = models.TextField(blank=True, verbose_name='ملاحظات ومخرجات مراجعة المجلس')

    # Secretariat Follow-up Fields
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_annual_reports',
        verbose_name='مقدم التقرير'
    )
    secretariat_review_comments = models.TextField(blank=True, verbose_name='ملاحظات المراجعة الفنية للأمانة')
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_annual_reports',
        verbose_name='المراجع الفني (الأمانة)'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ المراجعة الفنية')
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ قرار المجلس')

    class Meta:
        verbose_name = 'تقرير متابعة سنوي'
        verbose_name_plural = 'تقارير المتابعة السنوية'
        ordering = ['decision', 'year_number']

    def __str__(self):
        return f"تقرير المتابعة السنوي ({self.year_number}) - {self.reporting_period} ({self.get_review_status_display()})"

    @property
    def is_editable_by_institution(self):
        """Institution can edit only while in DRAFT or NEEDS_CORRECTION states."""
        return self.review_status in [self.ReviewStatus.DRAFT, self.ReviewStatus.NEEDS_CORRECTION]


class SurveillanceVisit(models.Model):
    class VisitReason(models.TextChoices):
        ROUTINE = 'ROUTINE', 'زيارة متابعة دورية عادية'
        CONDITIONAL_FOLLOWUP = 'CONDITIONAL_FOLLOWUP', 'زيارة استطلاعية للتحقق من إزالة شروط الاعتماد المشروط'
        EXCEPTIONAL = 'EXCEPTIONAL', 'زيارة استطلاعية استثنائية طارئة'

    class ComplianceStatus(models.TextChoices):
        MAINTAINED = 'MAINTAINED', 'محافظ على معايير الجودة والاعتماد'
        CONDITIONAL_COMPLIED = 'CONDITIONAL_COMPLIED', 'تم استيفاء الشروط والترقية للاعتماد الكامل'
        WARNING_ISSUED = 'WARNING_ISSUED', 'وجود تراجع ملحوظ وتوجيه إنذار لتصحيح المسار'
        REVOCATION_RECOMMENDED = 'REVOCATION_RECOMMENDED', 'قصور فادح والتوصية بسحب/تعليق وثيقة الاعتماد'

    class VisitStatus(models.TextChoices):
        ASSIGNED = 'ASSIGNED', 'مكلف ومجدول'
        IN_PROGRESS = 'IN_PROGRESS', 'قيد المعاينة الميدانية'
        REPORT_SUBMITTED = 'REPORT_SUBMITTED', 'تم تسليم تقرير المحكمين للأمانة'
        COMPLETED = 'COMPLETED', 'مكتمل ومعتمد بقرار المجلس'

    decision = models.ForeignKey(
        'decisions.AccreditationDecision',
        on_delete=models.CASCADE,
        related_name='surveillance_visits',
        verbose_name='وثيقة الاعتماد الميداني'
    )
    visit_type = models.CharField(
        max_length=30,
        choices=VisitReason.choices,
        default=VisitReason.ROUTINE,
        verbose_name='نوع الزيارة الاستطلاعية'
    )
    status = models.CharField(
        max_length=30,
        choices=VisitStatus.choices,
        default=VisitStatus.ASSIGNED,
        verbose_name='حالة الزيارة والتكليف'
    )
    visit_date = models.DateField(verbose_name='تاريخ الزيارة')
    scope_and_deliverables = models.TextField(blank=True, verbose_name='نطاق التكليف والمخرجات المطلوبة من المحكمين')
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='initiated_surveillance_visits',
        verbose_name='المسؤول المكلف (الأمانة)'
    )
    auditors = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='surveillance_audits',
        verbose_name='المحكمون والخبراء المكلفون بالزيارة'
    )
    coi_declared_by = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='surveillance_coi_declarations',
        verbose_name='المحكمون الذين وقعوا إقرار النزاهة والحياد'
    )

    # Reviewer deliverables & report
    field_audit_report = models.TextField(verbose_name='تقرير ونتائج المعاينة الميدانية الاستطلاعية')
    findings_verified_progress = models.TextField(blank=True, verbose_name='التقدم المحرز الذي تم التحقق منه واقعياً')
    remaining_gaps = models.TextField(blank=True, verbose_name='الفجوات ونقاط القصور المتبقية')
    supporting_evidence_notes = models.TextField(blank=True, verbose_name='ملاحظات التحقق من الأدلة والشواهد الميدانية')
    compliance_result = models.CharField(
        max_length=35,
        choices=ComplianceStatus.choices,
        default=ComplianceStatus.MAINTAINED,
        verbose_name='نتيجة الزيارة الاستطلاعية'
    )
    recommendations_to_council = models.TextField(verbose_name='التوصيات المرفوعة إلى مجلس الإدارة')
    secretariat_review_notes = models.TextField(blank=True, verbose_name='مراجعة الأمانة لتقرير المحكمين')
    created_at = models.DateTimeField(default=timezone.now, verbose_name='تاريخ إنشاء التكليف')

    class Meta:
        verbose_name = 'زيارة استطلاعية ومتابعة'
        verbose_name_plural = 'الزيارات الاستطلاعية والمتابعة'
        ordering = ['-visit_date']

    def __str__(self):
        return f"زيارة استطلاعية ({self.get_visit_type_display()}) بتاريخ {self.visit_date} ({self.get_status_display()})"


class CorrectiveActionItem(models.Model):
    class ActionStatus(models.TextChoices):
        NOT_STARTED = 'NOT_STARTED', 'لم يبدأ بعد'
        IN_PROGRESS = 'IN_PROGRESS', 'قيد التنفيذ'
        SUBMITTED_FOR_REVIEW = 'SUBMITTED_FOR_REVIEW', 'مرفوع للمراجعة الفنية'
        VERIFIED_AND_ACCEPTED = 'VERIFIED_AND_ACCEPTED', 'تم التحقق والقبول بنجاح'
        OVERDUE = 'OVERDUE', 'متأخر عن الموعد المحدد'

    plan = models.ForeignKey(
        ContinuousImprovementPlan,
        on_delete=models.CASCADE,
        related_name='action_items',
        verbose_name='خطة التحسين المستمر'
    )
    deficiency_title = models.CharField(max_length=255, verbose_name='الملاحظة أو القصور المطلوب معالجته')
    corrective_activity = models.TextField(verbose_name='الإجراء التصحيحي / النشاط التطويري')
    responsible_person = models.CharField(max_length=150, verbose_name='المسؤول المباشر عن التنفيذ')
    department = models.CharField(max_length=150, blank=True, verbose_name='الجهة / القسم المسؤول عن التنفيذ')
    due_date = models.DateField(verbose_name='تاريخ الاستحقاق والإنجاز')
    kpi_measure = models.CharField(max_length=255, verbose_name='مؤشر قياس التحقق من الإنجاز')
    evidence_document = models.FileField(
        upload_to='surveillance/corrective_evidence/%Y/',
        blank=True,
        null=True,
        verbose_name='الشاهد أو الوثيقة الثبوتية للمعالجة'
    )
    status = models.CharField(
        max_length=30,
        choices=ActionStatus.choices,
        default=ActionStatus.IN_PROGRESS,
        verbose_name='حالة الإجراء'
    )
    secretariat_verification_notes = models.TextField(blank=True, verbose_name='ملاحظات تحقق الأمانة')
    council_verification_notes = models.TextField(blank=True, verbose_name='ملاحظات تحقق المجلس')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'بند إجراء تصحيحي'
        verbose_name_plural = 'بنود الإجراءات التصحيحية'
        ordering = ['due_date']

    def __str__(self):
        return f"{self.deficiency_title} ({self.get_status_display()})"


class ImprovementPlanEvidence(models.Model):
    plan = models.ForeignKey(
        ContinuousImprovementPlan,
        on_delete=models.CASCADE,
        related_name='evidences',
        verbose_name='خطة التحسين المستمر'
    )
    action_item = models.ForeignKey(
        CorrectiveActionItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='evidences',
        verbose_name='بند الإجراء التصحيحي المرتبط'
    )
    annual_report = models.ForeignKey(
        AnnualMonitoringReport,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='evidences',
        verbose_name='تقرير المتابعة السنوي المرتبط'
    )
    title = models.CharField(max_length=255, verbose_name='عنوان الوثيقة / الشاهد')
    description = models.TextField(blank=True, verbose_name='شرح محتوى الشاهد')
    evidence_file = models.FileField(upload_to='surveillance/evidences/%Y/', verbose_name='ملف الشاهد المرفق')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_surveillance_evidences',
        verbose_name='المستخدم الرافع'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الرفع')

    class Meta:
        verbose_name = 'شاهد ووثيقة خطة التحسين'
        verbose_name_plural = 'شواهد ووثائق خطط التحسين'
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.title} ({self.plan.plan_title})"


# ==============================================================================
# PHASE 10: UNIFIED 6-STAGE CONTINUOUS IMPROVEMENT & SURVEILLANCE CYCLE
# ==============================================================================

class ImprovementSurveillanceCycle(models.Model):
    """
    Master 6-Stage Continuous Improvement & Surveillance Cycle (دورة التحسين والمتابعة بعد الاعتماد):
      Stage 1: Auto-opened & activated immediately when Chairman signs AccreditationDecision.
      Stage 2: University submits Action Plan -> Secretariat approves -> University submits Periodic Progress Report + Evidences.
      Stage 3: Secretariat Desk Review -> Track A (Return w/ grace deadline) OR Track B (Approve -> Site Visit Stage 4 OR Desk-Only Stage 5).
      Stage 4: Surveillance Site Visit (when needed) -> External Evaluator / Auditor submits field verification report.
      Stage 5: Secretariat Comparative Analysis & Closure Report -> Elevated to Council Board.
      Stage 6: Mandatory Council Board Meeting & Secret Voting -> Final Decision (Upgrade/Maintain | Extend w/ Final Warning | Suspend/Revoke + Ministry Notice).
    """
    class Stage(models.TextChoices):
        STAGE_1_OPENED = 'STAGE_1_OPENED', 'المرحلة 1: فتح ملف التحسين وتحديد الفجوات'
        STAGE_2_PLANNING = 'STAGE_2_PLANNING', 'المرحلة 2 (أ): إعداد الخطة التنفيذية للتحسين من الجامعة'
        STAGE_2_PLAN_REVIEW = 'STAGE_2_PLAN_REVIEW', 'المرحلة 2 (أ): الخطة التنفيذية قيد موافقة الأمانة العامة'
        STAGE_2_EXECUTION = 'STAGE_2_EXECUTION', 'المرحلة 2 (ب): التنفيذ الميداني ورفع تقرير التحسين الدوري والشواهد'
        STAGE_3_DESK_REVIEW = 'STAGE_3_DESK_REVIEW', 'المرحلة 3: المراجعة المكتبية لتقرير التحسين لدى الأمانة'
        STAGE_3_NEEDS_REVISION = 'STAGE_3_NEEDS_REVISION', 'المرحلة 3 (مسار أ): معاد للجامعة لاستكمال الأدلة خلال مهلة إضافية'
        STAGE_4_SITE_VISIT = 'STAGE_4_SITE_VISIT', 'المرحلة 4: زيارة التحقق الميدانية (Surveillance Site Visit)'
        STAGE_5_COMPARATIVE_ANALYSIS = 'STAGE_5_COMPARATIVE_ANALYSIS', 'المرحلة 5: التجميع والتحليل المقارن وتقييم مستوى التحسين'
        STAGE_6_BOARD_VOTING = 'STAGE_6_BOARD_VOTING', 'المرحلة 6: مرفوع لمجلس الإدارة للإدراج والتصويت السري'
        STAGE_6_DECIDED = 'STAGE_6_DECIDED', 'المرحلة 6 (مكتمل): صدر القرار النهائي لمجلس الإدارة'

    class FinalOutcome(models.TextChoices):
        UPGRADE_TO_FULL = 'UPGRADE_TO_FULL', 'نجاح التحسين: رفع الشرط والترقية للاعتماد الكامل'
        MAINTAIN_ACCREDITATION = 'MAINTAIN_ACCREDITATION', 'نجاح التحسين: إقرار استمرار سريان الاعتماد وتحديث السجل الوطني'
        EXTEND_WITH_FINAL_WARNING = 'EXTEND_WITH_FINAL_WARNING', 'تقدم جزئي: تمديد مهلة التحسين لفترة أخيرة مع إنذار نهائي'
        SUSPEND_CERTIFICATE = 'SUSPEND_CERTIFICATE', 'إخفاق: تعليق شهادة الاعتماد وتجميدها في السجل الوطني'
        REVOKE_CERTIFICATE = 'REVOKE_CERTIFICATE', 'إخفاق جسيم: سحب وإلغاء الشهادة نهائياً وإخطار وزارة التعليم العالي'

    cycle_number = models.CharField(
        max_length=60,
        unique=True,
        verbose_name='الرقم المرجعي لملف التحسين والمتابعة'
    )
    decision = models.OneToOneField(
        'decisions.AccreditationDecision',
        on_delete=models.CASCADE,
        related_name='surveillance_cycle',
        verbose_name='قرار الاعتماد المرتبط'
    )
    current_stage = models.CharField(
        max_length=40,
        choices=Stage.choices,
        default=Stage.STAGE_2_PLANNING,
        verbose_name='المرحلة الحالية في دورة التحسين'
    )

    # Stage 1: Opening & Schedule
    opened_at = models.DateTimeField(default=timezone.now, verbose_name='تاريخ فتح وتفعيل ملف التحسين')
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='opened_surveillance_cycles',
        verbose_name='المسؤول الفاتح للملف'
    )
    plan_due_date = models.DateField(verbose_name='الموعد النهائي لرفع خطة التحسين التنفيذية')
    reporting_frequency_months = models.PositiveIntegerField(
        default=6,
        verbose_name='دورية تقارير التحسين (بالأشهر: 6 أو 12)'
    )
    next_report_due_date = models.DateField(null=True, blank=True, verbose_name='موعد تقرير الإنجاز الدوري القادم')
    opening_directives = models.TextField(blank=True, verbose_name='توجيهات الأمانة العامة عند فتح الملف')

    # Stage 2 Plan Approval
    plan_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_surveillance_plans',
        verbose_name='المعتمد للخطة التنفيذية (الأمانة)'
    )
    plan_approved_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ موافقة الأمانة على الخطة')
    plan_approval_notes = models.TextField(blank=True, verbose_name='ملاحظات الأمانة على الخطة التنفيذية')

    # Stage 3: Desk Review
    revision_grace_deadline = models.DateField(null=True, blank=True, verbose_name='المهلة الإضافية للاستكمال / التمديد')
    requires_site_visit = models.BooleanField(default=False, verbose_name='يتطلب زيارة تحقق ميدانية (المرحلة 4)')
    desk_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='desk_reviewed_surveillance_cycles',
        verbose_name='مسؤول المراجعة المكتبية (الأمانة)'
    )
    desk_reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ المراجعة المكتبية')
    desk_review_notes = models.TextField(blank=True, verbose_name='ملاحظات وقرار المراجعة المكتبية')

    # Stage 4: Surveillance Site Visit (Optional / Conditional)
    site_visit = models.ForeignKey(
        SurveillanceVisit,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='improvement_cycles',
        verbose_name='زيارة التحقق الميدانية المرتبطة'
    )

    # Stage 6: Mandatory Board Meeting & Secret Voting
    docketed_meeting = models.ForeignKey(
        'decisions.CouncilMeeting',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='surveillance_cycles',
        verbose_name='جلسة مجلس الإدارة المدرج فيها ملف التحسين'
    )
    docketed_agenda_item = models.ForeignKey(
        'decisions.CouncilAgendaItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='surveillance_cycles',
        verbose_name='بند جدول الأعمال المرتبط'
    )
    docketed_ballot = models.ForeignKey(
        'decisions.CouncilBallot',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='surveillance_cycles',
        verbose_name='جلسة التصويت السري المرتبطة'
    )

    # Stage 6 Final Decision Outcome
    final_outcome = models.CharField(
        max_length=35,
        choices=FinalOutcome.choices,
        blank=True,
        verbose_name='القرار النهائي لمجلس الإدارة بشأن التحسين'
    )
    final_decree_number = models.CharField(max_length=120, blank=True, verbose_name='رقم قرار المجلس النهائي')
    final_decision_notes = models.TextField(blank=True, verbose_name='حيثيات وتفاصيل قرار مجلس الإدارة')
    final_decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='decided_surveillance_cycles',
        verbose_name='رئيس المجلس المصدر للقرار النهائي'
    )
    final_decided_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ القرار النهائي')
    extension_count = models.PositiveIntegerField(default=0, verbose_name='عدد مرات التمديد الممنوحة')

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ملف دورة التحسين والمتابعة'
        verbose_name_plural = 'ملفات دورات التحسين والمتابعة (6 مراحل)'
        ordering = ['-opened_at']

    def __str__(self):
        return f"[{self.cycle_number}] {self.decision.application.institution.name} — {self.get_current_stage_display()}"

    @property
    def stage_number(self):
        mapping = {
            self.Stage.STAGE_1_OPENED: 1,
            self.Stage.STAGE_2_PLANNING: 2,
            self.Stage.STAGE_2_PLAN_REVIEW: 2,
            self.Stage.STAGE_2_EXECUTION: 2,
            self.Stage.STAGE_3_DESK_REVIEW: 3,
            self.Stage.STAGE_3_NEEDS_REVISION: 3,
            self.Stage.STAGE_4_SITE_VISIT: 4,
            self.Stage.STAGE_5_COMPARATIVE_ANALYSIS: 5,
            self.Stage.STAGE_6_BOARD_VOTING: 6,
            self.Stage.STAGE_6_DECIDED: 6,
        }
        return mapping.get(self.current_stage, 1)

    @property
    def completion_percentage(self):
        items = list(self.gap_items.all())
        if not items:
            return 0.0
        score = 0.0
        for item in items:
            if item.closure_status == SurveillanceGapItem.ClosureStatus.CLOSED_FULLY:
                score += 100.0
            elif item.closure_status == SurveillanceGapItem.ClosureStatus.CLOSED_PARTIALLY:
                score += 50.0
        return round(score / len(items), 1)

    @property
    def is_board_vote_completed(self):
        """Strict A3 Gate: Stage 6 final decision is allowed ONLY after formal Board Meeting voting is closed & tallied."""
        if not self.docketed_meeting_id or not self.docketed_ballot_id:
            return False
        from apps.decisions.models import CouncilMeeting, CouncilBallot
        return (
            self.docketed_meeting.status in [
                CouncilMeeting.MeetingStatus.COMPLETED,
                CouncilMeeting.MeetingStatus.ADJOURNED,
                CouncilMeeting.MeetingStatus.MINUTES_RATIFIED,
            ]
            and self.docketed_ballot.status == CouncilBallot.BallotStatus.CLOSED
        )


class SurveillanceGapItem(models.Model):
    """
    Structured Gap / Recommendation tracked end-to-end across all 6 stages:
      Stage 1: Created from Council Decision corrective requirements / Secretariat.
      Stage 2a: University defines Action Plan (corrective action, responsible unit, KPI, target date).
      Stage 2b: University uploads new closing evidence & progress notes.
      Stage 4: Field evaluator records on-site verification findings.
      Stage 5: Secretariat classifies closure status (CLOSED_FULLY / CLOSED_PARTIALLY / NOT_CLOSED).
    """
    class Priority(models.TextChoices):
        CRITICAL = 'CRITICAL', 'فجوة حرجة (إلزامية لرفع الشرط)'
        HIGH = 'HIGH', 'أولوية عالية'
        MEDIUM = 'MEDIUM', 'توصية تحسينية متوسطة'

    class ClosureStatus(models.TextChoices):
        PENDING = 'PENDING', 'قيد التنفيذ والمتابعة'
        CLOSED_FULLY = 'CLOSED_FULLY', 'مغلق بالكامل (100%)'
        CLOSED_PARTIALLY = 'CLOSED_PARTIALLY', 'مغلق جزئياً (50%)'
        NOT_CLOSED = 'NOT_CLOSED', 'غير مغلق (0%)'

    cycle = models.ForeignKey(
        ImprovementSurveillanceCycle,
        on_delete=models.CASCADE,
        related_name='gap_items',
        verbose_name='ملف دورة التحسين'
    )
    order_index = models.PositiveIntegerField(default=1, verbose_name='الرقم التسلسلي')
    standard_reference = models.CharField(max_length=200, blank=True, verbose_name='المعيار / المؤشر المرتبط')
    gap_description = models.TextField(verbose_name='وصف الفجوة أو التوصية المطلوب معالجتها')
    priority = models.CharField(
        max_length=20,
        choices=Priority.choices,
        default=Priority.HIGH,
        verbose_name='درجة الأولوية'
    )

    # Stage 2a: University Action Plan
    proposed_corrective_action = models.TextField(blank=True, verbose_name='الإجراء التصحيحي المقترح من الجامعة')
    responsible_unit = models.CharField(max_length=200, blank=True, verbose_name='الجهة / الوحدة المسؤولة داخل الجامعة')
    target_kpi = models.CharField(max_length=255, blank=True, verbose_name='مؤشر قياس الإنجاز')
    target_completion_date = models.DateField(null=True, blank=True, verbose_name='التاريخ المستهدف للإغلاق')

    # Stage 2b: University Execution & Closing Evidence
    university_progress_notes = models.TextField(blank=True, verbose_name='ما تم تنفيذه فعلياً من قِبل الجامعة')
    evidence_title = models.CharField(max_length=255, blank=True, verbose_name='عنوان الشاهد / الوثيقة الدالة على الإغلاق')
    evidence_file = models.FileField(
        upload_to='surveillance/gap_evidences/%Y/',
        blank=True,
        null=True,
        verbose_name='ملف الشاهد الجديد'
    )
    self_reported_percent = models.PositiveIntegerField(default=0, verbose_name='نسبة الإنجاز المقدّرة من الجامعة (%)')

    # Stage 4 Field Verification & Stage 5 Secretariat Closure Score
    field_verification_notes = models.TextField(blank=True, verbose_name='ملاحظات التحقق الميداني (المُقيّم)')
    closure_status = models.CharField(
        max_length=25,
        choices=ClosureStatus.choices,
        default=ClosureStatus.PENDING,
        verbose_name='حالة إغلاق الفجوة (تقييم الأمانة)'
    )
    secretariat_evaluation_notes = models.TextField(blank=True, verbose_name='ملاحظات التحليل المقارن للأمانة')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'بند فجوة وتوصية تحسين'
        verbose_name_plural = 'قائمة الفجوات والتوصيات (دورة التحسين)'
        ordering = ['order_index', 'id']

    def __str__(self):
        return f"فجوة #{self.order_index} ({self.get_closure_status_display()})"


class ImprovementProgressReport(models.Model):
    """
    Stage 2b Periodic Improvement Progress Report (تقرير التحسين الدوري) submitted by University
    and desk-reviewed by Secretariat in Stage 3.
    """
    class DeskStatus(models.TextChoices):
        SUBMITTED = 'SUBMITTED', 'مُرسل بانتظار المراجعة المكتبية للأمانة'
        RETURNED_FOR_EVIDENCE = 'RETURNED_FOR_EVIDENCE', 'مسار أ: معاد للجامعة لاستكمال الشواهد'
        APPROVED_FOR_SITE_VISIT = 'APPROVED_FOR_SITE_VISIT', 'مسار ب: معتمد مكتبياً ويتطلب زيارة تحقق ميدانية'
        APPROVED_DESK_ONLY = 'APPROVED_DESK_ONLY', 'مسار ب: معتمد مكتبياً (يُكتفى بالفحص المكتبي)'

    cycle = models.ForeignKey(
        ImprovementSurveillanceCycle,
        on_delete=models.CASCADE,
        related_name='progress_reports',
        verbose_name='ملف دورة التحسين'
    )
    report_number = models.PositiveIntegerField(default=1, verbose_name='رقم التقرير الدوري')
    reporting_period = models.CharField(max_length=120, verbose_name='فترة التقرير الدوري')
    executive_summary = models.TextField(verbose_name='ملخص الإنجاز المحرز في إغلاق الفجوات')
    key_achievements = models.TextField(blank=True, verbose_name='أبرز التحسينات والأدلة الجديدة')
    challenges_notes = models.TextField(blank=True, verbose_name='التحديات والمبررات إن وُجدت')
    attachment = models.FileField(
        upload_to='surveillance/progress_reports/%Y/',
        blank=True,
        null=True,
        verbose_name='ملف تقرير التحسين والشواهد المجمع'
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_improvement_progress_reports',
        verbose_name='مُقدّم التقرير (الجامعة)'
    )
    submitted_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الإرسال')
    desk_status = models.CharField(
        max_length=30,
        choices=DeskStatus.choices,
        default=DeskStatus.SUBMITTED,
        verbose_name='نتيجة المراجعة المكتبية'
    )
    secretariat_notes = models.TextField(blank=True, verbose_name='ملاحظات لجنة المتابعة الفنية بالأمانة')

    class Meta:
        verbose_name = 'تقرير تحسين دوري'
        verbose_name_plural = 'تقارير التحسين الدورية'
        ordering = ['-submitted_at']

    def __str__(self):
        return f"تقرير التحسين الدوري #{self.report_number} ({self.reporting_period})"


class SurveillanceClosureReport(models.Model):
    """
    Stage 5 Comparative Analysis & Gap Closure Evaluation Report (تقرير تقييم مستوى التحسين وإغلاق الفجوات)
    compiled by Secretariat (merging University reports + Surveillance Site Visit) and elevated to Council Board.
    """
    cycle = models.OneToOneField(
        ImprovementSurveillanceCycle,
        on_delete=models.CASCADE,
        related_name='closure_report',
        verbose_name='ملف دورة التحسين'
    )
    report_code = models.CharField(max_length=60, unique=True, verbose_name='الرقم المرجعي لتقرير مستوى التحسين')
    overall_closure_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        verbose_name='نسبة الإنجاز وإغلاق الفجوات الإجمالية (%)'
    )
    fully_closed_count = models.PositiveIntegerField(default=0, verbose_name='عدد الفجوات المغلقة بالكامل')
    partially_closed_count = models.PositiveIntegerField(default=0, verbose_name='عدد الفجوات المغلقة جزئياً')
    not_closed_count = models.PositiveIntegerField(default=0, verbose_name='عدد الفجوات غير المغلقة')
    comparative_analysis_summary = models.TextField(verbose_name='خلاصة التحليل المقارن لتقارير الجامعة والزيارة الميدانية')
    site_visit_integration_notes = models.TextField(blank=True, verbose_name='دمج نتائج زيارة التحقق الميدانية')
    secretariat_recommendation = models.CharField(
        max_length=35,
        choices=ImprovementSurveillanceCycle.FinalOutcome.choices,
        default=ImprovementSurveillanceCycle.FinalOutcome.MAINTAIN_ACCREDITATION,
        verbose_name='توصية الأمانة العامة لمجلس الإدارة'
    )
    recommendation_justification = models.TextField(verbose_name='مسوغات وحيثيات التوصية المرفوعة للمجلس')
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prepared_surveillance_closure_reports',
        verbose_name='مُعد تقرير مستوى التحسين (الأمانة)'
    )
    elevated_to_board_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرفع لمجلس الإدارة')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تقرير تقييم مستوى التحسين وإغلاق الفجوات'
        verbose_name_plural = 'تقارير تقييم مستوى التحسين (المرحلة 5)'
        ordering = ['-updated_at']

    def __str__(self):
        return f"[{self.report_code}] نسبة الإغلاق {self.overall_closure_percent}%"
