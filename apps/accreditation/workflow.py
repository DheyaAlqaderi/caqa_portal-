"""
CAQA Accreditation Workflow Engine
Manages state transitions, role authorizations, validation guards, and historical auditing.
"""
from django.utils import timezone
from django.core.exceptions import ValidationError
from apps.accounts.models import User, record_audit_log
from .models import (
    AccreditationApplication,
    StageChoices,
    ApplicationStatus,
    ApplicationStatusHistory,
    DeskReviewEvaluation,
    ReviewTeam,
    ExternalReviewReport,
)

class WorkflowEngine:
    # State transition definitions:
    # (current_status, target_status): {
    #     'allowed_roles': [...],
    #     'target_stage': StageChoices,
    #     'guard': callable(app) -> (bool, error_msg)
    # }
    
    @staticmethod
    def _guard_submitted(app):
        if not hasattr(app, 'self_study_report'):
            return False, "لا يمكن تسليم الطلب رسمياً قبل إنشاء وحفظ تقرير الدراسة الذاتية (SSR)."
        if app.evidences.count() == 0:
            return False, "يجب رفع وثيقة أو شاهد واحد على الأقل في بنك الأدلة قبل التسليم."
        return True, ""

    @staticmethod
    def _guard_self_study_submitted(app):
        if not hasattr(app, 'self_study_report'):
            return False, "يجب إنشاء وحفظ تقرير الدراسة الذاتية أولاً."
        return True, ""

    @staticmethod
    def _guard_desk_accepted(app):
        latest_desk = app.desk_reviews.order_by('-reviewed_at').first()
        if not latest_desk or not latest_desk.is_completed:
            return False, "يجب إكمال واعتماد استمارة الفحص المكتبي الأولي أولاً."
        if latest_desk.decision != DeskReviewEvaluation.DeskDecision.ACCEPTED:
            return False, "قرار الفحص المكتبي الحالي لا يجيز الانتقال للمرحلة التالية."
        return True, ""

    @staticmethod
    def _guard_panel_assigned(app):
        if not hasattr(app, 'review_team'):
            return False, "يجب إصدار قرار تشكيل لجنة المراجعة والتقييم وتعيين رئيس الفريق أولاً."
        return True, ""

    @staticmethod
    def _guard_final_report_ready(app):
        if not hasattr(app, 'external_report'):
            return False, "يجب حفظ تقرير المراجعة الخارجية أولاً."
        return True, ""

    @staticmethod
    def _guard_decision_issued(app):
        if not hasattr(app, 'council_decision'):
            return False, "لا يمكن إتمام هذه المرحلة قبل تسجيل وتوثيق قرار مجلس الإدارة الرسمي."
        return True, ""

    @staticmethod
    def _guard_dean_signed_if_required(app):
        if app.requires_dean_approval and not app.dean_endorsed:
            return False, "يجب توقيع واعتماد عميد الكلية المعنية أولاً قبل رفع الطلب لرئيس الجامعة."
        return True, ""

    @staticmethod
    def _guard_all_uni_signatures(app):
        if app.requires_dean_approval and not app.dean_endorsed:
            return False, "طلب الاعتماد يفتقر إلى توقيع عميد الكلية المعنية."
        if not app.president_endorsed:
            return False, "طلب الاعتماد يفتقر إلى توقيع واعتماد رئيس الجامعة."
        return True, ""

    @staticmethod
    def _guard_finance_cost_determined(app):
        if not app.finance_cost_determined or not app.cost_amount or app.cost_amount <= 0:
            return False, "لا يمكن الموافقة على الطلب قبل تحديد التكلفة المالية من قِبل مدير عام الشؤون المالية والإدارية."
        return True, ""

    @classmethod
    def get_transition_rule(cls, from_status, to_status):
        rules = {
            # =====================================================================
            # PHASE 1: STRICT STAKEHOLDER WORKFLOW (المرحلة الأولى المعتمدة)
            # =====================================================================
            # 1a. Quality Officer -> College Dean (Multi-college universities)
            (ApplicationStatus.DRAFT, ApplicationStatus.PENDING_DEAN_APPROVAL): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'إرسال تقرير طلب الاعتماد إلى عميد الكلية للتوقيع'
            },
            # 1b. Quality Officer -> University President directly (Single-college private universities or university-wide)
            (ApplicationStatus.DRAFT, ApplicationStatus.PENDING_PRESIDENT_APPROVAL): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'إرسال تقرير طلب الاعتماد مباشرة إلى رئيس الجامعة للتوقيع'
            },
            # 2. College Dean signs & forwards -> University President
            (ApplicationStatus.PENDING_DEAN_APPROVAL, ApplicationStatus.PENDING_PRESIDENT_APPROVAL): {
                'allowed_roles': [User.Roles.COLLEGE_DEAN],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'توقيع عميد الكلية وإرسال تقرير الطلب إلى رئيس الجامعة'
            },
            # 3. University President signs & officially submits -> DG Accreditation & Licensing ONLY
            (ApplicationStatus.PENDING_PRESIDENT_APPROVAL, ApplicationStatus.PENDING_REVIEW): {
                'allowed_roles': [User.Roles.UNIVERSITY_PRESIDENT],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': cls._guard_dean_signed_if_required,
                'label': 'توقيع رئيس الجامعة والإرسال الرسمي إلى مدير عام الاعتماد والتراخيص'
            },
            # 4. DG Accreditation verifies signatures & completeness -> refers to DG Finance & Admin
            (ApplicationStatus.PENDING_REVIEW, ApplicationStatus.PENDING_FINANCE_ESTIMATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': cls._guard_all_uni_signatures,
                'label': 'تحقق مدير عام الاعتماد وإحالة تقرير الطلب إلى مدير عام الشؤون المالية والإدارية لتحديد التكلفة'
            },
            # 5. DG Finance determines cost -> sends back to DG Accreditation
            (ApplicationStatus.PENDING_FINANCE_ESTIMATION, ApplicationStatus.PENDING_DG_FINAL_DECISION): {
                'allowed_roles': [User.Roles.DG_FINANCE_ADMIN],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': cls._guard_finance_cost_determined,
                'label': 'تحديد التكلفة المالية وإعادة تقرير الطلب إلى مدير عام الاعتماد والتراخيص'
            },
            # 6a. DG Accreditation approves (after Finance cost determination) -> notifies President + Dean + Quality Officer
            (ApplicationStatus.PENDING_DG_FINAL_DECISION, ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': cls._guard_finance_cost_determined,
                'label': 'موافقة مدير عام الاعتماد والتراخيص على الطلب مع التكلفة وإرساله للجامعة'
            },
            # 6b. DG Accreditation rejects (with Rejection Report) -> notifies President + Dean + Quality Officer
            (ApplicationStatus.PENDING_DG_FINAL_DECISION, ApplicationStatus.REJECTED): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'رفض طلب الاعتماد مع تقرير أسباب الرفض من مدير عام الاعتماد والتراخيص'
            },
            (ApplicationStatus.PENDING_REVIEW, ApplicationStatus.REJECTED): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'رفض طلب الاعتماد لعدم الاستيفاء مع تقرير أسباب الرفض من مدير عام الاعتماد والتراخيص'
            },
            # Resubmission after Phase 1 rejection (Quality Officer restarts Phase 1)
            (ApplicationStatus.REJECTED, ApplicationStatus.PENDING_DEAN_APPROVAL): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'تعديل وإعادة إرسال الطلب إلى عميد الكلية'
            },
            (ApplicationStatus.REJECTED, ApplicationStatus.PENDING_PRESIDENT_APPROVAL): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'تعديل وإعادة إرسال الطلب إلى رئيس الجامعة'
            },
            (ApplicationStatus.REJECTED, ApplicationStatus.DRAFT): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'إعادة فتح الطلب للتعديل كمسودة'
            },
            # =====================================================================
            # PHASE 2: STRICT EVALUATION CYCLE WORKFLOW (المرحلة الثانية المعتمدة)
            # =====================================================================
            (ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION, ApplicationStatus.SELF_EVALUATION_IN_PROGRESS): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_1,
                'guard': None,
                'label': 'بدء استكمال التقييم الذاتي'
            },
            (ApplicationStatus.SELF_EVALUATION_IN_PROGRESS, ApplicationStatus.SELF_EVALUATION_SUBMITTED): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': cls._guard_self_study_submitted,
                'label': 'إرسال التقييم الذاتي والأدلة والشواهد إلى مدير عام الاعتماد وسكرتارية الأمانة'
            },
            (ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION, ApplicationStatus.SELF_EVALUATION_SUBMITTED): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': cls._guard_self_study_submitted,
                'label': 'إرسال التقييم الذاتي والأدلة والشواهد إلى مدير عام الاعتماد وسكرتارية الأمانة'
            },
            (ApplicationStatus.SELF_EVALUATION_SUBMITTED, ApplicationStatus.DESK_UNDER_REVIEW): {
                'allowed_roles': [User.Roles.COUNCIL_SECRETARY],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'بدء إجراءات الفحص المكتبي بواسطة سكرتارية الأمانة'
            },
            (ApplicationStatus.DESK_UNDER_REVIEW, ApplicationStatus.DESK_DEFICIENCY): {
                'allowed_roles': [User.Roles.COUNCIL_SECRETARY],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'إشعار المؤسسة بوجود نواقص في الفحص المكتبي'
            },
            (ApplicationStatus.DESK_DEFICIENCY, ApplicationStatus.SELF_EVALUATION_SUBMITTED): {
                'allowed_roles': [User.Roles.COLLEGE_QUALITY_OFFICER, User.Roles.INSTITUTION_OFFICER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'إعادة إرسال التقييم الذاتي والشواهد بعد استكمال النواقص'
            },
            (ApplicationStatus.DESK_UNDER_REVIEW, ApplicationStatus.DESK_ACCEPTED): {
                'allowed_roles': [User.Roles.COUNCIL_SECRETARY],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_2,
                'guard': cls._guard_desk_accepted,
                'label': 'اعتماد الفحص المكتبي من سكرتارية الأمانة'
            },
            # DG Accreditation sends App Report + SSR + Evidences -> DG Evaluation (2 separate notifications)
            (ApplicationStatus.SELF_EVALUATION_SUBMITTED, ApplicationStatus.REFERRED_TO_EVALUATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': None,
                'label': 'إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى مدير عام التقييم والمراجعة الخارجية'
            },
            (ApplicationStatus.DESK_UNDER_REVIEW, ApplicationStatus.REFERRED_TO_EVALUATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': None,
                'label': 'إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى مدير عام التقييم والمراجعة الخارجية'
            },
            (ApplicationStatus.DESK_ACCEPTED, ApplicationStatus.REFERRED_TO_EVALUATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': None,
                'label': 'إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى مدير عام التقييم والمراجعة الخارجية'
            },
            (ApplicationStatus.FINANCIAL_CLEARED, ApplicationStatus.REFERRED_TO_EVALUATION): {
                'allowed_roles': [User.Roles.DG_ACCREDITATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': None,
                'label': 'إرسال تقرير الطلب والتقييم الذاتي والشواهد إلى مدير عام التقييم والمراجعة الخارجية'
            },
            # DG Evaluation ONLY selects Chairperson & Team Members
            (ApplicationStatus.REFERRED_TO_EVALUATION, ApplicationStatus.PANEL_ASSIGNED): {
                'allowed_roles': [User.Roles.DG_EVALUATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': cls._guard_panel_assigned,
                'label': 'اختيار وتكليف رئيس وأعضاء فريق التقييم الخارجي'
            },
            (ApplicationStatus.DESK_ACCEPTED, ApplicationStatus.PANEL_ASSIGNED): {
                'allowed_roles': [User.Roles.DG_EVALUATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': cls._guard_panel_assigned,
                'label': 'اختيار وتكليف رئيس وأعضاء فريق التقييم الخارجي'
            },
            (ApplicationStatus.FINANCIAL_CLEARED, ApplicationStatus.PANEL_ASSIGNED): {
                'allowed_roles': [User.Roles.DG_EVALUATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_3,
                'guard': cls._guard_panel_assigned,
                'label': 'اختيار وتكليف رئيس وأعضاء فريق التقييم الخارجي'
            },
            # DG Evaluation ONLY creates Visit Plan & dispatches Visit Plan + SSR & Evidences to Team
            (ApplicationStatus.PANEL_ASSIGNED, ApplicationStatus.SITE_VISIT_SCHEDULED): {
                'allowed_roles': [User.Roles.DG_EVALUATION],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_4,
                'guard': None,
                'label': 'اعتماد خطة الزيارة وإرسالها مع التقييم الذاتي والشواهد لفريق التقييم الخارجي'
            },
            # Final External Evaluation Report submitted by Chairperson to DG Evaluation
            (ApplicationStatus.SITE_VISIT_SCHEDULED, ApplicationStatus.FINAL_REPORT_READY): {
                'allowed_roles': [User.Roles.EXTERNAL_REVIEWER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'إرسال التقرير النهائي للتقييم الخارجي إلى مدير عام التقييم والمراجعة الخارجية'
            },
            (ApplicationStatus.SITE_VISIT_COMPLETED, ApplicationStatus.FINAL_REPORT_READY): {
                'allowed_roles': [User.Roles.EXTERNAL_REVIEWER],
                'strict_role': True,
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'إرسال التقرير النهائي للتقييم الخارجي إلى مدير عام التقييم والمراجعة الخارجية'
            },

            # Legacy & Direct Transitions (Preserved for backwards compatibility)
            (ApplicationStatus.DRAFT, ApplicationStatus.SUBMITTED): {
                'allowed_roles': [User.Roles.INSTITUTION_OFFICER, User.Roles.COLLEGE_QUALITY_OFFICER],
                'target_stage': StageChoices.STAGE_2,
                'guard': cls._guard_submitted,
                'label': 'تسليم التقرير رسمياً للأمانة الفنية'
            },
            (ApplicationStatus.SUBMITTED, ApplicationStatus.DESK_UNDER_REVIEW): {
                'allowed_roles': [User.Roles.COUNCIL_SECRETARY],
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'بدء إجراءات الفحص المكتبي'
            },
            (ApplicationStatus.DESK_DEFICIENCY, ApplicationStatus.SUBMITTED): {
                'allowed_roles': [User.Roles.INSTITUTION_OFFICER, User.Roles.COLLEGE_QUALITY_OFFICER],
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'إعادة إرسال الملف بعد استكمال النواقص'
            },
            (ApplicationStatus.DESK_DEFICIENCY, ApplicationStatus.DESK_UNDER_REVIEW): {
                'allowed_roles': [User.Roles.COUNCIL_SECRETARY],
                'target_stage': StageChoices.STAGE_2,
                'guard': None,
                'label': 'إعادة فحص الملف مكتبياً بعد استكمال النواقص'
            },
            (ApplicationStatus.DESK_ACCEPTED, ApplicationStatus.FINANCIAL_CLEARED): {
                'allowed_roles': [User.Roles.DG_FINANCE_ADMIN],
                'target_stage': StageChoices.STAGE_3,
                'guard': None,
                'label': 'تأكيد السداد وإصدار سند الإبراء المالي للطلب'
            },
            (ApplicationStatus.SITE_VISIT_SCHEDULED, ApplicationStatus.SITE_VISIT_COMPLETED): {
                'allowed_roles': [
                    User.Roles.EXTERNAL_REVIEWER,
                    User.Roles.DG_EVALUATION,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'required_permission': 'can_conduct_site_visit',
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'اختتام الزيارة الميدانية'
            },
            (ApplicationStatus.SITE_VISIT_COMPLETED, ApplicationStatus.DRAFT_REPORT_ISSUED): {
                'allowed_roles': [User.Roles.EXTERNAL_REVIEWER, User.Roles.ADMIN],
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'إصدار مسودة تقرير المراجعة الخارجية'
            },
            (ApplicationStatus.DRAFT_REPORT_ISSUED, ApplicationStatus.WAITING_INSTITUTION_RESPONSE): {
                'allowed_roles': [
                    User.Roles.EXTERNAL_REVIEWER,
                    User.Roles.DG_EVALUATION,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'إرسال المسودة للمؤسسة لممارسة حق الرد'
            },
            (ApplicationStatus.WAITING_INSTITUTION_RESPONSE, ApplicationStatus.RESPONSE_SUBMITTED): {
                'allowed_roles': [User.Roles.INSTITUTION_OFFICER, User.Roles.ADMIN],
                'target_stage': StageChoices.STAGE_5,
                'guard': None,
                'label': 'تسليم رد المؤسسة الرسمي (حق الرد)'
            },
            (ApplicationStatus.RESPONSE_SUBMITTED, ApplicationStatus.FINAL_REPORT_READY): {
                'allowed_roles': [User.Roles.EXTERNAL_REVIEWER, User.Roles.ADMIN],
                'target_stage': StageChoices.STAGE_6,
                'guard': cls._guard_final_report_ready,
                'label': 'اعتماد التقرير النهائي ورفعه للمجلس'
            },
            (ApplicationStatus.FINAL_REPORT_READY, ApplicationStatus.IN_COUNCIL_REVIEW): {
                'allowed_roles': [
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.DG_EVALUATION,
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.BOARD_MEMBER,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'target_stage': StageChoices.STAGE_6,
                'guard': None,
                'label': 'إدراج الملف في جلسة مداولات المجلس'
            },
            (ApplicationStatus.IN_COUNCIL_REVIEW, ApplicationStatus.FULL_ACCREDITATION): {
                'allowed_roles': [
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'target_stage': StageChoices.STAGE_7,
                'guard': cls._guard_decision_issued,
                'label': 'منح الاعتماد الأكاديمي الكامل (5 سنوات)'
            },
            (ApplicationStatus.IN_COUNCIL_REVIEW, ApplicationStatus.CONDITIONAL_ACCREDITATION): {
                'allowed_roles': [
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'target_stage': StageChoices.STAGE_7,
                'guard': cls._guard_decision_issued,
                'label': 'منح الاعتماد المشروط مع خطة تصحيحية'
            },
            (ApplicationStatus.IN_COUNCIL_REVIEW, ApplicationStatus.DENIED): {
                'allowed_roles': [
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_VICE_CHAIRMAN,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.COUNCIL_SECRETARY,
                    User.Roles.ADMIN
                ],
                'target_stage': StageChoices.STAGE_6,
                'guard': cls._guard_decision_issued,
                'label': 'تأجيل أو رفض منح الاعتماد'
            },
        }
        return rules.get((from_status, to_status))

    @classmethod
    def can_transition(cls, application, target_status, user):
        """
        Validates whether user is allowed to transition application to target_status.
        Returns: (is_allowed: bool, reason: str)
        """
        if not user or not user.is_authenticated:
            return False, "يجب تسجيل الدخول أولاً لتنفيذ هذه العملية."

        # If user is university/college stakeholder, check strict institution & college isolation
        if user.role in [
            User.Roles.INSTITUTION_OFFICER,
            User.Roles.UNIVERSITY_PRESIDENT,
            User.Roles.COLLEGE_DEAN,
            User.Roles.COLLEGE_QUALITY_OFFICER,
        ]:
            if application.institution_id != user.institution_id:
                return False, "غير مصرح لك: هذا الطلب يتبع مؤسسة تعليمية أخرى."
            if user.role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
                eff_college = application.effective_college
                if eff_college and user.college_id and eff_college.id != user.college_id:
                    # Also allow if user is explicitly designated as dean_user or quality_officer_user of that college
                    is_designated = (
                        (user.role == User.Roles.COLLEGE_DEAN and eff_college.dean_user_id == user.id) or
                        (user.role == User.Roles.COLLEGE_QUALITY_OFFICER and eff_college.quality_officer_user_id == user.id)
                    )
                    if not is_designated:
                        return False, "غير مصرح لك: هذا الطلب يتبع كلية أخرى داخل الجامعة."

        # If user is EXTERNAL_REVIEWER, check if assigned to this panel
        if user.role == User.Roles.EXTERNAL_REVIEWER and not user.is_staff:
            has_membership = hasattr(application, 'review_team') and application.review_team.members.filter(user=user).exists()
            is_chair = hasattr(application, 'review_team') and application.review_team.chairperson_id == user.id
            if not (has_membership or is_chair):
                return False, "غير مصرح لك: لست عضواً في لجنة المحكمين المكلفة بهذا الطلب."

        rule = cls.get_transition_rule(application.status, target_status)
        if not rule:
            return False, f"الانتقال الإجرائي من حالة ({application.get_status_display()}) إلى ({target_status}) غير مسموح به في دورة العمل."

        # Check role permission (strict_role enforces exact role match without superuser bypass)
        is_strict = rule.get('strict_role', False)
        if is_strict:
            if user.role not in rule['allowed_roles']:
                return False, "ليس لديك الصلاحية الإدارية المخولة لتنفيذ هذه الخطوة؛ هذه العملية مخصصة حصراً للجهة المستهدفة في المرحلة الأولى."
        else:
            if user.role not in rule['allowed_roles'] and not user.is_superuser:
                req_perm = rule.get('required_permission')
                if not (req_perm and (user.has_perm_code(req_perm) or user.has_permission(req_perm, resource=application))):
                    return False, "ليس لديك الصلاحية الإدارية المخولة لتنفيذ هذا الانتقال."

        # Execute guard check if present
        if rule['guard']:
            valid, err = rule['guard'](application)
            if not valid:
                return False, err

        return True, ""

    @classmethod
    def execute_transition(cls, application, target_status, user, reason="", request=None):
        """
        Executes and records the state transition in database with full audit trail.
        """
        can_move, error_msg = cls.can_transition(application, target_status, user)
        if not can_move:
            raise ValidationError(error_msg)

        rule = cls.get_transition_rule(application.status, target_status)
        old_status = application.status
        old_stage = application.current_stage
        new_stage = rule['target_stage']

        # Update application model
        application.status = target_status
        application.current_stage = new_stage
        if target_status == ApplicationStatus.SUBMITTED and not application.submission_date:
            application.submission_date = timezone.now()
        application.save()

        # Record history entry
        ApplicationStatusHistory.objects.create(
            application=application,
            from_stage=old_stage,
            to_stage=new_stage,
            from_status=old_status,
            to_status=target_status,
            changed_by=user,
            reason=reason or rule.get('label', '')
        )

        # Record system audit log
        record_audit_log(
            user=user,
            action='WORKFLOW_TRANSITION',
            target_model='AccreditationApplication',
            target_id=application.pk,
            details=f"الانتقال من [{old_status} - مرحلة {old_stage}] إلى [{target_status} - مرحلة {new_stage}]. السبب: {reason}",
            request=request
        )

        # Record Central Sovereign Transaction movement
        try:
            from apps.decisions.models import SovereignTransaction
            SovereignTransaction.record_lifecycle_movement(
                transaction_type=SovereignTransaction.TransactionType.OFFICIAL_MEMO,
                subject=f"{rule.get('label', 'انتقال حالة الطلب')} - ({application.application_number})",
                description=f"الانتقال من [{old_status}] إلى [{target_status}]. البيان: {reason or rule.get('label', '')}",
                sender=user,
                sending_authority=application.institution.name if getattr(user, 'is_institution_rep', False) else 'الأمانة العامة لمجلس الاعتماد',
                receiving_authority='مجلس الاعتماد الأكاديمي' if getattr(user, 'is_institution_rep', False) else application.institution.name,
                status=SovereignTransaction.TransactionStatus.COMPLETED,
                action_reason=reason or rule.get('label', ''),
                from_status=old_status,
                application=application,
                prefix='WFL',
            )
        except Exception:
            pass

        return True, f"تم بنجاح تغيير حالة الطلب إلى ({application.get_status_display()})."
