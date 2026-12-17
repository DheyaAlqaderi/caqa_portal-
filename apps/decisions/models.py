import uuid
import os
from io import BytesIO
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.core.files.base import ContentFile
from django.core.exceptions import PermissionDenied, ValidationError


class CouncilMeeting(models.Model):
    class MeetingType(models.TextChoices):
        ORDINARY = 'ORDINARY', 'جلسة دورية عادية'
        EXTRAORDINARY = 'EXTRAORDINARY', 'جلسة طارئة / استثنائية'

    class MeetingStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة دعوة'
        UNDER_PREPARATION = 'UNDER_PREPARATION', 'قيد الإعداد والتجهيز'
        INVITATIONS_SENT = 'INVITATIONS_SENT', 'وجهت الدعوة للأعضاء'
        IN_SESSION = 'IN_SESSION', 'منعقدة حالياً'
        TEMPORARILY_SUSPENDED = 'TEMPORARILY_SUSPENDED', 'معلقة مؤقتاً'
        ADJOURNED = 'ADJOURNED', 'مكتملة المداولة والاقتراع'
        COMPLETED = 'COMPLETED', 'مكتملة ومنتهية'
        MINUTES_RATIFIED = 'MINUTES_RATIFIED', 'المحضر مصادق عليه رسمياً'
        CANCELLED = 'CANCELLED', 'ملغاة رسمياً'

    ALLOWED_STATUS_TRANSITIONS = {
        'DRAFT': ['UNDER_PREPARATION', 'INVITATIONS_SENT', 'IN_SESSION', 'CANCELLED'],
        'UNDER_PREPARATION': ['DRAFT', 'INVITATIONS_SENT', 'IN_SESSION', 'CANCELLED'],
        'INVITATIONS_SENT': ['IN_SESSION', 'TEMPORARILY_SUSPENDED', 'CANCELLED'],
        'IN_SESSION': ['TEMPORARILY_SUSPENDED', 'ADJOURNED', 'COMPLETED', 'MINUTES_RATIFIED', 'CANCELLED'],
        'TEMPORARILY_SUSPENDED': ['IN_SESSION', 'ADJOURNED', 'CANCELLED'],
        'ADJOURNED': ['IN_SESSION', 'COMPLETED', 'MINUTES_RATIFIED'],
        'COMPLETED': ['MINUTES_RATIFIED'],
        'MINUTES_RATIFIED': [],
        'CANCELLED': [],
    }

    meeting_number = models.CharField(max_length=50, verbose_name='رقم الجلسة / الاجتماع')
    meeting_type = models.CharField(
        max_length=30,
        choices=MeetingType.choices,
        default=MeetingType.ORDINARY,
        verbose_name='نوع الجلسة'
    )
    meeting_date = models.DateField(verbose_name='تاريخ انعقاد الجلسة')
    meeting_time = models.TimeField(null=True, blank=True, verbose_name='وقت بدء الانعقاد')
    end_time = models.TimeField(null=True, blank=True, verbose_name='وقت انتهاء الجلسة')
    location = models.CharField(max_length=150, default='مقر المجلس الرئيسي - صنعاء', verbose_name='مكان الانعقاد')
    meeting_link = models.URLField(blank=True, verbose_name='رابط الاجتماع المرئي الآمن')
    status = models.CharField(
        max_length=30,
        choices=MeetingStatus.choices,
        default=MeetingStatus.INVITATIONS_SENT,
        verbose_name='حالة الجلسة'
    )
    chairperson_name = models.CharField(max_length=150, verbose_name='رئيس الجلسة (رئيس المجلس)')
    chairperson_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='chaired_council_meetings',
        verbose_name='حساب رئيس الجلسة'
    )
    secretary_name = models.CharField(max_length=150, blank=True, verbose_name='اسم أمين سر الجلسة')
    secretary_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='secretaried_council_meetings',
        verbose_name='حساب أمين سر الجلسة'
    )
    attendees = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='attended_council_meetings',
        blank=True,
        verbose_name='أعضاء مجلس الإدارة الحاضرون'
    )
    quorum_required = models.PositiveIntegerField(
        default=5,
        verbose_name='الحد الأدنى للنصاب القانوني اللازم لانعقاد الجلسة'
    )
    use_dynamic_quorum = models.BooleanField(
        default=False,
        verbose_name='احتساب النصاب ديناميكياً وفق أغلبية الأعضاء الفعليين (المادة 6)'
    )
    meeting_agenda = models.TextField(verbose_name='جدول أعمال الجلسة')
    minutes_summary = models.TextField(blank=True, verbose_name='محضر وخلاصة مداولات الجلسة')
    cancellation_reason = models.TextField(blank=True, verbose_name='سبب الإلغاء أو التعليق المؤقت')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'جلسة مجلس الإدارة'
        verbose_name_plural = 'جلسات مجلس الإدارة'
        ordering = ['-meeting_date']

    def __str__(self):
        return f"{self.meeting_number} بتاريخ ({self.meeting_date}) - {self.get_meeting_type_display()}"

    def can_transition_to(self, new_status):
        if new_status == self.status:
            return True
        allowed = self.ALLOWED_STATUS_TRANSITIONS.get(self.status, [])
        return new_status in allowed

    def transition_status(self, new_status, reason=''):
        if not self.can_transition_to(new_status):
            raise ValidationError(
                f"انتقال حالة غير مسموح به للجلسة من ({self.get_status_display()}) إلى ({new_status})."
            )
        self.status = new_status
        if reason:
            self.cancellation_reason = reason
        self.save()

    def active_voting_members_count(self):
        """
        Returns the total number of voting Council members invited to this meeting,
        or currently appointed & active voting members in the system (Article 6).
        Excludes invited experts and guests.
        """
        invited_voting = self.attendances.filter(attendee_category='VOTING_MEMBER').count()
        if invited_voting > 0:
            return invited_voting
        from apps.accounts.models import User
        return User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_CHAIRMAN,
                User.Roles.COUNCIL_VICE_CHAIRMAN,
                User.Roles.BOARD_MEMBER,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        ).count()

    def effective_quorum_required(self):
        """
        According to Article 6 of the Council establishment decree:
        A meeting is valid when a majority (> 50%, i.e., (N // 2) + 1) of its members are present.
        """
        if self.use_dynamic_quorum:
            total = self.active_voting_members_count()
            return (total // 2) + 1 if total > 0 else 1
        return self.quorum_required

    def confirmed_attendance_count(self):
        """
        Returns the number of voting members who either confirmed or actually attended
        and have not withdrawn from the meeting. Strictly excludes guests and experts.
        """
        voting_present = self.attendances.filter(
            attendee_category='VOTING_MEMBER',
            status__in=['CONFIRMED', 'ATTENDED'],
            is_currently_present=True
        ).count()
        if self.attendances.exists():
            return voting_present
        return self.attendees.count()

    def is_quorum_met(self):
        """Validates statutory quorum before opening ballots or finalizing decisions."""
        if self.status == self.MeetingStatus.CANCELLED:
            return False
        return self.confirmed_attendance_count() >= self.effective_quorum_required()


class CouncilMeetingAttendance(models.Model):
    class RSVPStatus(models.TextChoices):
        INVITED = 'INVITED', 'تمت الدعوة'
        CONFIRMED = 'CONFIRMED', 'مؤكد الحضور'
        APOLOGIZED = 'APOLOGIZED', 'معتذر رسمياً'
        ATTENDED = 'ATTENDED', 'حاضر بالجلسة'
        ABSENT = 'ABSENT', 'غائب دون عذر'

    class AttendeeCategory(models.TextChoices):
        VOTING_MEMBER = 'VOTING_MEMBER', 'عضو مجلس إدارة (له حق التصويت)'
        INVITED_EXPERT = 'INVITED_EXPERT', 'خبير أو مختص مدعو (دون حق تصويت - المادة 6)'
        GUEST = 'GUEST', 'ضيف مدعو (دون حق تصويت)'

    class ParticipationMode(models.TextChoices):
        IN_PERSON = 'IN_PERSON', 'حضور فعلي بمقر المجلس'
        ONLINE = 'ONLINE', 'مشاركة مرئية عن بُعد'

    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='attendances',
        verbose_name='جلسة المجلس'
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='council_attendances',
        verbose_name='عضو المجلس / المدعو'
    )
    attendee_category = models.CharField(
        max_length=25,
        choices=AttendeeCategory.choices,
        default=AttendeeCategory.VOTING_MEMBER,
        verbose_name='صفة الحضور والتصويت'
    )
    participation_mode = models.CharField(
        max_length=20,
        choices=ParticipationMode.choices,
        default=ParticipationMode.IN_PERSON,
        verbose_name='آلية المشاركة'
    )
    status = models.CharField(
        max_length=20,
        choices=RSVPStatus.choices,
        default=RSVPStatus.INVITED,
        verbose_name='موقف الحضور'
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_meeting_invitations',
        verbose_name='منشئ الدعوة'
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_meeting_invitations',
        verbose_name='مرسل الدعوة'
    )
    invitation_sent_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ وساعة إرسال الدعوة')
    invitation_read = models.BooleanField(default=False, verbose_name='تم الاطلاع على الدعوة')
    invitation_read_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت الاطلاع على الدعوة')
    confirmed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ وساعة الرد')
    arrival_time = models.TimeField(null=True, blank=True, verbose_name='وقت الوصول للجلسة')
    departure_time = models.TimeField(null=True, blank=True, verbose_name='وقت المغادرة / الانسحاب')
    is_currently_present = models.BooleanField(default=True, verbose_name='متواجد حالياً بالجلسة')
    remarks = models.CharField(max_length=255, blank=True, verbose_name='ملاحظات أو عذر الاعتذار')

    class Meta:
        verbose_name = 'سجل حضور ودعوة عضو المجلس'
        verbose_name_plural = 'سجلات حضور أعضاء المجلس'
        unique_together = ('meeting', 'member')

    def __str__(self):
        return f"{self.member.get_full_name()} - {self.meeting.meeting_number} ({self.get_status_display()})"

    def is_eligible_voter(self):
        """
        Verifies whether this attendee has statutory voting rights in the meeting:
        - Must be a VOTING_MEMBER (not an INVITED_EXPERT or GUEST per Article 6).
        - Must have status CONFIRMED or ATTENDED and be currently present (not withdrawn).
        - User role must be a Board role.
        """
        if self.attendee_category != self.AttendeeCategory.VOTING_MEMBER:
            return False
        if self.status not in [self.RSVPStatus.CONFIRMED, self.RSVPStatus.ATTENDED]:
            return False
        if not self.is_currently_present:
            return False
        from apps.accounts.models import User
        return self.member.role in [
            User.Roles.COUNCIL_CHAIRMAN,
            User.Roles.COUNCIL_VICE_CHAIRMAN,
            User.Roles.BOARD_MEMBER,
        ]


class CouncilAgendaItem(models.Model):
    """
    Independent Agenda Item within a Council Meeting supporting all 12 statutory categories
    and distinct required Council actions.
    """
    class ItemCategory(models.TextChoices):
        INSTITUTIONAL_ACCREDITATION = 'INSTITUTIONAL_ACCREDITATION', '1. طلبات الاعتماد المؤسسي'
        PROGRAM_ACCREDITATION = 'PROGRAM_ACCREDITATION', '2. طلبات الاعتماد البرامجي الأكاديمي'
        EXTERNAL_EVALUATION_REPORT = 'EXTERNAL_EVALUATION_REPORT', '3. تقارير التقييم والمراجعة الخارجية'
        ACCREDITATION_COMMITTEE_REPORT = 'ACCREDITATION_COMMITTEE_REPORT', '4. تقارير لجان الاعتماد المختصة'
        REGULATIONS_BYLAWS = 'REGULATIONS_BYLAWS', '5. اللوائح والأنظمة والأدلة'
        STANDARDS_INDICATORS = 'STANDARDS_INDICATORS', '6. معايير ومؤشرات الاعتماد'
        PLANS_STRATEGIES = 'PLANS_STRATEGIES', '7. الخطط والاستراتيجيات'
        FINANCIAL_ADMIN_REPORT = 'FINANCIAL_ADMIN_REPORT', '8. التقارير المالية والإدارية'
        GRIEVANCE_APPEAL = 'GRIEVANCE_APPEAL', '9. التظلمات والطعون'
        COMMITTEE_FORMATION = 'COMMITTEE_FORMATION', '10. تعيين وتشكيل اللجان'
        SURVEILLANCE_FOLLOWUP = 'SURVEILLANCE_FOLLOWUP', '11. تقارير الرقابة والمتابعة الدورية'
        OTHER_TOPIC = 'OTHER_TOPIC', '12. موضوعات أخرى ضمن اختصاص المجلس'

    class RequiredAction(models.TextChoices):
        APPROVAL = 'APPROVAL', 'إقرار واعتماد نهائي'
        RECOMMENDATION = 'RECOMMENDATION', 'رفع توصية لجهة عليا'
        ASSIGNMENT = 'ASSIGNMENT', 'تكليف إدارة أو لجنة مختصة'
        REFERRAL = 'REFERRAL', 'إحالة لمزيد من الدراسة والمراجعة'
        POSTPONEMENT = 'POSTPONEMENT', 'تأجيل البت واستكمال متطلبات'
        DISCUSSION_ONLY = 'DISCUSSION_ONLY', 'مناقشة وإحاطة دون تصويت'

    class ItemStatus(models.TextChoices):
        SCHEDULED = 'SCHEDULED', 'مدرج بجدول الأعمال'
        UNDER_DISCUSSION = 'UNDER_DISCUSSION', 'مفتوح للمناقشة والمداولة'
        VOTING_OPEN = 'VOTING_OPEN', 'مفتوح للتصويت'
        VOTING_CLOSED = 'VOTING_CLOSED', 'أغلق التصويت واحتسبت النتيجة'
        DECIDED = 'DECIDED', 'تم البت وإصدار المخرج الرسمي'
        POSTPONED = 'POSTPONED', 'مؤجل لجلسة لاحقة'
        REFERRED = 'REFERRED', 'محال للجنة أو إدارة مختصة'

    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='agenda_items',
        verbose_name='جلسة المجلس'
    )
    item_number = models.CharField(max_length=30, verbose_name='رقم البند')
    position = models.PositiveIntegerField(default=1, verbose_name='ترتيب البند في جدول الأعمال')
    title = models.CharField(max_length=255, verbose_name='عنوان وموضوع البند')
    item_category = models.CharField(
        max_length=40,
        choices=ItemCategory.choices,
        default=ItemCategory.INSTITUTIONAL_ACCREDITATION,
        verbose_name='تصنيف ونوع البند'
    )
    referring_entity = models.CharField(
        max_length=150,
        default='الأمانة العامة للمجلس',
        verbose_name='الجهة أو الإدارة المحيلة'
    )
    presenter_name = models.CharField(max_length=150, blank=True, verbose_name='المسؤول عن العرض / الإدارة العارضة')
    presenter_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='presented_agenda_items',
        verbose_name='المتحدث المسؤول'
    )
    description = models.TextField(verbose_name='وصف وتفاصيل الموضوع')
    justification = models.TextField(blank=True, verbose_name='المبررات والمسوغات')
    initial_recommendation = models.TextField(blank=True, verbose_name='التوصية الأولية المرفوعة للمجلس')
    presentation_summary = models.TextField(blank=True, verbose_name='ملخص العرض المقدم أثناء الجلسة')
    required_action = models.CharField(
        max_length=25,
        choices=RequiredAction.choices,
        default=RequiredAction.APPROVAL,
        verbose_name='الإجراء المطلوب من المجلس'
    )
    status = models.CharField(
        max_length=25,
        choices=ItemStatus.choices,
        default=ItemStatus.SCHEDULED,
        verbose_name='حالة البند'
    )
    # Contextual links to domain objects
    application = models.ForeignKey(
        'accreditation.AccreditationApplication',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agenda_items',
        verbose_name='طلب الاعتماد المرتبط'
    )
    evaluation_dossier = models.ForeignKey(
        'CouncilEvaluationDossier',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agenda_items',
        verbose_name='ملف التقييم الجامع المرتبط (المرفوع من الأمين العام)'
    )
    policy = models.ForeignKey(
        'CouncilPolicy',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agenda_items',
        verbose_name='اللائحة أو السياسة المرتبطة'
    )
    grievance = models.ForeignKey(
        'accreditation.GrievanceAppeal',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agenda_items',
        verbose_name='التظلم المرتبط'
    )
    registry_grievance = models.ForeignKey(
        'grievances.GrievanceAppeal',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='meeting_agenda_items',
        verbose_name='ملف التظلم الرسمي المرتبط (سجل التظلمات)'
    )
    standard_version = models.ForeignKey(
        'standards.StandardVersion',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agenda_items',
        verbose_name='دليل المعايير المرتبط'
    )
    attachment = models.FileField(
        upload_to='meetings/agenda/%Y/',
        null=True,
        blank=True,
        verbose_name='المرفق الرسمي للبند'
    )
    conflict_of_interest_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='conflicted_agenda_items',
        verbose_name='أعضاء ذوو تضارب مصالح محظورون من التصويت على البند'
    )
    authorized_experts = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='expert_authorized_agenda_items',
        verbose_name='الخبراء والضيوف المصرح لهم بالاطلاع على هذا البند'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'بند جدول أعمال المجلس'
        verbose_name_plural = 'بنود جدول أعمال المجلس'
        ordering = ['position', 'id']

    def __str__(self):
        return f"بند ({self.item_number}): {self.title}"

    @property
    def final_external_report(self):
        """Returns the 12-section Final External Evaluation Report if linked to an application."""
        if self.application_id:
            try:
                return getattr(self.application, 'final_evaluation_report', None)
            except Exception:
                return None
        return None


class CouncilMeetingAttachment(models.Model):
    """Supporting documents and attachments for a Council Meeting or specific Agenda Item."""
    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='attachments',
        verbose_name='جلسة المجلس'
    )
    agenda_item = models.ForeignKey(
        CouncilAgendaItem,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='attachments',
        verbose_name='بند جدول الأعمال المرتبط'
    )
    title = models.CharField(max_length=255, verbose_name='عنوان الوثيقة أو المرفق')
    document_type = models.CharField(max_length=60, default='SUPPORTING_DOCUMENT', verbose_name='نوع الوثيقة')
    file = models.FileField(upload_to='meetings/attachments/%Y/', verbose_name='ملف الوثيقة')
    is_confidential = models.BooleanField(
        default=False,
        verbose_name='وثيقة سرية خاصة بأعضاء المجلس فقط (تحجب عن الضيوف)'
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_meeting_attachments',
        verbose_name='المستخدم الرافع للوثيقة'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'مرفق جلسة المجلس'
        verbose_name_plural = 'مرفقات ووثائق جلسات المجلس'
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.title} ({self.meeting.meeting_number})"


class CouncilAgendaDiscussion(models.Model):
    """
    Independent record of member discussions, interventions, questions, observations,
    responses, formal reservations, and procedural motions per agenda item.
    """
    class InterventionType(models.TextChoices):
        PRESENTATION = 'PRESENTATION', 'ملخص عرض الموضوع'
        INTERVENTION = 'INTERVENTION', 'مداخلة عضو المجلس'
        QUESTION = 'QUESTION', 'سؤال واستفسار'
        OBSERVATION = 'OBSERVATION', 'ملاحظة فنية / أكاديمية'
        RESPONSE = 'RESPONSE', 'رد وتوضيح'
        RESERVATION = 'RESERVATION', 'تحفظ رسمي مثبت في المحضر'
        RECOMMENDATION = 'RECOMMENDATION', 'توصية مقترحة أثناء النقاش'
        MOTION_POSTPONE = 'MOTION_POSTPONE', 'طلب تأجيل البت في البند'
        MOTION_REFER = 'MOTION_REFER', 'طلب إحالة البند للجنة مختصة'
        MOTION_MORE_INFO = 'MOTION_MORE_INFO', 'طلب استيفاء معلومات إضافية قبل التصويت'

    agenda_item = models.ForeignKey(
        CouncilAgendaItem,
        on_delete=models.CASCADE,
        related_name='discussions',
        verbose_name='بند جدول الأعمال'
    )
    speaker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='council_interventions',
        verbose_name='المتحدث / المتداخل'
    )
    speaker_name = models.CharField(max_length=150, blank=True, verbose_name='اسم المتحدث')
    intervention_type = models.CharField(
        max_length=30,
        choices=InterventionType.choices,
        default=InterventionType.INTERVENTION,
        verbose_name='نوع المداخلة'
    )
    content = models.TextField(verbose_name='نص المداخلة أو الملاحظة أو التحفظ')
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='recorded_council_discussions',
        verbose_name='أمين السر الموثق'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'مداخلة ونقاش بند جدول الأعمال'
        verbose_name_plural = 'سجل النقاشات والمداخلات والتحفظات'
        ordering = ['created_at', 'id']

    def __str__(self):
        name = self.speaker.get_full_name() if self.speaker else self.speaker_name
        return f"{self.get_intervention_type_display()} - {name} ({self.agenda_item.item_number})"


class AccreditationTier(models.TextChoices):
    GOLD = 'GOLD', 'اعتماد ذهبي (الدرجة الذهبية)'
    SILVER = 'SILVER', 'اعتماد فضي (الدرجة الفضية)'
    BRONZE = 'BRONZE', 'اعتماد برونزي (الدرجة البرونزية)'
    GOOD = 'GOOD', 'اعتماد بدرجة جيد'


class CouncilBallot(models.Model):
    """
    Voting Session associated with a specific Agenda Item (and/or Accreditation Application)
    deliberated within an authorized Council Meeting with quorum verification.
    Supports both PUBLIC and SECRET voting modes, STANDARD and TIERED_ACCREDITATION
    (Gold / Silver / Bronze / Good / Denied) voting schemes, and enforces Article 6 voting rules.
    """
    class BallotStatus(models.TextChoices):
        OPEN = 'OPEN', 'الاقتراع مفتوح للتصويت'
        CLOSED = 'CLOSED', 'تم إغلاق الاقتراع وفرز الأصوات'
        CANCELLED = 'CANCELLED', 'ملغي لعدم اكتمال النصاب'

    class VotingMode(models.TextChoices):
        PUBLIC = 'PUBLIC', 'تصويت علني موثق بالاسم'
        SECRET = 'SECRET', 'اقتراع سري مشفر ومفصول الهوية'

    class BallotScheme(models.TextChoices):
        STANDARD = 'STANDARD', 'تصويت قياسي (موافقة / مشروط / رفض / امتناع)'
        TIERED_ACCREDITATION = 'TIERED_ACCREDITATION', 'تصويت متدرج لدورات التقييم (ذهبي / فضي / برونزي / جيد / لا يوافق)'

    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='ballots',
        verbose_name='جلسة المجلس المنعقدة'
    )
    agenda_item = models.ForeignKey(
        CouncilAgendaItem,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ballots',
        verbose_name='بند جدول الأعمال المرتبط'
    )
    application = models.ForeignKey(
        'accreditation.AccreditationApplication',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ballots',
        verbose_name='طلب الاعتماد المعروض للتصويت'
    )
    title = models.CharField(max_length=255, verbose_name='موضوع التصويت')
    proposed_decision_text = models.TextField(
        blank=True,
        verbose_name='نص مشروع القرار أو التوصية المطروح للتصويت'
    )
    voting_mode = models.CharField(
        max_length=15,
        choices=VotingMode.choices,
        default=VotingMode.SECRET,
        verbose_name='نمط التصويت (علني / سري)'
    )
    ballot_scheme = models.CharField(
        max_length=30,
        choices=BallotScheme.choices,
        default=BallotScheme.STANDARD,
        verbose_name='نظام التصويت (قياسي / متدرج بالدرجات)'
    )
    status = models.CharField(
        max_length=20,
        choices=BallotStatus.choices,
        default=BallotStatus.OPEN,
        verbose_name='حالة التصويت'
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='opened_council_ballots',
        verbose_name='المسؤول الفاتح للتصويت'
    )
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_council_ballots',
        verbose_name='المسؤول المغلق للتصويت'
    )
    opened_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة فتح التصويت')
    closed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ وساعة إغلاق التصويت')

    # Aggregated tallies calculated strictly when voting closes
    present_members_snapshot = models.PositiveIntegerField(default=0, verbose_name='إجمالي الأعضاء الحاضرين')
    eligible_voters_snapshot = models.PositiveIntegerField(default=0, verbose_name='عدد الأعضاء المؤهلين للتصويت')
    votes_approve_count = models.PositiveIntegerField(default=0, verbose_name='عدد الأصوات الموافقة')
    votes_reject_count = models.PositiveIntegerField(default=0, verbose_name='عدد الأصوات الرافضة')
    votes_full_count = models.PositiveIntegerField(default=0, verbose_name='أصوات الاعتماد الكامل')
    votes_conditional_count = models.PositiveIntegerField(default=0, verbose_name='أصوات الاعتماد المشروط')
    votes_denied_count = models.PositiveIntegerField(default=0, verbose_name='أصوات رفض الاعتماد / لا يوافق')
    votes_abstain_count = models.PositiveIntegerField(default=0, verbose_name='أصوات الامتناع')
    votes_gold_count = models.PositiveIntegerField(default=0, verbose_name='أصوات التصويت الذهبي')
    votes_silver_count = models.PositiveIntegerField(default=0, verbose_name='أصوات التصويت الفضي')
    votes_bronze_count = models.PositiveIntegerField(default=0, verbose_name='أصوات التصويت البرونزي')
    votes_good_count = models.PositiveIntegerField(default=0, verbose_name='أصوات التصويت بدرجة جيد')
    winning_tier = models.CharField(
        max_length=15,
        choices=AccreditationTier.choices,
        blank=True,
        default='',
        verbose_name='درجة الاعتماد الفائزة بالتصويت'
    )
    non_voting_count = models.PositiveIntegerField(default=0, verbose_name='عدد الأعضاء الذين لم يصوتوا')

    # Article 6 Majority & Tie-Break Outcome fields
    majority_achieved = models.BooleanField(default=False, verbose_name='تحققت الأغلبية المطلوبة (المادة 6)')
    tie_occurred = models.BooleanField(default=False, verbose_name='حدث تساوٍ في الأصوات')
    tie_broken_by_chairperson = models.BooleanField(
        default=False,
        verbose_name='تم ترجيح الكفة بجانب رئيس المجلس (المادة 6)'
    )
    chairperson_tie_break_side = models.CharField(
        max_length=25,
        blank=True,
        verbose_name='الجانب المرجح من رئيس المجلس'
    )
    final_result = models.CharField(
        max_length=40,
        blank=True,
        verbose_name='النتيجة النهائية للتصويت'
    )

    class Meta:
        verbose_name = 'جلسة تصويت واقتراع المجلس'
        verbose_name_plural = 'جلسات التصويت والاقتراع لمجلس الإدارة'

    def __str__(self):
        return f"تصويت ({self.title}) [{self.get_voting_mode_display()}] - {self.get_status_display()}"

    @property
    def is_open(self):
        return self.status == self.BallotStatus.OPEN

    @property
    def is_tiered(self):
        if self.ballot_scheme == self.BallotScheme.TIERED_ACCREDITATION:
            return True
        return bool(
            self.votes_gold_count or self.votes_silver_count
            or self.votes_bronze_count or self.votes_good_count
        )

    def total_votes_cast(self):
        if self.voting_mode == self.VotingMode.PUBLIC:
            return self.public_votes.count()
        return self.secret_votes.count()

    def is_member_conflicted(self, user):
        """Checks if the user has a declared or institutional conflict of interest on this ballot's item."""
        if self.agenda_item and self.agenda_item.conflict_of_interest_members.filter(pk=user.pk).exists():
            return True
        target_app = self.application or (self.agenda_item.application if self.agenda_item else None)
        if target_app and user.institution_id and user.institution_id == target_app.institution_id:
            return True
        if target_app:
            from apps.accreditation.models import ConflictOfInterestDeclaration
            if ConflictOfInterestDeclaration.objects.filter(
                application=target_app, reviewer=user, is_conflict_acknowledged=True
            ).exists():
                return True
        return False

    def eligible_voters_count_live(self):
        """Counts currently present voting members minus any conflicted members."""
        present_voters = self.meeting.attendances.filter(
            attendee_category='VOTING_MEMBER',
            status__in=['CONFIRMED', 'ATTENDED'],
            is_currently_present=True
        ).select_related('member')
        if not present_voters.exists():
            return self.meeting.confirmed_attendance_count()
        count = 0
        for att in present_voters:
            if att.is_eligible_voter() and not self.is_member_conflicted(att.member):
                count += 1
        return count

    def _compute_winning_tier(self, gold_c, silver_c, bronze_c, good_c, chairperson_tie_break=None):
        """
        Determines the winning Accreditation Tier among positive tiered votes:
          1. Unique plurality winner among (GOLD, SILVER, BRONZE, GOOD).
          2. On tie between top tiers:
             - Uses chairperson_tie_break if explicitly provided as one of the tied tiers.
             - In PUBLIC mode, uses Chairperson's voted tier if among the tied tiers (Article 6).
             - Otherwise computes weighted quality average (GOLD=4, SILVER=3, BRONZE=2, GOOD=1)
               and selects the tied tier closest to the weighted average (higher rank on exact midpoint).
        """
        from .tier_utils import TIER_ORDER, TIER_WEIGHTS

        counts = {
            'GOLD': gold_c,
            'SILVER': silver_c,
            'BRONZE': bronze_c,
            'GOOD': good_c,
        }
        total_tiered = sum(counts.values())
        if total_tiered == 0:
            return ''

        max_count = max(counts.values())
        top_tiers = [t for t in TIER_ORDER if counts[t] == max_count]
        if len(top_tiers) == 1:
            return top_tiers[0]

        if chairperson_tie_break in top_tiers:
            return chairperson_tie_break

        if self.voting_mode == self.VotingMode.PUBLIC:
            from apps.accounts.models import User
            chair_vote = self.public_votes.filter(
                models.Q(voter=self.meeting.chairperson_user) |
                models.Q(voter__role=User.Roles.COUNCIL_CHAIRMAN)
            ).first()
            if chair_vote and chair_vote.vote_choice in top_tiers:
                return chair_vote.vote_choice

        weighted_avg = sum(counts[t] * TIER_WEIGHTS[t] for t in TIER_ORDER) / total_tiered
        # Pick tied tier closest to weighted average; on exact distance tie, prefer higher rank (earlier in TIER_ORDER)
        return min(top_tiers, key=lambda t: (abs(TIER_WEIGHTS[t] - weighted_avg), TIER_ORDER.index(t)))

    def tally_results(self, chairperson_tie_break=None):
        """
        Calculates voting results according to Article 6 of the Council establishment decree:
        - Decisions, recommendations, and proposals are adopted by a majority of the votes of members present.
        - In the event of a tie, the side supported by the Council Chairperson prevails.
        - Supports both STANDARD and TIERED_ACCREDITATION (Gold / Silver / Bronze / Good / Denied) schemes.
        - Preserves full anonymity in SECRET mode and full attribution in PUBLIC mode.
        """
        present_count = self.meeting.confirmed_attendance_count()
        eligible_count = self.eligible_voters_count_live()

        if self.voting_mode == self.VotingMode.PUBLIC:
            qs = self.public_votes.all()
        else:
            qs = self.secret_votes.all()

        gold_c = qs.filter(vote_choice='GOLD').count()
        silver_c = qs.filter(vote_choice='SILVER').count()
        bronze_c = qs.filter(vote_choice='BRONZE').count()
        good_c = qs.filter(vote_choice='GOOD').count()
        full_c = qs.filter(vote_choice='FULL').count()
        cond_c = qs.filter(vote_choice='CONDITIONAL').count()
        approve_std_c = qs.filter(vote_choice='APPROVE').count()
        denied_c = qs.filter(vote_choice='DENIED').count()
        reject_std_c = qs.filter(vote_choice='REJECT').count()
        abstain_c = qs.filter(vote_choice='ABSTAIN').count()

        tiered_approve = gold_c + silver_c + bronze_c + good_c
        if tiered_approve > 0 and self.ballot_scheme != self.BallotScheme.TIERED_ACCREDITATION:
            self.ballot_scheme = self.BallotScheme.TIERED_ACCREDITATION

        total_approve = full_c + cond_c + approve_std_c + tiered_approve
        total_reject = denied_c + reject_std_c
        total_cast = total_approve + total_reject + abstain_c

        self.present_members_snapshot = max(present_count, total_cast)
        self.eligible_voters_snapshot = max(eligible_count, total_cast)
        self.non_voting_count = max(0, self.eligible_voters_snapshot - total_cast)

        self.votes_gold_count = gold_c
        self.votes_silver_count = silver_c
        self.votes_bronze_count = bronze_c
        self.votes_good_count = good_c

        self.votes_full_count = full_c + approve_std_c + tiered_approve
        self.votes_conditional_count = cond_c
        self.votes_denied_count = denied_c + reject_std_c
        self.votes_abstain_count = abstain_c

        self.votes_approve_count = total_approve
        self.votes_reject_count = total_reject
        self.winning_tier = ''

        # Article 6 Tie-Breaking and Majority Calculation
        self.tie_occurred = (total_approve == total_reject and total_approve > 0)
        self.tie_broken_by_chairperson = False
        self.chairperson_tie_break_side = ''

        if self.tie_occurred:
            resolved_side = chairperson_tie_break
            if not resolved_side and self.voting_mode == self.VotingMode.PUBLIC:
                # Automatically determine which side the Council Chairperson supported
                from apps.accounts.models import User
                chair_vote = self.public_votes.filter(
                    models.Q(voter=self.meeting.chairperson_user) |
                    models.Q(voter__role=User.Roles.COUNCIL_CHAIRMAN)
                ).first()
                if chair_vote:
                    if chair_vote.vote_choice in ['APPROVE', 'FULL', 'CONDITIONAL', 'GOLD', 'SILVER', 'BRONZE', 'GOOD']:
                        resolved_side = chair_vote.vote_choice if chair_vote.vote_choice in ['GOLD', 'SILVER', 'BRONZE', 'GOOD'] else 'APPROVE'
                    elif chair_vote.vote_choice in ['REJECT', 'DENIED']:
                        resolved_side = 'REJECT'

            if resolved_side in ['APPROVE', 'FULL', 'GOLD', 'SILVER', 'BRONZE', 'GOOD']:
                self.tie_broken_by_chairperson = True
                self.chairperson_tie_break_side = 'APPROVE'
                self.majority_achieved = True
                self.final_result = 'APPROVED_BY_CHAIR_TIEBREAK'
                if tiered_approve > 0:
                    self.winning_tier = self._compute_winning_tier(
                        gold_c, silver_c, bronze_c, good_c,
                        chairperson_tie_break=resolved_side if resolved_side in ['GOLD', 'SILVER', 'BRONZE', 'GOOD'] else None,
                    )
            elif resolved_side in ['REJECT', 'DENIED']:
                self.tie_broken_by_chairperson = True
                self.chairperson_tie_break_side = 'REJECT'
                self.majority_achieved = False
                self.final_result = 'REJECTED_BY_CHAIR_TIEBREAK'
            else:
                self.majority_achieved = False
                self.final_result = 'TIE_PENDING_CHAIRPERSON'
        else:
            if total_approve > total_reject:
                self.majority_achieved = True
                if tiered_approve > 0:
                    self.winning_tier = self._compute_winning_tier(
                        gold_c, silver_c, bronze_c, good_c,
                        chairperson_tie_break=chairperson_tie_break,
                    )
                    self.final_result = f'TIER_{self.winning_tier}_APPROVED'
                elif cond_c > (full_c + approve_std_c):
                    self.final_result = 'CONDITIONAL_APPROVED'
                else:
                    self.final_result = 'APPROVED'
            elif total_reject > total_approve:
                self.majority_achieved = False
                self.final_result = 'REJECTED'
            else:
                self.majority_achieved = False
                self.final_result = 'NO_DECISION'

        self.status = self.BallotStatus.CLOSED
        self.closed_at = timezone.now()
        self.save()

        if self.agenda_item:
            self.agenda_item.status = CouncilAgendaItem.ItemStatus.VOTING_CLOSED
            self.agenda_item.save()

    def get_final_result_display_ar(self):
        """Human-readable Arabic summary of final_result including winning accreditation tier."""
        mapping = {
            'TIER_GOLD_APPROVED': 'موافقة المجلس — منح الاعتماد بالدرجة الذهبية',
            'TIER_SILVER_APPROVED': 'موافقة المجلس — منح الاعتماد بالدرجة الفضية',
            'TIER_BRONZE_APPROVED': 'موافقة المجلس — منح الاعتماد بالدرجة البرونزية',
            'TIER_GOOD_APPROVED': 'موافقة المجلس — منح الاعتماد بدرجة جيد',
            'APPROVED': 'موافقة الأغلبية — منح الاعتماد الكامل',
            'CONDITIONAL_APPROVED': 'موافقة الأغلبية — منح الاعتماد المشروط',
            'APPROVED_BY_CHAIR_TIEBREAK': (
                f'موافقة بترجيح رئيس المجلس ({self.get_winning_tier_display()})'
                if self.winning_tier else 'موافقة بترجيح صوت رئيس المجلس (المادة 6)'
            ),
            'REJECTED': 'رفض الأغلبية — عدم الموافقة على منح الاعتماد',
            'REJECTED_BY_CHAIR_TIEBREAK': 'رفض بترجيح صوت رئيس المجلس (المادة 6)',
            'TIE_PENDING_CHAIRPERSON': 'تعادل في الأصوات — بانتظار ترجيح رئيس المجلس',
            'NO_DECISION': 'لم تُسجل أصوات مرجّحة',
        }
        return mapping.get(self.final_result, self.final_result or self.get_status_display())

    def get_tier_analytics(self):
        """
        Builds a complete percentages & recommendations breakdown for the Session Voting Results Report.
        Strictly anonymizes member notes/recommendations in SECRET voting mode.
        """
        from .tier_utils import get_tier_meta

        total_cast = self.votes_approve_count + self.votes_reject_count + self.votes_abstain_count
        if total_cast == 0 and self.status == self.BallotStatus.CLOSED:
            total_cast = self.total_votes_cast()

        def pct(val):
            return round((val * 100.0) / total_cast, 1) if total_cast > 0 else 0.0

        tiers = [
            {
                'code': 'GOLD',
                'label': 'تصويت ذهبي (الدرجة الذهبية)',
                'short_label': 'ذهبي',
                'count': self.votes_gold_count,
                'percentage': pct(self.votes_gold_count),
                'percentage_str': f"{pct(self.votes_gold_count):.1f}",
                'meta': get_tier_meta('GOLD'),
            },
            {
                'code': 'SILVER',
                'label': 'تصويت فضي (الدرجة الفضية)',
                'short_label': 'فضي',
                'count': self.votes_silver_count,
                'percentage': pct(self.votes_silver_count),
                'percentage_str': f"{pct(self.votes_silver_count):.1f}",
                'meta': get_tier_meta('SILVER'),
            },
            {
                'code': 'BRONZE',
                'label': 'تصويت برونزي (الدرجة البرونزية)',
                'short_label': 'برونزي',
                'count': self.votes_bronze_count,
                'percentage': pct(self.votes_bronze_count),
                'percentage_str': f"{pct(self.votes_bronze_count):.1f}",
                'meta': get_tier_meta('BRONZE'),
            },
            {
                'code': 'GOOD',
                'label': 'تصويت بدرجة جيد',
                'short_label': 'جيد',
                'count': self.votes_good_count,
                'percentage': pct(self.votes_good_count),
                'percentage_str': f"{pct(self.votes_good_count):.1f}",
                'meta': get_tier_meta('GOOD'),
            },
            {
                'code': 'DENIED',
                'label': 'لا يوافق / مرفوض',
                'short_label': 'مرفوض',
                'count': self.votes_denied_count,
                'percentage': pct(self.votes_denied_count),
                'percentage_str': f"{pct(self.votes_denied_count):.1f}",
                'meta': {
                    'code': 'DENIED',
                    'label': 'لا يوافق / مرفوض',
                    'short_label': 'مرفوض',
                    'icon': 'fa-circle-xmark',
                    'primary_hex': '#DC2626',
                    'accent_hex': '#EF4444',
                    'progress_bg': '#DC2626',
                    'badge_style': 'background-color: #dc2626; color: #ffffff;',
                },
            },
        ]

        # Collect observations & recommendations (strictly anonymized in SECRET mode)
        member_notes = []
        if self.status == self.BallotStatus.CLOSED:
            if self.voting_mode == self.VotingMode.PUBLIC:
                for idx, pv in enumerate(self.public_votes.select_related('voter').order_by('voted_at'), start=1):
                    note_txt = (pv.justification or '').strip()
                    rec_txt = (pv.recommendations or '').strip()
                    if note_txt or rec_txt:
                        member_notes.append({
                            'index': idx,
                            'author_label': pv.voter.get_full_name() or pv.voter.username,
                            'choice_label': pv.get_vote_choice_display(),
                            'choice_code': pv.vote_choice,
                            'notes': note_txt,
                            'recommendations': rec_txt,
                        })
            else:
                for idx, sv in enumerate(self.secret_votes.order_by('created_at', 'id'), start=1):
                    note_txt = (sv.abstain_justification or '').strip()
                    rec_txt = (sv.voter_recommendations or '').strip()
                    if note_txt or rec_txt:
                        member_notes.append({
                            'index': idx,
                            'author_label': f'عضو مجلس إدارة (صوت سري #{idx})',
                            'choice_label': sv.get_vote_choice_display(),
                            'choice_code': sv.vote_choice,
                            'notes': note_txt,
                            'recommendations': rec_txt,
                        })

        suggested_decision_type = 'DENIED'
        if self.majority_achieved:
            suggested_decision_type = (
                'CONDITIONAL_ACCREDITATION'
                if self.final_result == 'CONDITIONAL_APPROVED'
                else 'FULL_ACCREDITATION'
            )

        eligible = self.eligible_voters_snapshot or self.eligible_voters_count_live()
        turnout_pct = min(100.0, round((total_cast * 100.0) / eligible, 1) if eligible > 0 else 0.0)
        approval_pct = pct(self.votes_approve_count)
        reject_pct = pct(self.votes_reject_count)
        abstain_pct = pct(self.votes_abstain_count)

        return {
            'is_tiered': self.is_tiered,
            'total_cast': total_cast,
            'eligible_voters': eligible,
            'present_members': self.present_members_snapshot,
            'non_voting': self.non_voting_count,
            'turnout_pct': turnout_pct,
            'turnout_pct_str': f"{turnout_pct:.1f}",
            'tiers': tiers,
            'approval_total': self.votes_approve_count,
            'approval_pct': approval_pct,
            'approval_pct_str': f"{approval_pct:.1f}",
            'reject_total': self.votes_reject_count,
            'reject_pct': reject_pct,
            'reject_pct_str': f"{reject_pct:.1f}",
            'abstain_count': self.votes_abstain_count,
            'abstain_pct': abstain_pct,
            'winning_tier': self.winning_tier,
            'winning_tier_label': self.get_winning_tier_display() if self.winning_tier else '',
            'winning_tier_meta': get_tier_meta(self.winning_tier) if self.winning_tier else None,
            'final_result_ar': self.get_final_result_display_ar(),
            'suggested_decision_type': suggested_decision_type,
            'member_notes': member_notes,
        }


class CouncilBallotVoterRecord(models.Model):
    """
    Audit proof that an authorized member has cast their ballot.
    STRICT SECURITY NOTE: Stores NO vote choice to preserve ballot secrecy.
    """
    ballot = models.ForeignKey(
        CouncilBallot,
        on_delete=models.CASCADE,
        related_name='voter_records',
        verbose_name='جلسة الاقتراع'
    )
    voter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='cast_council_ballots',
        verbose_name='عضو المجلس المقترع'
    )
    voted_at = models.DateTimeField(auto_now_add=True, verbose_name='وقت الإدلاء بالصوت')

    class Meta:
        verbose_name = 'سجل إثبات مشاركة بالاقتراع'
        verbose_name_plural = 'سجلات إثبات مشاركة أعضاء المجلس بالاقتراع'
        unique_together = ('ballot', 'voter')

    def __str__(self):
        return f"إثبات تصويت: {self.voter.get_full_name()} في ({self.ballot.title})"


class CouncilSecretVote(models.Model):
    """
    Anonymous, unlinked secret vote.
    STRICT SECURITY NOTE: Has NO Foreign Key to voter or User model.
    Only linked to ballot with a cryptographic verification hash.
    Immutable once created.
    """
    class VoteChoice(models.TextChoices):
        GOLD = 'GOLD', 'تصويت ذهبي (اعتماد بالدرجة الذهبية)'
        SILVER = 'SILVER', 'تصويت فضي (اعتماد بالدرجة الفضية)'
        BRONZE = 'BRONZE', 'تصويت برونزي (اعتماد بالدرجة البرونزية)'
        GOOD = 'GOOD', 'تصويت جيد (اعتماد بدرجة جيد)'
        APPROVE = 'APPROVE', 'موافقة'
        REJECT = 'REJECT', 'رفض / عدم موافقة'
        FULL = 'FULL', 'منح الاعتماد الكامل'
        CONDITIONAL = 'CONDITIONAL', 'منح الاعتماد المشروط'
        DENIED = 'DENIED', 'لا يوافق / رفض منح الاعتماد'
        ABSTAIN = 'ABSTAIN', 'امتناع مسبب'

    ballot = models.ForeignKey(
        CouncilBallot,
        on_delete=models.CASCADE,
        related_name='secret_votes',
        verbose_name='جلسة الاقتراع'
    )
    vote_choice = models.CharField(
        max_length=25,
        choices=VoteChoice.choices,
        verbose_name='خيار التصويت السري'
    )
    abstain_justification = models.TextField(blank=True, verbose_name='ملاحظات أو مبررات الصوت')
    voter_recommendations = models.TextField(blank=True, verbose_name='توصيات عضو المجلس السرية')
    cast_hash = models.CharField(max_length=64, editable=False, verbose_name='رمز البصمة الرقمية المشفر للاقتراع')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'صوت اقتراع سري'
        verbose_name_plural = 'أصوات الاقتراع السري المشفرة'

    def __str__(self):
        return f"صوت سري رقم ({self.pk}) - {self.get_vote_choice_display()}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionDenied("يُحظر قطعياً تعديل الصوت السري بعد الإدلاء به لأي مستخدم أو مسؤول.")
        super().save(*args, **kwargs)


class CouncilPublicVote(models.Model):
    """
    Attributed Public Vote when a ballot is configured in PUBLIC voting mode.
    Immutable once submitted to prevent administrative tampering.
    """
    ballot = models.ForeignKey(
        CouncilBallot,
        on_delete=models.CASCADE,
        related_name='public_votes',
        verbose_name='جلسة التصويت العلني'
    )
    voter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='public_council_votes',
        verbose_name='عضو المجلس المصوت'
    )
    vote_choice = models.CharField(
        max_length=25,
        choices=CouncilSecretVote.VoteChoice.choices,
        verbose_name='خيار التصويت العلني'
    )
    justification = models.TextField(blank=True, verbose_name='ملاحظات أو تسبيب الصوت')
    recommendations = models.TextField(blank=True, verbose_name='توصيات عضو المجلس')
    voted_at = models.DateTimeField(auto_now_add=True, verbose_name='وقت التصويت')

    class Meta:
        verbose_name = 'صوت علني موثق لعضو المجلس'
        verbose_name_plural = 'أصوات التصويت العلني لأعضاء المجلس'
        unique_together = ('ballot', 'voter')

    def __str__(self):
        return f"{self.voter.get_full_name()}: {self.get_vote_choice_display()} ({self.ballot.title})"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionDenied("يُحظر قطعياً تعديل صوت عضو المجلس بعد الإدلاء به حتى لمدير النظام.")
        super().save(*args, **kwargs)


class CouncilMeetingMinutes(models.Model):
    """
    Official Meeting Minutes with full version history, signatory approvals,
    and PDF export support.
    """
    class MinutesStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة محضر قيد الإعداد'
        PENDING_APPROVAL = 'PENDING_APPROVAL', 'مرفوع للاعتماد والتوقيع'
        APPROVED = 'APPROVED', 'معتمد ومصادق عليه رسمياً'

    meeting = models.OneToOneField(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='official_minutes',
        verbose_name='جلسة المجلس'
    )
    minutes_number = models.CharField(max_length=60, unique=True, verbose_name='رقم المحضر الرسمي')
    version_number = models.PositiveIntegerField(default=1, verbose_name='رقم الإصدار الحالي')
    opening_statement = models.TextField(blank=True, verbose_name='ديباجة افتتاح الجلسة والتحقق من النصاب')
    discussions_record = models.TextField(blank=True, verbose_name='سجل المداولات والمناقشات والتحفظات')
    decisions_record = models.TextField(blank=True, verbose_name='سجل نتائج التصويت والقرارات والتوصيات والتكليفات')
    closing_statement = models.TextField(blank=True, verbose_name='خاتمة المحضر ووقت اختتام الجلسة')
    status = models.CharField(
        max_length=25,
        choices=MinutesStatus.choices,
        default=MinutesStatus.DRAFT,
        verbose_name='حالة المحضر'
    )
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prepared_council_minutes',
        verbose_name='أمين السر المعد للمحضر'
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_council_minutes',
        verbose_name='المسؤول المعتمد للمحضر (رئيس المجلس)'
    )
    approved_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ وساعة اعتماد المحضر')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'محضر اجتماع مجلس الإدارة'
        verbose_name_plural = 'محاضر اجتماعات مجلس الإدارة'

    def __str__(self):
        return f"محضر ({self.minutes_number}) - الإصدار v{self.version_number} ({self.get_status_display()})"


class CouncilMeetingMinutesVersion(models.Model):
    """Preserves previous versions of meeting minutes and records who modified them and when."""
    minutes = models.ForeignKey(
        CouncilMeetingMinutes,
        on_delete=models.CASCADE,
        related_name='versions',
        verbose_name='المحضر الرئيسي'
    )
    version_number = models.PositiveIntegerField(verbose_name='رقم الإصدار المؤرشف')
    content_snapshot = models.TextField(verbose_name='النص الكامل للإصدار المؤرشف')
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='modified_minutes_versions',
        verbose_name='المستخدم المعدل'
    )
    modification_reason = models.CharField(max_length=255, blank=True, verbose_name='سبب التعديل أو المراجعة')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة حفظ الإصدار')

    class Meta:
        verbose_name = 'إصدار مؤرشف لمحضر الجلسة'
        verbose_name_plural = 'سجل إصدارات محاضر الجلسات'
        ordering = ['-version_number', '-created_at']

    def __str__(self):
        return f"{self.minutes.minutes_number} - v{self.version_number}"


class CouncilResolution(models.Model):
    """
    Independent Decision, Recommendation, Assignment, Referral, or Postponement record
    issued from a Council Meeting agenda item.
    """
    class ResolutionType(models.TextChoices):
        FINAL_DECISION = 'FINAL_DECISION', 'قرار نهائي نافذ ضمن صلاحيات المجلس'
        RECOMMENDATION = 'RECOMMENDATION', 'توصية مرفوعة لجهة عليا (الوزير / رئاسة الوزراء)'
        ASSIGNMENT = 'ASSIGNMENT', 'تكليف لإدارة تنفيذية أو لجنة متخصصة'
        REFERRAL = 'REFERRAL', 'إحالة لمزيد من الدراسة والمراجعة'
        POSTPONEMENT = 'POSTPONEMENT', 'قرار بتأجيل البت في الموضوع'

    class ImplementationStatus(models.TextChoices):
        ISSUED = 'ISSUED', 'صادر وبانتظار التنفيذ'
        IN_PROGRESS = 'IN_PROGRESS', 'قيد التنفيذ والمتابعة'
        SUBMITTED_TO_AUTHORITY = 'SUBMITTED_TO_AUTHORITY', 'مرفوع للجهة العليا للاعتماد'
        COMPLETED = 'COMPLETED', 'تم التنفيذ والإنجاز'
        OVERDUE = 'OVERDUE', 'متأخر عن الموعد المحدد'

    resolution_number = models.CharField(max_length=60, unique=True, verbose_name='رقم القرار / التوصية / التكليف')
    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='resolutions',
        verbose_name='جلسة المجلس'
    )
    agenda_item = models.ForeignKey(
        CouncilAgendaItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolutions',
        verbose_name='بند جدول الأعمال المرتبط'
    )
    ballot = models.ForeignKey(
        CouncilBallot,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolutions',
        verbose_name='نتيجة التصويت المرتبطة'
    )
    accreditation_decision = models.ForeignKey(
        'AccreditationDecision',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolutions',
        verbose_name='قرار الاعتماد الأكاديمي المرتبط'
    )
    resolution_type = models.CharField(
        max_length=30,
        choices=ResolutionType.choices,
        default=ResolutionType.FINAL_DECISION,
        verbose_name='طبيعة المخرج (قرار / توصية / تكليف / إحالة / تأجيل)'
    )
    title = models.CharField(max_length=255, verbose_name='موضوع القرار أو التوصية أو التكليف')
    decision_text = models.TextField(verbose_name='منطوق ونص القرار أو التوصية أو التكليف')
    voting_result_summary = models.CharField(max_length=255, blank=True, verbose_name='ملخص نتيجة التصويت')
    issue_date = models.DateField(default=timezone.now, verbose_name='تاريخ الصدور')
    responsible_entity = models.CharField(max_length=150, blank=True, verbose_name='الجهة المكلفة بالتنفيذ')
    responsible_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_council_resolutions',
        verbose_name='الموظف / المسؤول المكلف بالمتابعة'
    )
    receiving_entity = models.CharField(max_length=150, blank=True, verbose_name='الجهة المستلمة / المبلغة')
    deadline_date = models.DateField(null=True, blank=True, verbose_name='الموعد النهائي للتنفيذ')
    implementation_status = models.CharField(
        max_length=30,
        choices=ImplementationStatus.choices,
        default=ImplementationStatus.ISSUED,
        verbose_name='حالة التنفيذ والمتابعة'
    )
    completion_date = models.DateField(null=True, blank=True, verbose_name='تاريخ إنجاز التنفيذ')
    followup_notes = models.TextField(blank=True, verbose_name='ملاحظات المتابعة والتنفيذ')
    attachment = models.FileField(
        upload_to='meetings/resolutions/%Y/',
        null=True,
        blank=True,
        verbose_name='مرفق القرار أو التكليف'
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issued_council_resolutions',
        verbose_name='المسؤول المصدر'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'قرار أو توصية أو تكليف للمجلس'
        verbose_name_plural = 'سجل قرارات وتوصيات وتكليفات المجلس'
        ordering = ['-issue_date', '-id']

    def __str__(self):
        return f"{self.resolution_number}: {self.title} ({self.get_resolution_type_display()})"



class AccreditationDecision(models.Model):
    class DecisionType(models.TextChoices):
        FULL_ACCREDITATION = 'FULL_ACCREDITATION', 'منح الاعتماد الكامل'
        CONDITIONAL_ACCREDITATION = 'CONDITIONAL_ACCREDITATION', 'منح الاعتماد المشروط / المؤقت'
        POSTPONED = 'POSTPONED', 'تأجيل البت لاستكمال متطلبات'
        DENIED = 'DENIED', 'رفض منح الاعتماد'

    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.CASCADE,
        related_name='decisions',
        verbose_name='جلسة المجلس المنعقدة'
    )
    application = models.OneToOneField(
        'accreditation.AccreditationApplication',
        on_delete=models.CASCADE,
        related_name='council_decision',
        verbose_name='طلب الاعتماد المعروض'
    )
    decision_type = models.CharField(
        max_length=35,
        choices=DecisionType.choices,
        verbose_name='القرار النهائي للمجلس'
    )
    accreditation_tier = models.CharField(
        max_length=15,
        choices=AccreditationTier.choices,
        blank=True,
        default='',
        verbose_name='درجة شهادة الاعتماد (ذهبي / فضي / برونزي / جيد)'
    )
    decree_number = models.CharField(max_length=100, unique=True, verbose_name='رقم القرار الوزاري / قرار المجلس')
    decision_date = models.DateField(verbose_name='تاريخ صدور القرار')
    validity_years = models.PositiveIntegerField(
        default=5,
        verbose_name='مدة سريان وثيقة الاعتماد (بالسنوات)'
    )
    start_date = models.DateField(null=True, blank=True, verbose_name='تاريخ بدء السريان')
    expiry_date = models.DateField(null=True, blank=True, verbose_name='تاريخ انتهاء السريان')
    legal_justifications = models.TextField(verbose_name='حيثيات ومسوغات القرار وفق التقرير الفني النهائي')
    corrective_requirements = models.TextField(
        blank=True,
        verbose_name='الاشتراطات وخطة التحسين الواجب تنفيذها (خاصة للاعتماد المشروط)'
    )
    votes_in_favor = models.PositiveIntegerField(default=7, verbose_name='عدد الأصوات المؤيدة')
    votes_against = models.PositiveIntegerField(default=0, verbose_name='عدد الأصوات المعارضة')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'قرار اعتماد أكاديمي'
        verbose_name_plural = 'قرارات الاعتماد الصادرة عن المجلس'
        ordering = ['-decision_date']

    def __str__(self):
        tier_suffix = f" ({self.get_accreditation_tier_display()})" if self.accreditation_tier else ""
        return f"قرار رقم ({self.decree_number}) - {self.get_decision_type_display()}{tier_suffix}"

    @property
    def tier_meta(self):
        from .tier_utils import get_tier_meta
        return get_tier_meta(self.accreditation_tier)


class AccreditationCertificate(models.Model):
    class CertificateStatus(models.TextChoices):
        ACTIVE = 'ACTIVE', 'سارية ونافذة المفعول'
        EXPIRED = 'EXPIRED', 'منتهية المدة الزمنية'
        SUSPENDED = 'SUSPENDED', 'معلقة مؤقتاً بقرار رسمي'
        REVOKED = 'REVOKED', 'مسحوبة وملغاة نهائياً'
        SUPERSEDED = 'SUPERSEDED', 'مجددة / مستبدلة بشهادة أحدث'

    decision = models.OneToOneField(
        AccreditationDecision,
        on_delete=models.CASCADE,
        related_name='certificate',
        verbose_name='قرار الاعتماد'
    )
    certificate_uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, verbose_name='المعرف الرقمي الموثق')
    national_registry_code = models.CharField(max_length=50, unique=True, verbose_name='رقم القيد في السجل الوطني للاعتماد')
    issue_date = models.DateField(verbose_name='تاريخ إصدار الشهادة')
    qr_code_image = models.FileField(upload_to='certificates/qr/%Y/', blank=True, null=True, verbose_name='رمز التحقق السريع QR')
    status = models.CharField(
        max_length=25,
        choices=CertificateStatus.choices,
        default=CertificateStatus.ACTIVE,
        verbose_name='حالة سريان الشهادة في السجل الوطني'
    )
    is_revoked = models.BooleanField(default=False, verbose_name='ملغاة أو مسحوبة')
    revocation_date = models.DateField(null=True, blank=True, verbose_name='تاريخ السحب أو الإلغاء')
    revocation_decree = models.CharField(max_length=150, blank=True, verbose_name='قرار السحب الرسمي')
    revocation_reason = models.TextField(blank=True, verbose_name='سبب إلغاء أو سحب الاعتماد')
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='revoked_certificates',
        verbose_name='المسؤول الموثق للسحب'
    )
    printed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ طباعة الوثيقة')

    # --- مرحلة التنفيذ والإشهار (Execution & Public Promulgation) ---
    chairman_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='chairman_signed_certificates',
        verbose_name='رئيس المجلس الموقع إلكترونياً'
    )
    chairman_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ ووقت توقيع رئيس المجلس'
    )
    is_published_in_registry = models.BooleanField(
        default=True,
        verbose_name='منشورة ومفعّلة في السجل الوطني العام ورمز QR',
        help_text='تُنشأ الشهادات الصادرة حديثاً من رئيس المجلس غير منشورة حتى تُراجعها الأمانة العامة وتُفعّل النشر ورمز QR.'
    )
    published_in_registry_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ تفعيل النشر في السجل الوطني'
    )
    published_in_registry_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='published_registry_certificates',
        verbose_name='المسؤول المفعل للنشر في السجل الوطني'
    )
    registry_verification_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات مراجعة وتدقيق بيانات الشهادة قبل النشر'
    )

    class Meta:
        verbose_name = 'شهادة اعتماد رسمية'
        verbose_name_plural = 'شهادات الاعتماد الصادرة'

    def __str__(self):
        return f"شهادة اعتماد رقم ({self.national_registry_code}) - {self.get_status_display()}"

    @property
    def accreditation_tier(self):
        return getattr(self.decision, 'accreditation_tier', '') or ''

    @property
    def tier_meta(self):
        from .tier_utils import get_tier_meta
        return get_tier_meta(self.accreditation_tier)

    @property
    def is_ministry_notified(self):
        """Returns True iff an official Ministry of Higher Education notice has been signed & dispatched or acknowledged."""
        return self.external_notices.filter(
            target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
            status__in=[
                AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED,
                AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY,
            ],
        ).exists()

    @property
    def is_ready_for_press_release(self):
        """Strict statutory gate: BOTH National Registry publication AND Ministry notification must be complete."""
        return bool(self.is_published_in_registry and self.is_ministry_notified)

    def generate_qr_code(self, verification_url):
        try:
            import qrcode
            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_L,
                box_size=8,
                border=2,
            )
            qr.add_data(verification_url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buffer = BytesIO()
            img.save(buffer, format='PNG')
            file_name = f"qr_{self.certificate_uuid}.png"
            self.qr_code_image.save(file_name, ContentFile(buffer.getvalue()), save=False)
        except Exception:
            pass



class CertificateRevocationRecord(models.Model):
    certificate = models.ForeignKey(
        AccreditationCertificate,
        on_delete=models.CASCADE,
        related_name='revocation_history',
        verbose_name='وثيقة الشهادة'
    )
    action_type = models.CharField(
        max_length=30,
        choices=[
            ('SUSPEND', 'تعليق مؤقت'),
            ('REVOKE', 'سحب نهائي وإلغاء'),
            ('REINSTATE', 'إلغاء التعليق وإعادة التفعيل'),
        ],
        verbose_name='نوع الإجراء القانوني'
    )
    decree_reference = models.CharField(max_length=150, verbose_name='رقم وتاريخ القرار الوزاري / قرار المجلس')
    justification = models.TextField(verbose_name='الأسباب القانونية والحيثيات الفنية')
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        verbose_name='المستخدم المنفذ'
    )
    action_date = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة الإجراء')

    class Meta:
        verbose_name = 'سجل سحب أو تعليق شهادة'
        verbose_name_plural = 'سجلات سحب وتعليق الشهادات'
        ordering = ['-action_date']

    def __str__(self):
        return f"{self.get_action_type_display()} - {self.certificate.national_registry_code}"


class BoardNomination(models.Model):
    class NominationStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة ترشيح'
        SUBMITTED_TO_PM = 'SUBMITTED_TO_PM', 'مرفوع لدولة رئيس الوزراء'
        UNDER_REVIEW = 'UNDER_REVIEW', 'قيد دراسة ديوان رئاسة الوزراء'
        RETURNED_FOR_COMPLETION = 'RETURNED_FOR_COMPLETION', 'معاد للاستكمال واستيفاء المتطلبات'
        DECREE_ISSUED = 'DECREE_ISSUED', 'صدر به قرار جمهوري / وزاري'
        REJECTED = 'REJECTED', 'معتذر عنه / غير معتمد'

    class ProposedPosition(models.TextChoices):
        CHAIRMAN = 'CHAIRMAN', 'رئيس مجلس الاعتماد الأكاديمي'
        VICE_CHAIRMAN = 'VICE_CHAIRMAN', 'نائب رئيس المجلس'
        BOARD_MEMBER_PUBLIC = 'BOARD_MEMBER_PUBLIC', 'عضو مجلس إدارة - قطاع الجامعات الحكومية'
        BOARD_MEMBER_PRIVATE = 'BOARD_MEMBER_PRIVATE', 'عضو مجلس إدارة - قطاع الجامعات الأهلية'
        BOARD_MEMBER_EXPERT = 'BOARD_MEMBER_EXPERT', 'عضو مجلس إدارة - خبير جودة أكاديمية'
        BOARD_MEMBER_MEDICAL = 'BOARD_MEMBER_MEDICAL', 'عضو مجلس إدارة - ممثل القطاع الصحي والطبي'
        BOARD_MEMBER_TECH = 'BOARD_MEMBER_TECH', 'عضو مجلس إدارة - ممثل القطاع التقني والهندسي'

    nominee_name = models.CharField(max_length=200, verbose_name='اسم المرشح الرباعي واللقب')
    academic_rank = models.CharField(max_length=100, default='أستاذ دكتور (بروفيسور)', verbose_name='الرتبة العلمية')
    proposed_position = models.CharField(
        max_length=50,
        choices=ProposedPosition.choices,
        default=ProposedPosition.BOARD_MEMBER_EXPERT,
        verbose_name='المنصب / الصفة المرشح لها بمجلس الإدارة'
    )
    specialization = models.CharField(max_length=150, verbose_name='التخصص العلمي الدقيق')
    current_institution = models.CharField(max_length=200, verbose_name='المؤسسة / الجامعة الحالية')
    cv_summary = models.TextField(verbose_name='نبذة عن السيرة الذاتية والخبرات الأكاديمية ومسوغات الترشيح')
    nomination_document = models.FileField(
        upload_to='nominations/%Y/',
        blank=True,
        null=True,
        verbose_name='وثيقة مذكرة الترشيح والسيرة الذاتية المرفقة'
    )
    nomination_letter_ref = models.CharField(max_length=120, blank=True, verbose_name='رقم مذكرة الترشيح المرفوعة لدولة رئيس الوزراء')
    nomination_date = models.DateField(default=timezone.now, verbose_name='تاريخ مذكرة الترشيح')
    status = models.CharField(
        max_length=30,
        choices=NominationStatus.choices,
        default=NominationStatus.SUBMITTED_TO_PM,
        verbose_name='حالة الترشيح'
    )
    republican_decree_number = models.CharField(max_length=120, blank=True, verbose_name='رقم القرار الجمهوري / قرار التعيين الصادر')
    decree_date = models.DateField(null=True, blank=True, verbose_name='تاريخ صدور القرار الجمهوري')
    decree_document = models.FileField(
        upload_to='decrees/%Y/',
        blank=True,
        null=True,
        verbose_name='نسخة وثيقة القرار الجمهوري الرسمية'
    )
    appointment_start_date = models.DateField(null=True, blank=True, verbose_name='تاريخ بدء التعيين الرسمي')
    appointment_end_date = models.DateField(null=True, blank=True, verbose_name='تاريخ انتهاء فترة التعيين')
    term_years = models.PositiveIntegerField(default=4, verbose_name='مدة التعيين القانونية (بالسنوات)')
    appointed_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='board_appointments',
        verbose_name='المستخدم المعين في النظام'
    )
    minister_notes = models.TextField(blank=True, verbose_name='توجيهات وملاحظات معالي الوزير')
    pm_notes = models.TextField(blank=True, verbose_name='توجيهات واعتماد دولة رئيس مجلس الوزراء')
    pm_endorsed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pm_endorsed_nominations',
        verbose_name='المعتمد برئاسة الوزراء'
    )
    pm_endorsed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ اعتماد رئاسة الوزراء')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_board_nominations',
        verbose_name='المستخدم المنشئ'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ترشيح عضوية مجلس الإدارة'
        verbose_name_plural = 'ترشيحات رئاسة وعضوية مجلس الإدارة'
        ordering = ['-nomination_date', '-created_at']

    def __str__(self):
        return f"{self.nominee_name} - {self.get_proposed_position_display()} ({self.get_status_display()})"

    def is_appointment_active(self):
        """Verifies that an appointment has been decreed and has not passed its expiration date."""
        if self.status != self.NominationStatus.DECREE_ISSUED:
            return False
        if self.appointment_end_date and self.appointment_end_date < timezone.now().date():
            return False
        return True


class CouncilPolicy(models.Model):
    class PolicyType(models.TextChoices):
        EXECUTIVE_REGULATION = 'EXECUTIVE_REGULATION', 'لائحة تنفيذية عامة'
        NATIONAL_QUALITY_POLICY = 'NATIONAL_QUALITY_POLICY', 'سياسة وطنية لضمان الجودة'
        ACCREDITATION_STANDARDS = 'ACCREDITATION_STANDARDS', 'دليل معايير اعتماد تخصصي'
        FEES_SCHEDULE = 'FEES_SCHEDULE', 'لائحة الرسوم وأجور الخدمات'
        GOVERNANCE_MANUAL = 'GOVERNANCE_MANUAL', 'دليل الحوكمة ونظام العمل الداخلي'

    class RatificationStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة سياسة/لائحة'
        UNDER_LEGAL_REVIEW = 'UNDER_LEGAL_REVIEW', 'قيد المراجعة القانونية'
        LEGAL_CLEARED = 'LEGAL_CLEARED', 'مستوفية ومجازة قانونياً'
        NEEDS_LEGAL_REVISION = 'NEEDS_LEGAL_REVISION', 'معادة من الشؤون القانونية للتعديل الصياغي'
        SUBMITTED_TO_COUNCIL = 'SUBMITTED_TO_COUNCIL', 'مرفوعة لمجلس الإدارة للنظر والإقرار'
        COUNCIL_APPROVED = 'COUNCIL_APPROVED', 'مقرة من مجلس الإدارة'
        PENDING_RATIFICATION = 'PENDING_RATIFICATION', 'معروضة للمصادقة الوزارية'
        RATIFIED = 'RATIFIED', 'مصادق عليها بقرار وزاري'
        EFFECTIVE = 'EFFECTIVE', 'نافذة ومنشورة رسمياً'
        RETURNED_WITH_REMARKS = 'RETURNED_WITH_REMARKS', 'معادة للمجلس بملاحظات للتعديل'
        REJECTED = 'REJECTED', 'غير مصادق عليها'
        SUPERSEDED = 'SUPERSEDED', 'ملغاة / مستبدلة بإصدار أحدث'

    class TargetAudience(models.TextChoices):
        ALL_STAKEHOLDERS = 'ALL_STAKEHOLDERS', 'كافة الجهات (الجامعات، الإدارات، المراجعون، المجلس)'
        UNIVERSITIES_ONLY = 'UNIVERSITIES_ONLY', 'مؤسسات التعليم العالي والجامعات والكليات'
        INTERNAL_DIRECTORATES = 'INTERNAL_DIRECTORATES', 'الإدارات العامة والسكرتارية الداخلية'
        EXTERNAL_REVIEWERS = 'EXTERNAL_REVIEWERS', 'فرق وخبراء التقييم والمراجعة الخارجية'
        COUNCIL_GOVERNANCE = 'COUNCIL_GOVERNANCE', 'مجلس الإدارة والقيادة العليا والوزارة'

    reference_code = models.CharField(
        max_length=60,
        blank=True,
        verbose_name='الرقم المرجعي للائحة / السياسة'
    )
    title = models.CharField(max_length=255, verbose_name='عنوان السياسة / اللائحة العامة')
    policy_type = models.CharField(
        max_length=50,
        choices=PolicyType.choices,
        default=PolicyType.EXECUTIVE_REGULATION,
        verbose_name='نوع الوثيقة / اللائحة'
    )
    version_number = models.CharField(max_length=20, default='1.0', verbose_name='رقم الإصدار')
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='proposed_council_policies',
        verbose_name='المسؤول / الجهة المنشئة للمسودة'
    )
    proposing_department = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='الإدارة / الجهة المقترحة'
    )
    target_audience = models.CharField(
        max_length=30,
        choices=TargetAudience.choices,
        default=TargetAudience.ALL_STAKEHOLDERS,
        verbose_name='نطاق النشر والتطبيق الملزم'
    )
    supersedes_policy = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='superseded_by_policies',
        verbose_name='يستبدل الإصدار السابق'
    )
    council_session_ref = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='مرجع إقرار مجلس الإدارة (رقم وتاريخ الجلسة)'
    )
    council_meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='discussed_policies',
        verbose_name='جلسة المجلس المدرجة بها'
    )
    submission_date = models.DateField(default=timezone.now, verbose_name='تاريخ الإعداد / الإحالة')
    summary = models.TextField(verbose_name='خلاصة السياسة والأهداف الاستراتيجية')
    document_file = models.FileField(
        upload_to='policies/%Y/',
        blank=True,
        null=True,
        verbose_name='نسخة وثيقة السياسة / اللائحة (PDF)'
    )
    status = models.CharField(
        max_length=30,
        choices=RatificationStatus.choices,
        default=RatificationStatus.PENDING_RATIFICATION,
        verbose_name='موقف المراجعة والمصادقة والنفاذ'
    )
    legal_review_status = models.CharField(
        max_length=30,
        blank=True,
        verbose_name='نتيجة الفحص القانوني'
    )
    legal_opinion_notes = models.TextField(blank=True, verbose_name='مذكرة الرأي والمراجعة القانونية')
    legal_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legally_reviewed_policies',
        verbose_name='المراجع القانوني'
    )
    legal_reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرأي القانوني')
    linked_standard_version = models.ForeignKey(
        'standards.StandardVersion',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='governing_policies',
        verbose_name='إصدار المعايير الوطنية المرتبط (لأدلة المعايير)'
    )
    ministerial_decree_number = models.CharField(max_length=120, blank=True, verbose_name='رقم وتاريخ القرار الوزاري بالمصادقة والنفاذ')
    ratification_date = models.DateField(null=True, blank=True, verbose_name='تاريخ المصادقة الوزارية')
    effective_date = models.DateField(null=True, blank=True, verbose_name='تاريخ بدء العمل والنفاذ الرسمي')
    minister_directive = models.TextField(blank=True, verbose_name='توجيهات وقرار معالي الوزير')
    ratified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ratified_council_policies',
        verbose_name='المصادق (معالي الوزير)'
    )
    published_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ النشر والتعميم الرسمي')
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='published_council_policies',
        verbose_name='المسؤول الناشر'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'سياسة ولائحة المجلس العامة'
        verbose_name_plural = 'السياسات واللوائح العامة للمجلس'
        ordering = ['-submission_date', '-created_at']

    def __str__(self):
        return f"{self.title} v{self.version_number} ({self.get_status_display()})"

    @property
    def is_published_effective(self):
        return self.status in [
            self.RatificationStatus.RATIFIED,
            self.RatificationStatus.EFFECTIVE,
        ]


class PolicyAcknowledgment(models.Model):
    """
    سجل الإقرار بالعلم والالتزام والتنفيذ للوائح والسياسات النافذة
    من قبل الجامعات والكليات والإدارات العامة والمراجعين الخارجيين.
    """
    class ImplementationStatus(models.TextChoices):
        ACKNOWLEDGED = 'ACKNOWLEDGED', 'تم الاطلاع والعلم الرسمي'
        IN_IMPLEMENTATION = 'IN_IMPLEMENTATION', 'قيد التطبيق والتنفيذ'
        IMPLEMENTED = 'IMPLEMENTED', 'تم التنفيذ والالتزام الكامل'

    policy = models.ForeignKey(
        CouncilPolicy,
        on_delete=models.CASCADE,
        related_name='acknowledgments',
        verbose_name='اللائحة / السياسة'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='policy_acknowledgments',
        verbose_name='المسؤول المقر بالعلم'
    )
    institution = models.ForeignKey(
        'institutions.Institution',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='policy_acknowledgments',
        verbose_name='المؤسسة الجامعية (إن وجدت)'
    )
    implementation_status = models.CharField(
        max_length=25,
        choices=ImplementationStatus.choices,
        default=ImplementationStatus.ACKNOWLEDGED,
        verbose_name='حالة التنفيذ والالتزام'
    )
    compliance_notes = models.TextField(blank=True, verbose_name='ملاحظات التنفيذ أو الإجراءات المتخذة')
    acknowledged_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ ووقت الإقرار بالعلم')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'إقرار علم وتنفيذ لائحة/سياسة'
        verbose_name_plural = 'سجل إقرارات العلم والتنفيذ للوائح والسياسات'
        unique_together = [('policy', 'user')]
        ordering = ['-acknowledged_at']

    def __str__(self):
        return f"{self.user} - {self.policy.title} ({self.get_implementation_status_display()})"


class OfficialCircular(models.Model):
    """
    التعاميم والتوجيهات والوثائق التنظيمية الرسمية الصادرة عن القيادة العليا والوزارة
    والموزعة عبر سكرتارية الأمانة العامة (القسم 7) إلى الجامعات والإدارات والمراجعين.
    """
    class CircularType(models.TextChoices):
        MINISTERIAL_CIRCULAR = 'MINISTERIAL_CIRCULAR', 'تعميم وزاري رسمي'
        COUNCIL_DIRECTIVE = 'COUNCIL_DIRECTIVE', 'توجيه / تعميم من رئاسة مجلس الاعتماد'
        SECRETARIAT_CIRCULAR = 'SECRETARIAT_CIRCULAR', 'تعميم تنفيذي من الأمانة العامة'
        GUIDANCE_MANUAL = 'GUIDANCE_MANUAL', 'دليل إرشادي / وثيقة مرجعية رسمية'
        FEE_UPDATE_NOTICE = 'FEE_UPDATE_NOTICE', 'تعميم تحديث الرسوم وأجور الخدمات'

    circular_number = models.CharField(max_length=60, unique=True, verbose_name='رقم التعميم / الوثيقة الرسمي')
    title = models.CharField(max_length=255, verbose_name='عنوان التعميم / الوثيقة')
    circular_type = models.CharField(
        max_length=35,
        choices=CircularType.choices,
        default=CircularType.COUNCIL_DIRECTIVE,
        verbose_name='تصنيف التعميم / الوثيقة'
    )
    body = models.TextField(verbose_name='نص التعميم والتوجيهات الملزمة')
    attachment = models.FileField(
        upload_to='circulars/%Y/',
        blank=True,
        null=True,
        verbose_name='الوثيقة الرسمية المرفقة (PDF)'
    )
    target_audience = models.CharField(
        max_length=30,
        choices=CouncilPolicy.TargetAudience.choices,
        default=CouncilPolicy.TargetAudience.ALL_STAKEHOLDERS,
        verbose_name='الفئة المستهدفة بالتعميم'
    )
    linked_policy = models.ForeignKey(
        CouncilPolicy,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='circulars',
        verbose_name='اللائحة / السياسة المرتبطة (اختياري)'
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issued_official_circulars',
        verbose_name='المسؤول المُصدِر'
    )
    issue_date = models.DateField(default=timezone.now, verbose_name='تاريخ الإصدار')
    effective_date = models.DateField(null=True, blank=True, verbose_name='تاريخ بدء النفاذ')
    is_published = models.BooleanField(default=False, verbose_name='منشور ومعمم رسمياً')
    published_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ ووقت النشر')
    is_active = models.BooleanField(default=True, verbose_name='ساري المفعول')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تعميم ووثيقة رسمية'
        verbose_name_plural = 'سجل التعاميم والوثائق التنظيمية الرسمية'
        ordering = ['-issue_date', '-created_at']

    def __str__(self):
        return f"{self.circular_number}: {self.title}"


class CircularAcknowledgment(models.Model):
    """سجل تأكيد الاطلاع والعلم بالتعاميم الرسمية."""
    circular = models.ForeignKey(
        OfficialCircular,
        on_delete=models.CASCADE,
        related_name='acknowledgments',
        verbose_name='التعميم الرسمي'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='circular_acknowledgments',
        verbose_name='المستخدم المقر'
    )
    institution = models.ForeignKey(
        'institutions.Institution',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='circular_acknowledgments',
        verbose_name='المؤسسة الجامعية'
    )
    notes = models.TextField(blank=True, verbose_name='ملاحظات التنفيذ')
    acknowledged_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الاطلاع')

    class Meta:
        verbose_name = 'إقرار اطلاع على تعميم'
        verbose_name_plural = 'سجل إقرارات الاطلاع على التعاميم'
        unique_together = [('circular', 'user')]
        ordering = ['-acknowledged_at']

    def __str__(self):
        return f"{self.user} - {self.circular.circular_number}"


class SovereignTransaction(models.Model):
    """
    Centralized Sovereign Transaction and Official Correspondence Engine.
    Provides verifiable sender -> authorized recipient -> document -> audit movements across CAQA.
    """
    class TransactionType(models.TextChoices):
        NOMINATION_MEMO = 'NOMINATION_MEMO', 'مذكرة ترشيح مجلس الإدارة'
        PRESIDENTIAL_DECREE = 'PRESIDENTIAL_DECREE', 'قرار تعيين جمهوري'
        POLICY_RATIFICATION = 'POLICY_RATIFICATION', 'مصادقة على لائحة/سياسة'
        MEETING_INVITATION = 'MEETING_INVITATION', 'دعوة اجتماع مجلس الإدارة'
        ACCREDITATION_DECISION = 'ACCREDITATION_DECISION', 'قرار اعتماد أكاديمي رسمي'
        GRIEVANCE_APPEAL = 'GRIEVANCE_APPEAL', 'عريضة تظلم وطعن قانوني'
        OFFICIAL_MEMO = 'OFFICIAL_MEMO', 'مذكرة مراسلة وزارية/سيادية'
        APPLICATION_SUBMISSION = 'APPLICATION_SUBMISSION', 'تقديم طلب اعتماد جديد'
        PRESIDENT_ENDORSEMENT = 'PRESIDENT_ENDORSEMENT', 'مصادقة وتوقيع رئيس الجامعة'
        APPLICATION_APPROVAL = 'APPLICATION_APPROVAL', 'موافقة أو إرجاع طلب الاعتماد وتحديد الرسوم'
        SELF_STUDY_SUBMISSION = 'SELF_STUDY_SUBMISSION', 'تسليم تقرير التقييم الذاتي والشواهد'
        DESK_REVIEW_RESULT = 'DESK_REVIEW_RESULT', 'نتيجة الفحص المكتبي والاكتمال الشكلي'
        FINANCIAL_CLAIM_CLEARANCE = 'FINANCIAL_CLAIM_CLEARANCE', 'المطالبة المالية وسند الإبراء المالي'
        REVIEW_TEAM_ASSIGNMENT = 'REVIEW_TEAM_ASSIGNMENT', 'تشكيل وتكليف فريق المراجعة الخارجية'
        COI_DECLARATION = 'COI_DECLARATION', 'إقرار الحيادية وعدم تضارب المصالح'
        SITE_VISIT_NOTICE = 'SITE_VISIT_NOTICE', 'خطة وجدول الزيارة الميدانية'
        DRAFT_EXTERNAL_REPORT = 'DRAFT_EXTERNAL_REPORT', 'مسودة تقرير التقييم الخارجي وحق الرد'
        INSTITUTION_REPLY = 'INSTITUTION_REPLY', 'مذكرة رد المؤسسة الرسمي'
        FINAL_EXTERNAL_REPORT = 'FINAL_EXTERNAL_REPORT', 'التقرير النهائي لفريق التقييم الخارجي'
        COMPARISON_REPORT_REFERRAL = 'COMPARISON_REPORT_REFERRAL', 'إحالة تقرير المقارنة التحليلي لمجلس الإدارة'
        SURVEILLANCE_REPORT = 'SURVEILLANCE_REPORT', 'تقرير وخطة التحسين والرقابة الدورية'

    class TransactionStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة معاملة'
        SUBMITTED = 'SUBMITTED', 'مرسلة ومقيدة رسمياً'
        RECEIVED = 'RECEIVED', 'مستلمة بالديوان المختص'
        UNDER_REVIEW = 'UNDER_REVIEW', 'قيد الدراسة والمراجعة'
        RETURNED_FOR_COMPLETION = 'RETURNED_FOR_COMPLETION', 'معادة للاستكمال'
        APPROVED = 'APPROVED', 'معتمدة / مصادق عليها'
        REJECTED = 'REJECTED', 'معتذر عنها / مرفوضة'
        FORWARDED = 'FORWARDED', 'محالة لجهة الاختصاص'
        COMPLETED = 'COMPLETED', 'منجزة ونافذة'
        ARCHIVED = 'ARCHIVED', 'مؤرشفة بالسجل العام'

    reference_number = models.CharField(
        max_length=60,
        unique=True,
        verbose_name='رقم القيد السيادي الموحد'
    )
    transaction_type = models.CharField(
        max_length=40,
        choices=TransactionType.choices,
        verbose_name='نوع المعاملة السيادية'
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='sent_sovereign_transactions',
        verbose_name='المستخدم الراسل'
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_sovereign_transactions',
        verbose_name='المستخدم المستلم المختص'
    )
    sending_authority = models.CharField(max_length=150, verbose_name='الجهة أو الديوان الراسل')
    receiving_authority = models.CharField(max_length=150, verbose_name='الجهة أو الديوان المستلم')
    subject = models.CharField(max_length=255, verbose_name='موضوع المعاملة')
    description = models.TextField(verbose_name='بيان ومحتوى المعاملة والمرفقات')
    official_document = models.FileField(
        upload_to='transactions/%Y/',
        blank=True,
        null=True,
        verbose_name='الوثيقة أو المذكرة الرسمية المرفقة'
    )
    submission_date = models.DateTimeField(default=timezone.now, verbose_name='تاريخ القيد والإرسال')
    status = models.CharField(
        max_length=35,
        choices=TransactionStatus.choices,
        default=TransactionStatus.SUBMITTED,
        verbose_name='حالة المعاملة'
    )
    action_reason = models.TextField(blank=True, verbose_name='أسباب ومسوغات القرار أو التوجيه')
    
    # Contextual linkages
    meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
        verbose_name='جلسة المجلس المرتبطة'
    )
    application = models.ForeignKey(
        'accreditation.AccreditationApplication',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
        verbose_name='طلب الاعتماد المرتبط'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'معاملة ومراسلة سيادية موحدة'
        verbose_name_plural = 'سجل المعاملات والمراسلات السيادية الموحدة'
        ordering = ['-submission_date', '-created_at']

    def __str__(self):
        return f"{self.reference_number}: {self.subject} ({self.get_status_display()})"

    def transition_to(self, new_status, actor, reason=''):
        """Performs a controlled, auditable status transition."""
        old_status = self.status
        self.status = new_status
        if reason:
            self.action_reason = reason
        self.save()
        TransactionMovementHistory.objects.create(
            transaction=self,
            from_status=old_status,
            to_status=new_status,
            actor=actor,
            notes=reason
        )

    @classmethod
    def record_lifecycle_movement(
        cls,
        transaction_type,
        subject,
        description,
        sender=None,
        recipient=None,
        sending_authority='',
        receiving_authority='',
        status=None,
        action_reason='',
        from_status='DRAFT',
        application=None,
        meeting=None,
        official_document=None,
        prefix='TX',
    ):
        """
        Records a verifiable transaction and movement history entry in the Central Sovereign Transaction Engine.
        """
        status = status or cls.TransactionStatus.SUBMITTED
        if not sending_authority and sender:
            if getattr(sender, 'institution', None):
                sending_authority = f"{sender.institution.name} ({sender.get_role_display()})"
            else:
                sending_authority = f"مجلس الاعتماد الأكاديمي ({sender.get_role_display()})"
        if not receiving_authority and recipient:
            if getattr(recipient, 'institution', None):
                receiving_authority = f"{recipient.institution.name} ({recipient.get_role_display()})"
            else:
                receiving_authority = f"مجلس الاعتماد الأكاديمي ({recipient.get_role_display()})"

        ref_num = f"{prefix}-{timezone.now().year}-{uuid.uuid4().hex[:8].upper()}"
        while cls.objects.filter(reference_number=ref_num).exists():
            ref_num = f"{prefix}-{timezone.now().year}-{uuid.uuid4().hex[:8].upper()}"

        trx = cls.objects.create(
            reference_number=ref_num,
            transaction_type=transaction_type,
            sender=sender if (sender and getattr(sender, 'is_authenticated', False)) else None,
            recipient=recipient if (recipient and getattr(recipient, 'is_authenticated', False)) else None,
            sending_authority=sending_authority or 'مجلس الاعتماد الأكاديمي',
            receiving_authority=receiving_authority or 'الأمانة العامة لمجلس الاعتماد',
            subject=subject[:255],
            description=description,
            official_document=official_document,
            status=status,
            action_reason=action_reason,
            application=application,
            meeting=meeting,
        )
        TransactionMovementHistory.objects.create(
            transaction=trx,
            from_status=from_status,
            to_status=status,
            actor=sender if (sender and getattr(sender, 'is_authenticated', False)) else None,
            notes=action_reason or description[:255],
        )
        return trx


class TransactionMovementHistory(models.Model):
    transaction = models.ForeignKey(
        SovereignTransaction,
        on_delete=models.CASCADE,
        related_name='movements',
        verbose_name='المعاملة السيادية'
    )
    from_status = models.CharField(max_length=35, verbose_name='من حالة')
    to_status = models.CharField(max_length=35, verbose_name='إلى حالة')
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        verbose_name='المستخدم المنفذ'
    )
    notes = models.TextField(blank=True, verbose_name='ملاحظات ومسوغات الإجراء')
    timestamp = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ وساعة الإجراء')

    class Meta:
        verbose_name = 'حركة قيد المعاملة السيادية'
        verbose_name_plural = 'سجل حركات وتدرج المعاملات السيادية'
        ordering = ['-timestamp']


class CouncilEvaluationDossier(models.Model):
    """
    المرحلة الثالثة: ملف التقييم الجامع الذي يجمع فيه أمين عام المجلس كافة التقارير:
    1. التقرير النهائي للتقييم الخارجي (وارد من مدير عام التقييم والمراجعة الخارجية)
    2. تقرير طلب الاعتماد الرسمي بالتوقيعات والتكلفة (وارد من مدير عام الاعتماد والتراخيص)
    3. تقرير التقييم الذاتي والأدلة والشواهد — المعدل أو الأصلي (وارد من مدير عام الاعتماد والتراخيص)
    4. إشعار وسند الإخلاء المالي
    ثم يُرسل إلى رئيس مجلس الاعتماد لإدراجه في جلسة مجلس الإدارة وعرضه على الأعضاء والتصويت عليه.
    """
    class DossierStatus(models.TextChoices):
        COLLECTING_REPORTS = 'COLLECTING_REPORTS', 'بانتظار استكمال ورود التقارير من الإدارتين'
        READY_FOR_COMPILATION = 'READY_FOR_COMPILATION', 'مكتمل الورود — بانتظار تجميع أمين عام المجلس'
        SENT_TO_CHAIRMAN = 'SENT_TO_CHAIRMAN', 'مُرسل إلى رئيس مجلس الاعتماد'
        DOCKETED_IN_MEETING = 'DOCKETED_IN_MEETING', 'مدرج في جلسة مجلس الإدارة'
        DECIDED = 'DECIDED', 'صدر فيه قرار مجلس الإدارة النهائي'

    application = models.OneToOneField(
        'accreditation.AccreditationApplication',
        on_delete=models.CASCADE,
        related_name='council_dossier',
        verbose_name='طلب الاعتماد المرتبط'
    )
    dossier_number = models.CharField(max_length=60, unique=True, verbose_name='رقم ملف التقييم الجامع')
    title = models.CharField(max_length=255, verbose_name='عنوان ملف التقييم الجامع')
    status = models.CharField(
        max_length=30,
        choices=DossierStatus.choices,
        default=DossierStatus.COLLECTING_REPORTS,
        verbose_name='حالة ملف التقييم الجامع'
    )

    # 1. Receipt from DG Evaluation & External Review (التقرير النهائي للتقييم الخارجي)
    dg_eval_sent = models.BooleanField(default=False, verbose_name='تم إرسال التقرير النهائي من مدير عام التقييم')
    dg_eval_sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dg_eval_sent_dossiers',
        verbose_name='مدير عام التقييم المرسِل'
    )
    dg_eval_sent_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال مدير عام التقييم')
    dg_eval_notes = models.TextField(blank=True, verbose_name='ملاحظات مدير عام التقييم عند الإحالة للأمين العام')

    # 2. Receipt from DG Accreditation & Licensing (تقرير الطلب + التقييم الذاتي والشواهد)
    dg_acc_sent = models.BooleanField(default=False, verbose_name='تم إرسال تقرير الطلب والتقييم الذاتي والشواهد من مدير عام الاعتماد')
    dg_acc_sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dg_acc_sent_dossiers',
        verbose_name='مدير عام الاعتماد المرسِل'
    )
    dg_acc_sent_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال مدير عام الاعتماد')
    dg_acc_notes = models.TextField(blank=True, verbose_name='ملاحظات مدير عام الاعتماد عند الإحالة للأمين العام')

    # 3. Compilation & Dispatch to Council Chairman by Secretary General (أمين عام المجلس)
    compiled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='compiled_council_dossiers',
        verbose_name='أمين عام المجلس مُجمّع الملف'
    )
    compiled_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ تجميع الملف الجامع')
    sent_to_chairman_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إرسال الملف الجامع لرئيس المجلس')
    secgen_executive_memo = models.TextField(blank=True, verbose_name='مذكرة وخلاصة أمين عام المجلس المرفقة')
    financial_clearance_summary = models.TextField(blank=True, verbose_name='ملخص إشعار وسند الإخلاء المالي')

    # Included components flags
    application_report_included = models.BooleanField(default=True, verbose_name='تضمين تقرير الطلب بالتوقيعات والتكلفة')
    self_study_included = models.BooleanField(default=True, verbose_name='تضمين التقييم الذاتي والأدلة والشواهد')
    final_external_report_included = models.BooleanField(default=True, verbose_name='تضمين التقرير النهائي للتقييم الخارجي')
    financial_clearance_included = models.BooleanField(default=True, verbose_name='تضمين إشعار الإخلاء المالي')

    # Linked Council Meeting once docketed by Chairman
    docketed_meeting = models.ForeignKey(
        CouncilMeeting,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='docketed_dossiers',
        verbose_name='جلسة مجلس الإدارة المدرج فيها الملف'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ملف التقييم الجامع للمجلس'
        verbose_name_plural = 'ملفات التقييم الجامعة المرفوعة لمجلس الإدارة'
        ordering = ['-updated_at']

    def __str__(self):
        return f"[{self.dossier_number}] {self.title}"

    @property
    def is_ready_for_secgen_compilation(self):
        return bool(self.dg_eval_sent and self.dg_acc_sent)

    @property
    def latest_invoice(self):
        return self.application.invoices.order_by('-issued_at').first()

    @property
    def is_financially_cleared(self):
        inv = self.latest_invoice
        return bool(inv and inv.status == 'PAID')


# ==============================================================================
# PHASE 9: EXECUTION & PUBLIC PROMULGATION MODELS (التنفيذ والإشهار)
# ==============================================================================

class AccreditationExternalNotice(models.Model):
    """
    Official External Notification Memo (مذكرة الإخطار الرسمية الخارجية):
    Drafted by General Secretariat (Secretary General's Office), signed & dispatched by Council Chairman
    to the Ministry of Higher Education and relevant regulatory bodies (e.g. Supreme Medical Council,
    Engineering/Professional Syndicates), with formal receipt/inclusion acknowledgment by the Ministry.
    """
    class AuthorityType(models.TextChoices):
        MINISTRY_HIGHER_ED = 'MINISTRY_HIGHER_ED', 'وزارة التعليم العالي والبحث العلمي'
        SUPREME_MEDICAL_COUNCIL = 'SUPREME_MEDICAL_COUNCIL', 'المجلس الطبي الأعلى'
        ENGINEERING_SYNDICATE = 'ENGINEERING_SYNDICATE', 'نقابة المهندسين / النقابات المهنية'
        OTHER_REGULATORY_BODY = 'OTHER_REGULATORY_BODY', 'جهة سيادية أو تنظيمية ذات علاقة'

    class NoticeStatus(models.TextChoices):
        DRAFT_BY_SECGEN = 'DRAFT_BY_SECGEN', 'مسودة قيد الإعداد بمكتب الأمين العام'
        SENT_FOR_CHAIRMAN_SIGN = 'SENT_FOR_CHAIRMAN_SIGN', 'مرفوعة لتوقيع رئيس المجلس'
        SIGNED_AND_DISPATCHED = 'SIGNED_AND_DISPATCHED', 'موقّعة ومُرسلة رسمياً للجهة المستلمة'
        ACKNOWLEDGED_BY_MINISTRY = 'ACKNOWLEDGED_BY_MINISTRY', 'تم الاستلام والإدراج في قوائم التعليم المعتمد والتنسيق'

    decision = models.ForeignKey(
        AccreditationDecision,
        on_delete=models.CASCADE,
        related_name='external_notices',
        verbose_name='قرار الاعتماد'
    )
    certificate = models.ForeignKey(
        AccreditationCertificate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='external_notices',
        verbose_name='شهادة الاعتماد المرفقة'
    )
    notice_number = models.CharField(
        max_length=80,
        unique=True,
        verbose_name='رقم مذكرة الإخطار الرسمية'
    )
    target_authority_type = models.CharField(
        max_length=40,
        choices=AuthorityType.choices,
        default=AuthorityType.MINISTRY_HIGHER_ED,
        verbose_name='نوع الجهة المستلمة'
    )
    target_authority_name = models.CharField(
        max_length=255,
        verbose_name='اسم الجهة المستلمة بالتفصيل'
    )
    memo_subject = models.CharField(
        max_length=300,
        verbose_name='موضوع مذكرة الإخطار'
    )
    memo_body = models.TextField(
        verbose_name='نص مذكرة الإخطار الرسمية'
    )
    status = models.CharField(
        max_length=35,
        choices=NoticeStatus.choices,
        default=NoticeStatus.DRAFT_BY_SECGEN,
        verbose_name='حالة المذكرة'
    )

    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prepared_external_notices',
        verbose_name='مُعد المسودة (الأمانة العامة)'
    )
    signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='signed_external_notices',
        verbose_name='الموقّع (رئيس المجلس)'
    )
    signed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ التوقيع')
    dispatched_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الإرسال الرسمي')

    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='acknowledged_external_notices',
        verbose_name='المسؤول المؤكد للاستلام (الوزارة)'
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ تأكيد الاستلام والإدراج')
    ministry_acknowledgment_notes = models.TextField(
        blank=True,
        verbose_name='ملاحظات الوزارة وإفادة الإدراج في قوائم التنسيق والقبول'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'مذكرة إخطار خارجية رسمية'
        verbose_name_plural = 'مذكرات الإخطار الخارجية (الوزارة والجهات السيادية)'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.notice_number}] {self.target_authority_name} - {self.get_status_display()}"


class AccreditationPressRelease(models.Model):
    """
    Official Press Release & Public Announcement (البيان الصحفي والإعلان العام):
    Authored and published by MEDIA_DIRECTOR (مدير الإعلام والعلاقات العامة بالأمانة العامة).
    Strictly gated until BOTH:
      1) certificate.is_published_in_registry == True
      2) Ministry of Higher Education notice is SIGNED_AND_DISPATCHED or ACKNOWLEDGED_BY_MINISTRY
    """
    class ReleaseStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة بيان صحفي'
        PUBLISHED = 'PUBLISHED', 'منشور رسمياً للجمهور ووسائل الإعلام'

    certificate = models.OneToOneField(
        AccreditationCertificate,
        on_delete=models.CASCADE,
        related_name='press_release',
        verbose_name='شهادة الاعتماد'
    )
    decision = models.ForeignKey(
        AccreditationDecision,
        on_delete=models.CASCADE,
        related_name='press_releases',
        verbose_name='قرار الاعتماد'
    )
    release_number = models.CharField(
        max_length=80,
        unique=True,
        verbose_name='رقم البيان الصحفي الرسمي'
    )
    headline = models.CharField(
        max_length=300,
        verbose_name='العنوان الرئيسي للخبر / البيان الصحفي'
    )
    summary = models.TextField(
        verbose_name='ملخص البيان للجمهور والطلبة وأولياء الأمور'
    )
    full_body = models.TextField(
        verbose_name='النص الكامل للبيان الصحفي الرسمي'
    )
    channels_published = models.CharField(
        max_length=300,
        default='الموقع الإلكتروني الرسمي للمجلس، الصفحات الرسمية الموثقة، وكالة الأنباء الرسمية',
        verbose_name='قنوات النشر المعتمدة'
    )
    status = models.CharField(
        max_length=25,
        choices=ReleaseStatus.choices,
        default=ReleaseStatus.DRAFT,
        verbose_name='حالة النشر الإعلامي'
    )
    authored_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authored_press_releases',
        verbose_name='مُعد البيان'
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='published_press_releases',
        verbose_name='ناشر البيان (مدير الإعلام)'
    )
    published_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ النشر الرسمي للجمهور')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'بيان صحفي وإعلان عام'
        verbose_name_plural = 'البيانات الصحفية والإعلانات العامة للاعتماد'
        ordering = ['-published_at', '-created_at']

    def __str__(self):
        return f"[{self.release_number}] {self.headline}"


# ==============================================================================
# Interactive Media Center: News Posts, Reactions, Comments & Bottom News Ticker
# المركز الإعلامي التفاعلي: المنشورات الإخبارية (صور/فيديو) والتفاعل وشريط الأخبار المتحرك
# ==============================================================================
from apps.decisions.media_validators import (
    validate_hex_color,
    validate_news_image,
    validate_news_video,
)


class MediaNewsPost(models.Model):
    """
    Rich news post published by the Media Director (MEDIA_DIRECTOR / ADMIN) covering
    CAQA news, Yemeni Higher Education news, portal updates, and workshops/events,
    supporting optional images and short videos plus user likes/dislikes/comments.
    """
    class PostCategory(models.TextChoices):
        COUNCIL_NEWS = 'COUNCIL_NEWS', 'أخبار مجلس الاعتماد الأكاديمي'
        HIGHER_ED_NEWS = 'HIGHER_ED_NEWS', 'أخبار التعليم العالي في اليمن'
        PORTAL_UPDATES = 'PORTAL_UPDATES', 'تحديثات وأخبار النظام الرقمي'
        EVENTS_WORKSHOPS = 'EVENTS_WORKSHOPS', 'فعاليات وورش عمل وتدريب'
        GENERAL_ANNOUNCEMENT = 'GENERAL_ANNOUNCEMENT', 'إعلانات وتنويهات عامة'

    title = models.CharField(
        max_length=260,
        verbose_name='عنوان الخبر / المنشور',
    )
    category = models.CharField(
        max_length=30,
        choices=PostCategory.choices,
        default=PostCategory.COUNCIL_NEWS,
        db_index=True,
        verbose_name='تصنيف المنشور',
    )
    summary = models.TextField(
        blank=True,
        verbose_name='ملخص مختصر للخبر (اختياري)',
    )
    body = models.TextField(
        verbose_name='المحتوى الكامل للمنشور الإخباري',
    )
    image = models.FileField(
        upload_to='media_center/images/%Y/%m/',
        blank=True,
        null=True,
        validators=[validate_news_image],
        verbose_name='صورة مرفقة بالمنشور (اختياري — حتى 8MB)',
    )
    video = models.FileField(
        upload_to='media_center/videos/%Y/%m/',
        blank=True,
        null=True,
        validators=[validate_news_video],
        verbose_name='فيديو قصير مرفق بالمنشور (اختياري — MP4/WebM حتى 25MB)',
    )
    is_pinned = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='تثبيت المنشور في أعلى الصفحة',
    )
    is_published = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='منشور ومرئي للمستخدمين',
    )
    allow_comments = models.BooleanField(
        default=True,
        verbose_name='السماح بالتعليقات على المنشور',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='media_news_posts',
        verbose_name='الناشر (مدير الإعلام)',
    )
    published_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name='تاريخ النشر',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'منشور إخباري (المركز الإعلامي)'
        verbose_name_plural = 'المنشورات الإخبارية في المركز الإعلامي'
        ordering = ['-is_pinned', '-published_at', '-id']

    def __str__(self):
        return f"[{self.get_category_display()}] {self.title[:70]}"

    @property
    def likes_count(self) -> int:
        return self.reactions.filter(reaction_type=MediaPostReaction.ReactionType.LIKE).count()

    @property
    def dislikes_count(self) -> int:
        return self.reactions.filter(reaction_type=MediaPostReaction.ReactionType.DISLIKE).count()

    @property
    def visible_comments_count(self) -> int:
        return self.comments.filter(is_hidden=False).count()


class MediaPostReaction(models.Model):
    """Stores a single Like or Dislike per authenticated user per MediaNewsPost."""
    class ReactionType(models.TextChoices):
        LIKE = 'LIKE', 'إعجاب'
        DISLIKE = 'DISLIKE', 'غير إعجاب'

    post = models.ForeignKey(
        MediaNewsPost,
        on_delete=models.CASCADE,
        related_name='reactions',
        verbose_name='المنشور الإخباري',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='media_post_reactions',
        verbose_name='المستخدم',
    )
    reaction_type = models.CharField(
        max_length=12,
        choices=ReactionType.choices,
        db_index=True,
        verbose_name='نوع التفاعل',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تفاعل مع منشور إخباري'
        verbose_name_plural = 'تفاعلات المنشورات الإخبارية'
        constraints = [
            models.UniqueConstraint(
                fields=['post', 'user'],
                name='unique_media_post_user_reaction',
            )
        ]

    def __str__(self):
        return f"{self.user.username} -> {self.get_reaction_type_display()} ({self.post_id})"


class MediaPostComment(models.Model):
    """User comment on a MediaNewsPost with moderation support for Media Director / Admin."""
    post = models.ForeignKey(
        MediaNewsPost,
        on_delete=models.CASCADE,
        related_name='comments',
        verbose_name='المنشور الإخباري',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='media_post_comments',
        verbose_name='المعلّق',
    )
    body = models.TextField(
        max_length=1500,
        verbose_name='نص التعليق',
    )
    is_hidden = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='مخفي إشرافياً',
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='moderated_media_comments',
        verbose_name='المشرف المعدّل',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تعليق على منشور إخباري'
        verbose_name_plural = 'تعليقات المنشورات الإخبارية'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.user.username}: {self.body[:50]}"


class NewsTickerItem(models.Model):
    """
    Plain-text news ticker entry managed by Media Director (MEDIA_DIRECTOR / ADMIN),
    rendered horizontally in the slim fixed bottom bar with customizable per-item text color.
    """
    PRESET_COLORS = [
        ('#FFFFFF', 'أبيض ناصع'),
        ('#FACC15', 'ذهبي رسمي'),
        ('#4ADE80', 'أخضر زمردي'),
        ('#38BDF8', 'سماوي مشرق'),
        ('#FB923C', 'برتقالي تنبيهي'),
        ('#F87171', 'أحمر عاجل'),
        ('#E879F9', 'بنفسجي فاتح'),
    ]

    text = models.CharField(
        max_length=320,
        verbose_name='نص الخبر في الشريط المتحرك (نص فقط)',
    )
    text_color = models.CharField(
        max_length=7,
        default='#FFFFFF',
        validators=[validate_hex_color],
        verbose_name='لون النص في الشريط',
    )
    display_order = models.PositiveIntegerField(
        default=10,
        db_index=True,
        verbose_name='ترتيب الظهور',
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='مفعّل في الشريط',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_ticker_items',
        verbose_name='أُضيف بواسطة',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'خبر في الشريط المتحرك'
        verbose_name_plural = 'أخبار الشريط المتحرك السفلي'
        ordering = ['display_order', '-updated_at', '-id']

    def __str__(self):
        return f"[{self.display_order}] {self.text[:60]}"


class NewsTickerSettings(models.Model):
    """Singleton global configuration for the slim fixed bottom news ticker."""
    class TickerSpeed(models.TextChoices):
        SLOW = 'SLOW', 'بطيء (مريح للقراءة)'
        MEDIUM = 'MEDIUM', 'متوسط (افتراضي)'
        FAST = 'FAST', 'سريع'

    SPEED_SECONDS_MAP = {
        'SLOW': 55,
        'MEDIUM': 34,
        'FAST': 20,
    }

    is_enabled = models.BooleanField(
        default=True,
        verbose_name='تفعيل عرض شريط الأخبار السفلي في لوحات التحكم',
    )
    speed = models.CharField(
        max_length=10,
        choices=TickerSpeed.choices,
        default=TickerSpeed.MEDIUM,
        verbose_name='سرعة حركة النص',
    )
    background_color = models.CharField(
        max_length=7,
        default='#0B1F3A',
        validators=[validate_hex_color],
        verbose_name='لون خلفية الشريط',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_ticker_settings',
        verbose_name='آخر تحديث بواسطة',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'إعدادات شريط الأخبار المتحرك'
        verbose_name_plural = 'إعدادات شريط الأخبار المتحرك'

    def __str__(self):
        return f"شريط الأخبار ({'مفعّل' if self.is_enabled else 'متوقف'} — {self.get_speed_display()})"

    @property
    def duration_seconds(self) -> int:
        return self.SPEED_SECONDS_MAP.get(self.speed, 34)

    @classmethod
    def get_solo(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj


# ==============================================================================
# MOHE <-> CAQA INTEROPERABILITY MODELS (التنفيذ المشترك والتقرير الوطني — م41)
# ==============================================================================

class JointEnforcementOrder(models.Model):
    """
    Bidirectional formal enforcement & coordination order linking:
      - CAQA Board Decisions (Suspension / Revocation / Tiered Accreditation / Capacity Recommendations)
        --> Ministry of Higher Education (Minister, Unified Admissions Director, Educational Sector, Supreme Council)
      - Ministry of Higher Education Sanctions (Admissions Freeze / Capacity Reduction / License Revocation)
        --> CAQA Leadership & Secretariat (Emergency Accreditation Review / Application Hold)
    """
    class OrderDirection(models.TextChoices):
        CAQA_TO_MINISTRY = 'CAQA_TO_MINISTRY', 'من مجلس الاعتماد إلى وزارة التعليم العالي'
        MINISTRY_TO_CAQA = 'MINISTRY_TO_CAQA', 'من وزارة التعليم العالي إلى مجلس الاعتماد'

    class ActionType(models.TextChoices):
        FREEZE_ADMISSIONS = 'FREEZE_ADMISSIONS', 'إيقاف القبول مؤقتاً في بوابة التنسيق الموحد'
        REDUCE_CAPACITY = 'REDUCE_CAPACITY', 'تخفيض الطاقة الاستيعابية المعتمدة'
        REVOKE_LICENSE_CLOSURE = 'REVOKE_LICENSE_CLOSURE', 'سحب الترخيص وإغلاق البرنامج/الكيان'
        SUSPEND_ACCREDITATION_REVIEW = 'SUSPEND_ACCREDITATION_REVIEW', 'مراجعة/تعليق طارئ لملف أو شهادة الاعتماد'
        UPDATE_ACCREDITED_ADMISSIONS = 'UPDATE_ACCREDITED_ADMISSIONS', 'تحديث قوائم التعليم المعتمد والتنسيق والقبول'
        LIFT_RESTRICTIONS = 'LIFT_RESTRICTIONS', 'رفع التجميد وإعادة فتح القبول والطاقة الاستيعابية'

    class OrderStatus(models.TextChoices):
        PENDING_MINISTRY_APPROVAL = 'PENDING_MINISTRY_APPROVAL', 'بانتظار اعتماد وتوجيه معالي الوزير'
        REFERRED_TO_ADMISSIONS = 'REFERRED_TO_ADMISSIONS', 'محال للإدارة العامة للقبول والتنسيق للتنفيذ'
        PENDING_CAQA_REVIEW = 'PENDING_CAQA_REVIEW', 'محال لمجلس الاعتماد للمراجعة والتنفيذ'
        EXECUTED = 'EXECUTED', 'تم التنفيذ الفعلي والتحديث في المنظومة'
        LIFTED = 'LIFTED', 'تم رفع الإجراء بعد استيفاء المتطلبات'
        REJECTED = 'REJECTED', 'معتذر عنه / لم يُعتمد'

    order_number = models.CharField(
        max_length=80,
        unique=True,
        verbose_name='رقم أمر التنفيذ / التوجيه المشترك',
    )
    direction = models.CharField(
        max_length=25,
        choices=OrderDirection.choices,
        default=OrderDirection.CAQA_TO_MINISTRY,
        db_index=True,
        verbose_name='اتجاه التكامل والتنفيذ',
    )
    action_type = models.CharField(
        max_length=35,
        choices=ActionType.choices,
        db_index=True,
        verbose_name='نوع الإجراء التنفيذي المطلوب',
    )
    status = models.CharField(
        max_length=30,
        choices=OrderStatus.choices,
        default=OrderStatus.PENDING_MINISTRY_APPROVAL,
        db_index=True,
        verbose_name='حالة التنفيذ',
    )
    institution = models.ForeignKey(
        'institutions.Institution',
        on_delete=models.CASCADE,
        related_name='joint_enforcement_orders',
        verbose_name='المؤسسة التعليمية المعنية',
    )
    college = models.ForeignKey(
        'institutions.College',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='الكلية المعنية (إن وجدت)',
    )
    program = models.ForeignKey(
        'institutions.AcademicProgram',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='البرنامج الأكاديمي المعني (إن وجد)',
    )
    decision = models.ForeignKey(
        AccreditationDecision,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='قرار مجلس الاعتماد المرتبط',
    )
    certificate = models.ForeignKey(
        AccreditationCertificate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='شهادة الاعتماد المرتبطة',
    )
    opening_request = models.ForeignKey(
        'institutions.OpeningRequest',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='طلب الافتتاح / الترخيص المرتبط',
    )
    surveillance_cycle = models.ForeignKey(
        'surveillance.ImprovementSurveillanceCycle',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='ملف التحسين والمتابعة المرتبط',
    )
    external_notice = models.ForeignKey(
        AccreditationExternalNotice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='joint_enforcement_orders',
        verbose_name='مذكرة الإخطار الخارجية المرتبطة',
    )
    source_decree_ref = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='مرجع القرار الصادر (قرار المجلس أو القرار الوزاري)',
    )
    previous_seat_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='الطاقة الاستيعابية السابقة (مقعد)',
    )
    recommended_seat_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='الطاقة الاستيعابية المقررة / المقترحة (مقعد)',
    )
    justification = models.TextField(verbose_name='المبررات القانونية والفنية والحيثيات')
    minister_directive = models.TextField(blank=True, verbose_name='توجيه واعتماد معالي وزير التعليم العالي')
    execution_notes = models.TextField(blank=True, verbose_name='ملاحظات وتأكيد التنفيذ الفعلي')
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issued_joint_orders',
        verbose_name='الجهة / المسؤول المُصدر',
    )
    minister_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='minister_approved_joint_orders',
        verbose_name='اعتماد معالي الوزير بواسطة',
    )
    minister_approved_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ اعتماد الوزير')
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='executed_joint_orders',
        verbose_name='المسؤول المنفّذ',
    )
    executed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ التنفيذ الفعلي')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'أمر تنفيذ وجزاء مشترك (الوزارة ↔ المجلس)'
        verbose_name_plural = 'أوامر التنفيذ والجزاءات المشتركة (الوزارة ↔ المجلس)'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.order_number}] {self.get_action_type_display()} — {self.institution.name}"

    @classmethod
    def generate_order_number(cls, prefix='JEO'):
        year = timezone.now().year
        seq = cls.objects.count() + 1
        candidate = f"{prefix}-{year}-{seq:04d}"
        while cls.objects.filter(order_number=candidate).exists():
            seq += 1
            candidate = f"{prefix}-{year}-{seq:04d}"
        return candidate


class NationalQualityStatusReport(models.Model):
    """
    Statutory Periodic/Annual National Higher Education Quality Status Report
    required under Article (41) of Yemen Higher Education Law No. 13 of 2010:
    Prepared by CAQA Chairman/SecGen and submitted to H.E. Minister of Higher Education
    and the Supreme Council for Higher Education for sovereign policy alignment.
    """
    class PeriodType(models.TextChoices):
        ANNUAL = 'ANNUAL', 'تقرير سنوي شامل'
        SEMI_ANNUAL = 'SEMI_ANNUAL', 'تقرير نصف سنوي دوري'
        SPECIAL = 'SPECIAL', 'تقرير استثنائي / قطاعي'

    class ReportStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'مسودة قيد الإعداد'
        SUBMITTED_TO_MINISTER = 'SUBMITTED_TO_MINISTER', 'مرفوع إلى معالي وزير التعليم العالي'
        MINISTER_ENDORSED = 'MINISTER_ENDORSED', 'معتمد بتوجيهات معالي الوزير'
        SUBMITTED_TO_SUPREME_COUNCIL = 'SUBMITTED_TO_SUPREME_COUNCIL', 'مرفوع إلى المجلس الأعلى للتعليم العالي'
        ADOPTED_PUBLISHED = 'ADOPTED_PUBLISHED', 'مُقرّ ومعتمد سيادياً'

    report_number = models.CharField(
        max_length=80,
        unique=True,
        verbose_name='رقم التقرير الوطني',
    )
    title = models.CharField(
        max_length=255,
        verbose_name='عنوان التقرير الوطني لحالة جودة التعليم العالي',
    )
    academic_year = models.CharField(
        max_length=25,
        default='2025/2026',
        verbose_name='العام الجامعي / الأكاديمي',
    )
    period_type = models.CharField(
        max_length=20,
        choices=PeriodType.choices,
        default=PeriodType.ANNUAL,
        verbose_name='دورية التقرير',
    )
    status = models.CharField(
        max_length=35,
        choices=ReportStatus.choices,
        default=ReportStatus.DRAFT,
        db_index=True,
        verbose_name='حالة التقرير',
    )
    executive_summary = models.TextField(verbose_name='الملخص التنفيذي لحالة جودة التعليم العالي')
    key_challenges = models.TextField(blank=True, verbose_name='أبرز التحديات والفجوات المرصودة على المستوى الوطني')
    strategic_recommendations = models.TextField(
        blank=True,
        verbose_name='التوصيات الاستراتيجية المرفوعة لمعالي الوزير والمجلس الأعلى',
    )
    metrics_snapshot = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='لقطة المؤشرات الإحصائية الوطنية المعتمدة',
    )
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='prepared_national_quality_reports',
        verbose_name='مُعد التقرير',
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_national_quality_reports',
        verbose_name='موقّع ورافع التقرير (رئيس المجلس)',
    )
    submitted_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ الرفع الرسمي')
    minister_directives = models.TextField(blank=True, verbose_name='توجيهات وملاحظات معالي وزير التعليم العالي')
    minister_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='minister_reviewed_quality_reports',
        verbose_name='مُعتمد التوجيه الوزاري',
    )
    minister_reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ التوجيه الوزاري')
    supreme_council_resolution_ref = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='رقم قرار / محضر المجلس الأعلى للتعليم العالي',
    )
    supreme_council_directives = models.TextField(
        blank=True,
        verbose_name='قرار وتوجيهات المجلس الأعلى للتعليم العالي',
    )
    supreme_council_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='supreme_council_reviewed_quality_reports',
        verbose_name='ممثل المجلس الأعلى الموقّع',
    )
    supreme_council_reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='تاريخ إقرار المجلس الأعلى')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تقرير وطني دوري لحالة جودة التعليم العالي (م41)'
        verbose_name_plural = 'التقارير الوطنية الدورية لحالة جودة التعليم العالي (م41)'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.report_number}] {self.title} ({self.academic_year})"

    @classmethod
    def generate_report_number(cls):
        year = timezone.now().year
        seq = cls.objects.count() + 1
        candidate = f"NQR-{year}-{seq:03d}"
        while cls.objects.filter(report_number=candidate).exists():
            seq += 1
            candidate = f"NQR-{year}-{seq:03d}"
        return candidate


