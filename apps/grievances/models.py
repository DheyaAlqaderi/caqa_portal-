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
        SUBMITTED = 'SUBMITTED', 'تم قيد وتقديم الطعن رسمياً'
        UNDER_LEGAL_REVIEW = 'UNDER_LEGAL_REVIEW', 'قيد الفحص القانوني الشكلي'
        FORMALLY_REJECTED = 'FORMALLY_REJECTED', 'مرفوض شكلاً (فوات الميعاد أو انعدام الصفة)'
        FORMALLY_ACCEPTED = 'FORMALLY_ACCEPTED', 'مقبول شكلاً ومحال لتشكيل اللجنة'
        COMMITTEE_ASSIGNED = 'COMMITTEE_ASSIGNED', 'تم تشكيل لجنة التظلمات المستقلة'
        UNDER_COMMITTEE_INVESTIGATION = 'UNDER_COMMITTEE_INVESTIGATION', 'قيد فحص وتحقيق لجنة التظلمات'
        COMMITTEE_REPORT_SUBMITTED = 'COMMITTEE_REPORT_SUBMITTED', 'تم إيداع تقرير وتوصية اللجنة المستقلة'
        REFERRED_TO_COUNCIL = 'REFERRED_TO_COUNCIL', 'محال إلى مجلس الإدارة للبت والمداولة'
        FINAL_UPHELD = 'FINAL_UPHELD', 'قرار نهائي: رفض التظلم وتأييد قرار المجلس السابق'
        FINAL_OVERTURNED_GRANTED = 'FINAL_OVERTURNED_GRANTED', 'قرار نهائي: قبول التظلم موضوعاً ومنح/تعديل الاعتماد'
        FINAL_OVERTURNED_REEVALUATE = 'FINAL_OVERTURNED_REEVALUATE', 'قرار نهائي: قبول التظلم وإعادة التقييم بفريق جديد'

    # State Machine Transition Table
    VALID_TRANSITIONS = {
        'DRAFT': ['SUBMITTED'],
        'SUBMITTED': ['UNDER_LEGAL_REVIEW'],
        'UNDER_LEGAL_REVIEW': ['FORMALLY_REJECTED', 'FORMALLY_ACCEPTED'],
        'FORMALLY_REJECTED': [],  # End state (Formally dismissed)
        'FORMALLY_ACCEPTED': ['COMMITTEE_ASSIGNED'],
        'COMMITTEE_ASSIGNED': ['UNDER_COMMITTEE_INVESTIGATION'],
        'UNDER_COMMITTEE_INVESTIGATION': ['COMMITTEE_REPORT_SUBMITTED'],
        'COMMITTEE_REPORT_SUBMITTED': ['REFERRED_TO_COUNCIL'],
        'REFERRED_TO_COUNCIL': ['FINAL_UPHELD', 'FINAL_OVERTURNED_GRANTED', 'FINAL_OVERTURNED_REEVALUATE'],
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
    status = models.CharField(
        max_length=35,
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

    # Council Final Ruling Fields
    final_decree_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='رقم قرار المجلس للبت في التظلم'
    )
    final_resolution_notes = models.TextField(
        blank=True,
        verbose_name='حيثيات ومنطوق الحكم النهائي الصادر عن المجلس'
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
        verbose_name='تاريخ رفع التقرير النهائي للمجلس'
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
