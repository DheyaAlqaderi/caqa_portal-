import uuid
from datetime import date, timedelta
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.core.exceptions import ValidationError


class GrievanceAppeal(models.Model):
    """
    Sovereign Registry Model for Grievance & Appeal Petitions (سجل التظلمات والطعون الأكاديمية)
    Strictly tenant-isolated to Institution, initiated exclusively by UNIVERSITY_PRESIDENT.
    """

    class GroundCategory(models.TextChoices):
        STANDARD_MISAPPLICATION = 'STANDARD_MISAPPLICATION', 'تطبيق خاطئ أو تعسفي لمعايير الاعتماد الوطنية'
        OMITTED_EVIDENCE = 'OMITTED_EVIDENCE', 'إغفال شواهد أو أدلة جوهرية مقدمة من المؤسسة'
        PROCEDURAL_VIOLATION = 'PROCEDURAL_VIOLATION', 'مخالفة إجرائية جوهرية في أعمال الفحص المكتبي أو الميداني'
        REVIEWER_CONFLICT_OF_INTEREST = 'REVIEWER_CONFLICT_OF_INTEREST', 'وجود تعارض مصالح غير مفصح عنه لدى فريق المراجعة'

    class AppealStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة عريضة طعن'
        SUBMITTED = 'SUBMITTED', 'تم قيد وتقديم الطعن لدى سكرتارية الأمانة'
        SENT_TO_LEGAL = 'SENT_TO_LEGAL', 'محال من السكرتارية لمدير عام الشؤون القانونية'
        UNDER_LEGAL_REVIEW = 'UNDER_LEGAL_REVIEW', 'قيد الفحص القانوني الشكلي والتوقيع'
        LEGAL_SIGNED_RETURNED_SEC = 'LEGAL_SIGNED_RETURNED_SEC', 'موقّع من الشؤون القانونية — عاد لسكرتارية الأمانة'
        SENT_TO_SECGEN = 'SENT_TO_SECGEN', 'مرسل من السكرتارية إلى أمين عام الأمانة العامة'
        SENT_TO_CHAIRMAN = 'SENT_TO_CHAIRMAN', 'مرفوع من الأمين العام إلى رئيس المجلس لتشكيل اللجنة'
        FORMALLY_REJECTED = 'FORMALLY_REJECTED', 'مرفوض شكلاً (عدم استيفاء اللوائح أو الميعاد أو الصفة)'
        FORMALLY_ACCEPTED = 'FORMALLY_ACCEPTED', 'مقبول شكلاً ومحال لتشكيل اللجنة'
        COMMITTEE_ASSIGNED = 'COMMITTEE_ASSIGNED', 'تم تشكيل لجنة التظلم من أعضاء المجلس — بانتظار قبول وتوقيع النزاهة'
        COI_COMPLETED_AWAITING_DOSSIER = 'COI_COMPLETED_AWAITING_DOSSIER', 'اكتمل توقيع النزاهة — بانتظار إرسال ملفات التقييم للجنة'
        UNDER_COMMITTEE_INVESTIGATION = 'UNDER_COMMITTEE_INVESTIGATION', 'تم تسليم ملفات التقييم — قيد فحص وتحقيق لجنة التظلم'
        COMMITTEE_REPORT_PENDING_LEGAL = 'COMMITTEE_REPORT_PENDING_LEGAL', 'تقرير لجنة التظلم بانتظار توقيع مدير عام الشؤون القانونية'
        COMMITTEE_REPORT_SUBMITTED = 'COMMITTEE_REPORT_SUBMITTED', 'تقرير لجنة التظلم موقّع قانونياً ومرفوع لرئيس المجلس'
        REFERRED_TO_COUNCIL = 'REFERRED_TO_COUNCIL', 'مدرج في جلسة تصويت رسمية لمجلس الإدارة'
        RULING_PENDING_LEGAL_SIGN = 'RULING_PENDING_LEGAL_SIGN', 'صدر قرار التظلم — بانتظار توقيع الشؤون القانونية والإرسال للجامعة'
        FINAL_UPHELD = 'FINAL_UPHELD', 'قرار نهائي موقّع ومنفذ: رفض التظلم وتأييد قرار المجلس السابق'
        FINAL_OVERTURNED_GRANTED = 'FINAL_OVERTURNED_GRANTED', 'قرار نهائي موقّع ومنفذ: قبول التظلم موضوعاً ومنح/تعديل الاعتماد'
        FINAL_OVERTURNED_REEVALUATE = 'FINAL_OVERTURNED_REEVALUATE', 'قرار نهائي موقّع ومنفذ: قبول التظلم وإعادة التقييم بفريق جديد'

    class FinanceClearanceStatus(models.TextChoices):
        PENDING = 'PENDING', 'بانتظار مراجعة وإخلاء الشؤون المالية'
        CLEARED = 'CLEARED', 'تم التحقق وإصدار سند الإخلاء المالي'
        REJECTED = 'REJECTED', 'ملاحظات مالية / سند غير مطابق'

    class RefundStatus(models.TextChoices):
        NOT_APPLICABLE = 'NOT_APPLICABLE', 'لا ينطبق (لم يصدر توجيه استرداد)'
        PENDING_REFUND = 'PENDING_REFUND', 'موجّه للمالية بإرجاع رسوم التظلم للجامعة'
        REFUNDED = 'REFUNDED', 'تم إرجاع رسوم التظلم لرئيس الجامعة'

    # State Machine Transition Table
    VALID_TRANSITIONS = {
        'DRAFT': ['SUBMITTED'],
        'SUBMITTED': ['SENT_TO_LEGAL', 'UNDER_LEGAL_REVIEW'],
        'SENT_TO_LEGAL': ['UNDER_LEGAL_REVIEW', 'LEGAL_SIGNED_RETURNED_SEC', 'FORMALLY_REJECTED'],
        'UNDER_LEGAL_REVIEW': ['LEGAL_SIGNED_RETURNED_SEC', 'FORMALLY_REJECTED', 'FORMALLY_ACCEPTED'],
        'LEGAL_SIGNED_RETURNED_SEC': ['SENT_TO_SECGEN', 'FORMALLY_ACCEPTED'],
        'SENT_TO_SECGEN': ['SENT_TO_CHAIRMAN', 'FORMALLY_ACCEPTED'],
        'SENT_TO_CHAIRMAN': ['COMMITTEE_ASSIGNED', 'FORMALLY_ACCEPTED'],
        'FORMALLY_REJECTED': [],  # End state (Formally dismissed)
        'FORMALLY_ACCEPTED': ['SENT_TO_SECGEN', 'SENT_TO_CHAIRMAN', 'COMMITTEE_ASSIGNED'],
        'COMMITTEE_ASSIGNED': ['COI_COMPLETED_AWAITING_DOSSIER', 'UNDER_COMMITTEE_INVESTIGATION'],
        'COI_COMPLETED_AWAITING_DOSSIER': ['UNDER_COMMITTEE_INVESTIGATION'],
        'UNDER_COMMITTEE_INVESTIGATION': ['COMMITTEE_REPORT_PENDING_LEGAL', 'COMMITTEE_REPORT_SUBMITTED'],
        'COMMITTEE_REPORT_PENDING_LEGAL': ['COMMITTEE_REPORT_SUBMITTED', 'REFERRED_TO_COUNCIL'],
        'COMMITTEE_REPORT_SUBMITTED': ['REFERRED_TO_COUNCIL'],
        'REFERRED_TO_COUNCIL': [
            'RULING_PENDING_LEGAL_SIGN',
            'FINAL_UPHELD',
            'FINAL_OVERTURNED_GRANTED',
            'FINAL_OVERTURNED_REEVALUATE',
        ],
        'RULING_PENDING_LEGAL_SIGN': [
            'FINAL_UPHELD',
            'FINAL_OVERTURNED_GRANTED',
            'FINAL_OVERTURNED_REEVALUATE',
        ],
        'FINAL_UPHELD': [],  # End state
        'FINAL_OVERTURNED_GRANTED': [],  # End state
        'FINAL_OVERTURNED_REEVALUATE': [],  # End state
    }

    grievance_number = models.CharField(
        max_length=50,
        unique=True,
        db_index=True,
        verbose_name='الرقم المرجعي الرسمي لقيد التظلم'
    )
    institution = models.ForeignKey(
        'institutions.Institution',
        on_delete=models.CASCADE,
        related_name='grievance_petitions',
        verbose_name='المؤسسة التعليمية المتظلمة'
    )
    decision = models.ForeignKey(
        'decisions.AccreditationDecision',
        on_delete=models.PROTECT,
        related_name='grievance_appeals',
        verbose_name='قرار الاعتماد المتظلم منه'
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='submitted_grievance_petitions',
        verbose_name='مقدم العريضة (رئيس الجامعة / المفوض القانوني)'
    )
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prepared_grievance_drafts',
        verbose_name='معدّ مسودة العريضة (عميد مركز الجودة أو رئيس الجامعة)'
    )
    submission_date = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name='تاريخ ووقت تقديم الطعن'
    )
    is_within_statutory_deadline = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='استيفاء الميعاد القانوني (خلال 30 يوماً من صدور القرار)'
    )
    days_elapsed_at_submission = models.PositiveIntegerField(
        default=0,
        verbose_name='عدد الأيام المنقضية منذ إعلان القرار'
    )
    ground_category = models.CharField(
        max_length=40,
        choices=GroundCategory.choices,
        verbose_name='التصنيف القانوني والموضوعي لأوجه الطعن'
    )
    petition_summary = models.TextField(
        verbose_name='ملخص أسباب ومسوغات عريضة التظلم'
    )
    petition_document = models.FileField(
        upload_to='grievances/petitions/%Y/',
        verbose_name='وثيقة عريضة الطعن الموقعة والمختومة (PDF)'
    )
    supporting_evidence_zip = models.FileField(
        upload_to='grievances/evidence/%Y/',
        blank=True,
        null=True,
        verbose_name='ملف الشواهد والمستندات المؤيدة الإضافي (ZIP / PDF)'
    )
    fee_receipt_document = models.FileField(
        upload_to='grievances/fees/%Y/',
        verbose_name='إشعار / سند سداد الرسوم القانونية لنظر التظلم'
    )
    # Financial Schedule, Clearance & Refund Workflow
    fee_schedule = models.ForeignKey(
        'operations.FeeSchedule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='grievance_appeals',
        verbose_name='بند رسوم التظلم وفق اللائحة المالية'
    )
    fee_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='قيمة رسم التظلم وفق اللائحة المالية (ر.ي)'
    )
    fee_receipt_number = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='رقم سند/إشعار سداد رسوم التظلم'
    )
    finance_clearance_status = models.CharField(
        max_length=20,
        choices=FinanceClearanceStatus.choices,
        default=FinanceClearanceStatus.PENDING,
        db_index=True,
        verbose_name='حالة سند الإخلاء المالي للتظلم'
    )
    finance_clearance_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='رقم سند الإخلاء المالي للتظلم'
    )
    finance_cleared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cleared_grievance_fees',
        verbose_name='المسؤول المالي المعتمد للإخلاء (مدير عام الشؤون المالية)'
    )
    finance_cleared_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ إصدار سند الإخلاء المالي'
    )
    finance_clearance_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات التحقق والإخلاء المالي للتظلم'
    )
    refund_status = models.CharField(
        max_length=25,
        choices=RefundStatus.choices,
        default=RefundStatus.NOT_APPLICABLE,
        db_index=True,
        verbose_name='حالة إرجاع رسوم التظلم للجامعة'
    )
    refund_ordered_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ توجيه إرجاع الرسوم للمالية'
    )
    refund_ordered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ordered_grievance_refunds',
        verbose_name='الجهة الموجهة بإرجاع الرسوم'
    )
    refund_processed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='processed_grievance_refunds',
        verbose_name='المسؤول المالي المنفذ لإرجاع الرسوم'
    )
    refund_processed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ إرجاع الرسوم للجامعة'
    )
    refund_voucher_number = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='رقم سند صرف / إرجاع رسوم التظلم'
    )
    refund_voucher_document = models.FileField(
        upload_to='grievances/refunds/%Y/',
        null=True,
        blank=True,
        verbose_name='مرفق سند إرجاع رسوم التظلم (PDF / صورة)'
    )
    refund_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات وتفاصيل إرجاع رسوم التظلم'
    )

    # Strict Routing Chain: Secretariat -> Legal -> Secretariat -> SecGen -> Chairman
    sec_forwarded_legal_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='محيل التظلم من السكرتارية للقانونية'
    )
    sec_forwarded_legal_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإحالة للقانونية')
    sec_forwarded_secgen_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='محيل التظلم من السكرتارية للأمين العام'
    )
    sec_forwarded_secgen_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإحالة للأمين العام')
    secgen_elevated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='الأمين العام الرافع لرئيس المجلس'
    )
    secgen_elevated_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرفع لرئيس المجلس')
    secgen_elevation_memo = models.TextField(blank=True, verbose_name='مذكرة الأمين العام للرفع لرئيس المجلس')

    # Explicit Dispatch of Complete Evaluation Dossier to Grievance Committee (after COI)
    dossier_dispatched_to_committee = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='تم إرسال حزمة التقييم الكاملة (التظلم + الذاتي + الخارجي + القرار) للجنة'
    )
    dossier_dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dispatched_grievance_dossiers',
        verbose_name='مرسل حزمة التقييم للجنة (رئيس المجلس أو الأمين العام)'
    )
    dossier_dispatched_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال حزمة التقييم للجنة')
    dossier_dispatch_notes = models.TextField(blank=True, verbose_name='توجيهات إرسال الملفات للجنة')

    # Formal Council Voting Session Binding (CouncilMeeting + Agenda + Ballot)
    docketed_meeting = models.ForeignKey(
        'decisions.CouncilMeeting',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='docketed_grievances',
        verbose_name='جلسة مجلس الإدارة المدرج فيها التظلم'
    )
    docketed_agenda_item = models.ForeignKey(
        'decisions.CouncilAgendaItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='docketed_grievances',
        verbose_name='بند جدول الأعمال المرتبط بالتظلم'
    )
    docketed_ballot = models.ForeignKey(
        'decisions.CouncilBallot',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='docketed_grievances',
        verbose_name='صندوق الاقتراع المرتبط بالتظلم في الجلسة'
    )

    status = models.CharField(
        max_length=40,
        choices=AppealStatus.choices,
        default=AppealStatus.DRAFT,
        db_index=True,
        verbose_name='المرحلة الإجرائية الحالية للتظلم'
    )
    is_closed = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='مغلق نهائياً وغير قابل للطعن الإداري'
    )

    # Council Final Ruling Fields + Legal Co-Signature + Official University Dispatch
    final_decree_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='رقم قرار المجلس للبت في التظلم'
    )
    final_resolution_notes = models.TextField(
        blank=True,
        verbose_name='حيثيات ومنطوق الحكم النهائي الصادر عن المجلس'
    )
    proposed_final_status = models.CharField(
        max_length=40,
        blank=True,
        verbose_name='منطوق القرار المعتمد بانتظار توقيع الشؤون القانونية'
    )
    overturn_target_decision_type = models.CharField(
        max_length=35,
        blank=True,
        verbose_name='نوع الاعتماد المعدّل عند قبول التظلم (كامل / مشروط)'
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='finalized_grievance_rulings',
        verbose_name='المعتمد لقرار البت النهائي (رئيس المجلس)'
    )
    resolved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ الفصل والحكم النهائي'
    )
    ruling_legal_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legal_signed_grievance_rulings',
        verbose_name='مدير عام الشؤون القانونية الموقع على القرار النهائي'
    )
    ruling_legal_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ توقيع الشؤون القانونية على قرار التظلم'
    )
    ruling_legal_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات ومصادقة الشؤون القانونية على قرار التظلم'
    )
    ruling_dispatched_to_uni_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='مرسل القرار النهائي الموقع للجامعة'
    )
    ruling_dispatched_to_uni_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ إرسال القرار النهائي الموقع للجامعة'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تظلم وطعن رسمي في قرار الاعتماد'
        verbose_name_plural = 'سجل التظلمات والطعون الرسمية'
        ordering = ['-submission_date']
        indexes = [
            models.Index(fields=['institution', 'status']),
            models.Index(fields=['decision', 'status']),
        ]

    def __str__(self):
        return f"{self.grievance_number} - {self.institution.name} ({self.get_status_display()})"

    @property
    def is_finalized(self):
        return self.status in [
            self.AppealStatus.FORMALLY_REJECTED,
            self.AppealStatus.FINAL_UPHELD,
            self.AppealStatus.FINAL_OVERTURNED_GRANTED,
            self.AppealStatus.FINAL_OVERTURNED_REEVALUATE,
        ]

    @property
    def days_remaining_in_deadline(self):
        """Calculates days remaining from the 30-day statutory limit from decision date."""
        if not self.decision or not self.decision.decision_date:
            return 30
        deadline_date = self.decision.decision_date + timedelta(days=30)
        today = timezone.localdate()
        delta = (deadline_date - today).days
        return delta


class GrievanceLegalReview(models.Model):
    """
    Formal Admissibility Examination by LEGAL_DIRECTOR.
    (الفحص القانوني الشكلي لمذكرات وعرائض التظلمات)
    """

    class Recommendation(models.TextChoices):
        ACCEPT_FORMALLY = 'ACCEPT_FORMALLY', 'قبول التظلم شكلاً واستيفاء كافة الشروط والصفة والميعاد'
        REJECT_FORMALLY = 'REJECT_FORMALLY', 'رفض التظلم شكلاً (عدم استيفاء المواعيد أو انعدام الصفة القانونية)'

    grievance = models.OneToOneField(
        GrievanceAppeal,
        on_delete=models.CASCADE,
        related_name='legal_review',
        verbose_name='عريضة التظلم المحالة'
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='conducted_legal_reviews',
        verbose_name='المستشار القانوني الفاحص (مدير الشؤون القانونية)'
    )
    standing_verified = models.BooleanField(
        default=False,
        verbose_name='التحقق من الصفة القانونية للمتظلم (رئيس الجامعة أو الممثل القانوني المفوض)'
    )
    deadline_verified = models.BooleanField(
        default=False,
        verbose_name='التحقق من قيد الطعن خلال المهلة القانونية (30 يوماً من صدور القرار)'
    )
    documents_complete = models.BooleanField(
        default=False,
        verbose_name='اكتمال الوثائق الإلزامية (العريضة الموقعة وإشعار سداد الرسوم)'
    )
    admissibility_recommendation = models.CharField(
        max_length=30,
        choices=Recommendation.choices,
        verbose_name='الرأي والتوصية القانونية الشكلية'
    )
    legal_notes = models.TextField(
        verbose_name='المذكرة التفسيرية والأسانيد القانونية للفحص الشكلي'
    )
    reviewed_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاريخ تحرير المذكرة القانونية'
    )

    class Meta:
        verbose_name = 'تقرير الفحص القانوني الشكلي للتظلم'
        verbose_name_plural = 'تقارير الفحص القانوني الشكلي'

    def __str__(self):
        return f"فحص شكلي: {self.grievance.grievance_number} ({self.get_admissibility_recommendation_display()})"


class GrievanceCommittee(models.Model):
    """
    Independent Technical & Legal Grievance Review Committee formed by COUNCIL_CHAIRMAN.
    (لجنة التظلمات والطعون المستقلة والمحايدة)
    """

    class CommitteeRecommendation(models.TextChoices):
        REJECT_APPEAL_ON_MERITS = 'REJECT_APPEAL_ON_MERITS', 'رفض الطعن موضوعاً وتأييد قرار المجلس السابق لسلامته'
        OVERTURN_AND_GRANT = 'OVERTURN_AND_GRANT', 'قبول الطعن موضوعاً وإلغاء القرار ومنح / تعديل وثيقة الاعتماد'
        OVERTURN_AND_REEVALUATE = 'OVERTURN_AND_REEVALUATE', 'قبول الطعن موضوعاً وإلغاء القرار وإعادة التقييم بفريق جديد'

    grievance = models.OneToOneField(
        GrievanceAppeal,
        on_delete=models.CASCADE,
        related_name='committee',
        verbose_name='ملف التظلم'
    )
    formed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='formed_grievance_committees',
        verbose_name='المعتمد لتشكيل اللجنة (رئيس المجلس)'
    )
    chairperson = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='chaired_grievance_committees',
        verbose_name='رئيس لجنة التظلمات'
    )
    formed_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاريخ صدور أمر التشكيل'
    )
    coi_declared = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='استيفاء إقرارات النزاهة والحياد لكافة أعضاء اللجنة (COI Gate)'
    )
    coi_declared_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ اكتمال توقيع إقرارات النزاهة'
    )
    committee_report_document = models.FileField(
        upload_to='grievances/reports/%Y/',
        blank=True,
        null=True,
        verbose_name='وثيقة التقرير الفني والمسببات للجنة (PDF)'
    )
    committee_recommendation = models.CharField(
        max_length=35,
        choices=CommitteeRecommendation.choices,
        blank=True,
        verbose_name='التوصية الفنية والموضوعية النهائية للجنة'
    )
    reasoned_opinion = models.TextField(
        blank=True,
        verbose_name='الأسباب الفنية والموضوعية والحيثيات المفصلة للرأي'
    )
    submitted_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ رفع التقرير النهائي للجنة'
    )
    # Legal Director Co-Signature on Committee Report (before elevation to Council Chairman)
    legal_signed = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='تمت مصادقة وتوقيع مدير عام الشؤون القانونية على تقرير اللجنة'
    )
    legal_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legal_signed_committee_reports',
        verbose_name='مدير عام الشؤون القانونية الموقع على تقرير اللجنة'
    )
    legal_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ توقيع الشؤون القانونية على تقرير اللجنة'
    )
    legal_signature_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات ومصادقة الشؤون القانونية على تقرير لجنة التظلم'
    )

    class Meta:
        verbose_name = 'لجنة التظلمات المستقلة'
        verbose_name_plural = 'لجان التظلمات المستقلة'

    def __str__(self):
        return f"لجنة تظلم ({self.grievance.grievance_number}) - برئاسة {self.chairperson.get_full_name() or self.chairperson.username}"


class GrievanceCommitteeMember(models.Model):
    """
    Individual Member of the Independent Grievance Committee with Level 5 COI Gate.
    """

    class MemberRole(models.TextChoices):
        CHAIRPERSON = 'CHAIRPERSON', 'رئيس اللجنة'
        TECHNICAL_EXPERT = 'TECHNICAL_EXPERT', 'خبير جودة وتقييم أكاديمي'
        LEGAL_ADVISOR = 'LEGAL_ADVISOR', 'مستشار قانوني للجنة'
        MEMBER = 'MEMBER', 'عضو محايد'

    committee = models.ForeignKey(
        GrievanceCommittee,
        on_delete=models.CASCADE,
        related_name='members',
        verbose_name='اللجنة التابع لها'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='grievance_committee_memberships',
        verbose_name='العضو المكلف'
    )
    role_in_committee = models.CharField(
        max_length=25,
        choices=MemberRole.choices,
        default=MemberRole.MEMBER,
        verbose_name='الدور في اللجنة'
    )
    coi_signed = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='توقيع إقرار النزاهة وعدم تعارض المصالح الرقمي'
    )
    coi_statement = models.TextField(
        blank=True,
        verbose_name='نص الإقرار الرقمي بعدم وجود مصلحة أو قرابة أو صلة سابقة بالجامعة أو بالتقييم السابق'
    )
    coi_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ ووقت توقيع الإقرار'
    )

    class Meta:
        verbose_name = 'عضو لجنة التظلمات'
        verbose_name_plural = 'أعضاء لجان التظلمات'
        unique_together = ('committee', 'user')

    def __str__(self):
        status = "موقّع" if self.coi_signed else "بانتظار الإقرار"
        return f"{self.user.get_full_name() or self.user.username} ({self.get_role_in_committee_display()} - {status})"


class GrievanceVote(models.Model):
    """
    Council Board Member Vote on Final Grievance Ruling.
    (اقتراع أعضاء مجلس الإدارة على الحكم النهائي في التظلم)
    """

    class VoteChoice(models.TextChoices):
        UPHOLD_ORIGINAL = 'UPHOLD_ORIGINAL', 'تأييد قرار المجلس السابق (رفض الطعن موضوعاً)'
        OVERTURN_GRANT = 'OVERTURN_GRANT', 'قبول الطعن وإلغاء القرار السابق ومنح / تعديل وثيقة الاعتماد'
        OVERTURN_REEVALUATE = 'OVERTURN_REEVALUATE', 'قبول الطعن وإلغاء القرار وإعادة التقييم بلجنة جديدة'

    grievance = models.ForeignKey(
        GrievanceAppeal,
        on_delete=models.CASCADE,
        related_name='council_votes',
        verbose_name='عريضة التظلم'
    )
    voter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='grievance_votes',
        verbose_name='عضو المجلس المقترع'
    )
    vote_choice = models.CharField(
        max_length=30,
        choices=VoteChoice.choices,
        verbose_name='خيار التصويت'
    )
    justification = models.TextField(
        blank=True,
        verbose_name='المسوغات القانونية والأكاديمية للصوت'
    )
    voted_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاريخ ووقت الاقتراع'
    )

    class Meta:
        verbose_name = 'صوت عضو مجلس الإدارة في التظلم'
        verbose_name_plural = 'أصوات أعضاء المجلس في التظلمات'
        unique_together = ('grievance', 'voter')

    def __str__(self):
        return f"صوت {self.voter.username} على {self.grievance.grievance_number}: {self.get_vote_choice_display()}"


class BlacklistedReviewerForApplication(models.Model):
    """
    Disqualification register preventing previous Review Team members from being
    re-assigned when a grievance is remanded for fresh evaluation.
    """
    application = models.ForeignKey(
        'accreditation.AccreditationApplication',
        on_delete=models.CASCADE,
        related_name='blacklisted_reviewers',
        verbose_name='طلب الاعتماد المعني'
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='disqualified_applications',
        verbose_name='المحكم المستبعد'
    )
    grievance = models.ForeignKey(
        GrievanceAppeal,
        on_delete=models.CASCADE,
        related_name='disqualified_reviewers',
        verbose_name='التظلم الذي قضى بالاستبعاد'
    )
    reason = models.TextField(
        default='استبعاد حكمي وقانوني بموجب قرار مجلس الإدارة بقبول الطعن وإعادة التقييم بفريق جديد محايد.',
        verbose_name='سبب الاستبعاد النظامي'
    )
    blacklisted_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاريخ الاستبعاد'
    )

    class Meta:
        verbose_name = 'محكم مستبعد من إعادة التقييم'
        verbose_name_plural = 'سجل المحكمين المستبعدين قانوناً من إعادة التقييم'
        unique_together = ('application', 'reviewer')

    def __str__(self):
        return f"استبعاد {self.reviewer.username} من طلب {self.application.application_number}"
