from apps.accounts.models import User
from apps.accreditation.models import StageChoices, ApplicationStatus

QUALITY_OFFICER_ROLES = (User.Roles.INSTITUTION_OFFICER, User.Roles.COLLEGE_QUALITY_OFFICER)


def get_contextual_guidance(user, application):
    """
    Contextual Action Engine for CAQA Yemen.
    Strictly aligned 1-to-1 with StageChoices (1..7) and ApplicationStatus:
      - STAGE_1: التهيئة وطلب الاعتماد والدراسة الذاتية ورفع الشواهد
      - STAGE_2: الفحص المكتبي الأولي واستيفاء الشروط
      - STAGE_3: تشكيل لجان المراجعة والتقييم الخارجي وإقرار النزاهة
      - STAGE_4: الزيارة الميدانية والمعاينة الواقعية
      - STAGE_5: مسودة التقرير، حق الرد، والتقرير النهائي
      - STAGE_6: مداولات المجلس وقرار الاعتماد والشهادة
      - STAGE_7: المتابعة السنوية الدورية ودورة التحسين المستمر (6 مراحل)
    """
    if not user or not application:
        return None

    role = getattr(user, 'role', '')
    stage = application.current_stage
    status = application.status

    role_label = user.get_role_display() if hasattr(user, 'get_role_display') else 'مستخدم النظام'
    stage_label = application.get_current_stage_display()

    guidance = {
        'role_title': role_label,
        'role_code': role,
        'current_stage_title': stage_label,
        'stage_number': 1,
        'is_my_turn': False,
        'urgency_level': 'INFORMATIONAL',
        'headline': '',
        'tasks': [],
        'improvement_tip': '',
        'legal_reference': 'القرار الجمهوري رقم (210) لسنة 2009 ولائحته التنفيذية',
        'primary_btn': None,
    }

    stage_map = {
        StageChoices.STAGE_1: 1,
        StageChoices.STAGE_2: 2,
        StageChoices.STAGE_3: 3,
        StageChoices.STAGE_4: 4,
        StageChoices.STAGE_5: 5,
        StageChoices.STAGE_6: 6,
        StageChoices.STAGE_7: 7,
    }
    guidance['stage_number'] = stage_map.get(stage, 1)

    is_qo = role in QUALITY_OFFICER_ROLES
    review_team = getattr(application, 'review_team', None)
    is_chair = bool(review_team and review_team.chairperson_id == getattr(user, 'id', None))
    coi_clean = application.coi_declarations.filter(reviewer=user, is_conflict_acknowledged=False).exists()
    dossier_dispatched = bool(review_team and review_team.dossier_dispatched_to_team)

    # -------------------------------------------------------------------------
    # STAGE 1: التهيئة وطلب الاعتماد + الدراسة الذاتية والشواهد
    # -------------------------------------------------------------------------
    if stage == StageChoices.STAGE_1:
        if status == ApplicationStatus.DRAFT and is_qo:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            target_next = 'عميد الكلية' if application.requires_dean_approval else 'رئيس الجامعة'
            guidance['headline'] = f'مطلوب منك: مراجعة تقرير الطلب وإرساله إلى {target_next} للتوقيع'
            guidance['tasks'] = [
                {'text': 'التحقق من نوع ومسار الطلب وبيانات الكلية/البرنامج.', 'done': True},
                {'text': f'إرسال تقرير الطلب إلى {target_next} للتوقيع والاعتماد.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': f'فتح تقرير الطلب وإرساله إلى {target_next}',
                'icon': 'fa-solid fa-paper-plane',
                'class': 'btn-success',
            }
        elif status == ApplicationStatus.PENDING_DEAN_APPROVAL and role == User.Roles.COLLEGE_DEAN:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: مراجعة وتوقيع عميد الكلية وإرسال الطلب لرئيس الجامعة'
            guidance['tasks'] = [
                {'text': 'تم إنشاء الطلب من مسؤول جودة الكلية.', 'done': True},
                {'text': 'فتح تقرير الطلب والتوقيع عليه وإرساله إلى رئيس الجامعة.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'فتح تقرير الطلب للتوقيع والإرسال لرئيس الجامعة',
                'icon': 'fa-solid fa-file-signature',
                'class': 'btn-success',
            }
        elif status == ApplicationStatus.PENDING_PRESIDENT_APPROVAL and role == User.Roles.UNIVERSITY_PRESIDENT:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: توقيع رئيس الجامعة والإرسال الرسمي للأمانة العامة'
            guidance['tasks'] = [
                {'text': 'توقيع عميد الكلية (للجامعات متعددة الكليات).', 'done': application.dean_endorsed or not application.requires_dean_approval},
                {'text': 'فتح تقرير الطلب والتوقيع عليه وإرساله رسمياً.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'فتح تقرير الطلب للتوقيع والإرسال الرسمي',
                'icon': 'fa-solid fa-stamp',
                'class': 'btn-primary',
            }
        elif status == ApplicationStatus.PENDING_REVIEW and role in [User.Roles.DG_ACCREDITATION, User.Roles.COUNCIL_SECRETARY]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: التحقق من التوقيعات واستيفاء التقرير وإحالته للشؤون المالية'
            guidance['tasks'] = [
                {'text': 'التحقق من توقيع عميد الكلية (إن وجد) وتوقيع رئيس الجامعة.', 'done': application.president_endorsed},
                {'text': 'إحالة تقرير الطلب إلى الشؤون المالية لتحديد التكلفة.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'فتح تقرير الطلب والإحالة للشؤون المالية',
                'icon': 'fa-solid fa-share-from-square',
                'class': 'btn-primary',
            }
        elif status == ApplicationStatus.PENDING_FINANCE_ESTIMATION and role == User.Roles.DG_FINANCE_ADMIN:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: تحديد التكلفة المالية وإعادة تقرير الطلب لمدير عام الاعتماد'
            guidance['tasks'] = [
                {'text': 'دراسة مسار الطلب وتحديد التكلفة المالية وبنودها.', 'done': False},
                {'text': 'إعادة إرسال تقرير الطلب مع التكلفة المعتمدة.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'فتح تقرير الطلب وتحديد التكلفة المالية',
                'icon': 'fa-solid fa-coins',
                'class': 'btn-warning text-dark',
            }
        elif status == ApplicationStatus.PENDING_DG_FINAL_DECISION and role == User.Roles.DG_ACCREDITATION:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: اتخاذ قرار الموافقة أو الرفض بعد تحديد التكلفة المالية'
            guidance['tasks'] = [
                {'text': 'تم تحديد التكلفة المالية من مدير عام الشؤون المالية والإدارية.', 'done': application.finance_cost_determined},
                {'text': 'إصدار قرار الموافقة أو الرفض مع تقرير السبب.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'فتح تقرير الطلب واتخاذ قرار الموافقة أو الرفض',
                'icon': 'fa-solid fa-gavel',
                'class': 'btn-success',
            }
        elif status in [ApplicationStatus.ACCEPTED_PENDING_SELF_EVALUATION, ApplicationStatus.SELF_EVALUATION_IN_PROGRESS] and is_qo:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب منك: تعبئة دراسة التقييم الذاتي (SSR) ورفع وثائق الشواهد والأدلة'
            guidance['tasks'] = [
                {'text': 'تعبئة استجابة المؤسسة لكافة المعايير الوطنية والمؤشرات التفصيلية المعتمدة.', 'done': False},
                {'text': 'رفع وثائق الأدلة والشواهد الثبوتية لكل مؤشر.', 'done': application.evidences.exists()},
                {'text': 'صياغة التقرير التنفيذي للدراسة الذاتية وإرساله رسمياً لسكرتارية الأمانة العامة.', 'done': False},
            ]
            guidance['improvement_tip'] = 'الدراسة الذاتية أداة تطوير مؤسسي مستمر لتحديد نقاط القوة ومجالات التحسين (SWOT Analysis).'
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/self-study/indicators/",
                'label': 'تعبئة مؤشرات التقييم الذاتي ورفع الشواهد',
                'icon': 'fa-solid fa-list-check',
                'class': 'btn-success',
            }
        elif status == ApplicationStatus.REJECTED and is_qo:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب تعديل تقرير الطلب وإعادة إرساله وفق ملاحظات مدير عام الاعتماد'
            guidance['tasks'] = [
                {'text': 'مراجعة أسباب الرفض والملاحظات الواردة في التقرير.', 'done': True},
                {'text': 'تعديل البيانات والمرفقات وإعادة إرسال الطلب لبدء دورة التوقيعات.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/resubmit/",
                'label': 'تعديل تقرير الطلب وإعادة الإرسال',
                'icon': 'fa-solid fa-file-pen',
                'class': 'btn-danger',
            }
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'WAITING'
            guidance['headline'] = f'حالة الطلب الحالية: {application.get_status_display()}'
            guidance['tasks'] = [
                {'text': 'الطلب قيد المعالجة وفق التسلسل الرسمي للمرحلة الأولى.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/report/",
                'label': 'استعراض تقرير طلب الاعتماد',
                'icon': 'fa-solid fa-file-invoice',
                'class': 'btn-outline-primary',
            }

    # -------------------------------------------------------------------------
    # STAGE 2: الفحص والتدقيق المكتبي واستيفاء الشروط (Desk Review)
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_2:
        if role in [User.Roles.COUNCIL_SECRETARY, User.Roles.DG_ACCREDITATION, User.Roles.ADMIN]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: تدقيق الشواهد وإصدار نتيجة الفحص المكتبي'
            guidance['tasks'] = [
                {'text': 'فحص كفاية وموثوقية الأدلة المرفوعة من المؤسسة لكل معيار ومؤشر.', 'done': False},
                {'text': 'تحديد النواقص والملاحظات الواجب استيفاؤها من الجامعة (إن وجدت).', 'done': False},
                {'text': 'إصدار قرار الفحص المكتبي (مستوفٍ ومقبول / يتطلب استيفاء نواقص / مرفوض).', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/desk-review/",
                'label': 'إجراء واعتماد الفحص المكتبي',
                'icon': 'fa-solid fa-file-circle-check',
                'class': 'btn-primary',
            }
        elif role == User.Roles.DG_FINANCE_ADMIN:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'متابعة سداد الرسوم المالية وتكاليف الزيارة الميدانية'
            guidance['tasks'] = [
                {'text': 'التحقق من إيداع المبالغ في الحساب البنكي الرسمي وإصدار إفادة الإبراء المالي.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': "/operations/invoices/",
                'label': 'إدارة الفواتير والتحصيل المالي',
                'icon': 'fa-solid fa-file-invoice-dollar',
                'class': 'btn-success',
            }
        elif is_qo:
            if status == ApplicationStatus.DESK_DEFICIENCY:
                guidance['is_my_turn'] = True
                guidance['urgency_level'] = 'ACTION_REQUIRED'
                guidance['headline'] = 'تنبيه عاجل: يتطلب الطلب استيفاء نواقص في الشواهد والتقييم الذاتي'
                guidance['tasks'] = [
                    {'text': 'الاطلاع على قائمة الملاحظات والنواقص الصادرة عن الفحص المكتبي.', 'done': True},
                    {'text': 'استكمال ورفع الوثائق والشواهد التكميلية وإعادة الإرسال.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/self-study/indicators/",
                    'label': 'استيفاء النواقص وإعادة إرسال التقييم الذاتي',
                    'icon': 'fa-solid fa-cloud-arrow-up',
                    'class': 'btn-warning text-dark',
                }
            else:
                guidance['is_my_turn'] = False
                guidance['urgency_level'] = 'WAITING'
                guidance['headline'] = 'الملف قيد الفحص والتدقيق المكتبي لدى الأمانة العامة'
                guidance['tasks'] = [
                    {'text': 'تم استلام ملف التقييم الذاتي والشواهد ويجري فحصه مكتبياً.', 'done': True},
                    {'text': 'ستتلقى إشعاراً فورياً بنتيجة الفحص أو بأي نواقص مطلوبة.', 'done': False},
                ]
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'WAITING'
            guidance['headline'] = 'الطلب في مرحلة الفحص المكتبي الأولي'
            guidance['tasks'] = [
                {'text': 'يجري التدقيق المكتبي على التقييم الذاتي والشواهد المرفوعة.', 'done': False},
            ]

    # -------------------------------------------------------------------------
    # STAGE 3: تشكيل لجان المراجعة والتقييم الخارجي وإقرار النزاهة (Panel & COI)
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_3:
        if role in [User.Roles.DG_EVALUATION, User.Roles.COUNCIL_SECRETARY]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: تشكيل فريق التقييم الخارجي وتوجيه التكليف وخطة الزيارة'
            guidance['tasks'] = [
                {'text': 'اختيار رئيس وأعضاء فريق المراجعة الخارجية من السجل الوطني للمحكمين.', 'done': review_team is not None},
                {'text': 'توجيه التكليف عبر السكرتارية واستكمال توقيع إقرارات النزاهة (COI).', 'done': False},
                {'text': 'اعتماد وإرسال خطة الزيارة الأولية وملفات التقييم الذاتي والشواهد للفريق.', 'done': dossier_dispatched},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/assign-team/" if role == User.Roles.DG_EVALUATION else "/accreditation/secretariat-hub/?section=4",
                'label': 'تشكيل لجنة التقييم الخارجي' if role == User.Roles.DG_EVALUATION else 'إدارة التكليفات بالسكرتارية',
                'icon': 'fa-solid fa-user-plus',
                'class': 'btn-primary',
            }
        elif role == User.Roles.EXTERNAL_REVIEWER:
            if not coi_clean:
                guidance['is_my_turn'] = True
                guidance['urgency_level'] = 'ACTION_REQUIRED'
                guidance['headline'] = 'مطلوب إجراء فوري: توقيع إقرار النزاهة وعدم تعارض المصالح (COI)'
                guidance['tasks'] = [
                    {'text': 'قراءة ضوابط النزاهة وحيادية التقييم الأكاديمي المعتمدة.', 'done': False},
                    {'text': 'توقيع إقرار عدم تعارض المصالح لفتح صلاحية استلام ملفات التقييم الذاتي والشواهد.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/coi/",
                    'label': 'توقيع إقرار النزاهة وعدم تعارض المصالح',
                    'icon': 'fa-solid fa-signature',
                    'class': 'btn-warning text-dark',
                }
            else:
                guidance['is_my_turn'] = False
                guidance['urgency_level'] = 'WAITING'
                guidance['headline'] = 'تم توقيع إقرار النزاهة بنجاح — بانتظار إرسال الملفات وخطة الزيارة الأولية'
                guidance['tasks'] = [
                    {'text': 'توقيع إقرار النزاهة وخلو تعارض المصالح.', 'done': True},
                    {'text': 'استلام التقييم الذاتي والشواهد وخطة الزيارة الأولية من سكرتارية الأمانة.', 'done': dossier_dispatched},
                ]
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'INFORMATIONAL'
            guidance['headline'] = 'جاري تشكيل وتكليف لجنة التقييم الخارجي المستقلة'
            guidance['tasks'] = [
                {'text': 'يتم اختيار المحكمين المستقلين واستيفاء إقرارات عدم تعارض المصالح.', 'done': review_team is not None},
            ]

    # -------------------------------------------------------------------------
    # STAGE 4: الزيارة الميدانية والمعاينة الواقعية (Site Visit & Rubrics)
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_4:
        if role == User.Roles.EXTERNAL_REVIEWER:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            if not coi_clean:
                guidance['headline'] = 'مطلوب إجراء فوري: توقيع إقرار النزاهة وعدم تعارض المصالح (COI)'
                guidance['tasks'] = [
                    {'text': 'توقيع إقرار عدم تعارض المصالح قبل الاطلاع على أي شواهد أو مهام.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/coi/",
                    'label': 'توقيع إقرار النزاهة (COI)',
                    'icon': 'fa-solid fa-signature',
                    'class': 'btn-warning text-dark',
                }
            elif is_chair:
                guidance['headline'] = 'مطلوب منك (رئيس الفريق): قيادة الزيارة الميدانية وتوزيع المهام وتقييم المؤشرات'
                guidance['tasks'] = [
                    {'text': 'تعبئة استمارة التقييم المعياري ومطابقة الشواهد (Rubrics).', 'done': False},
                    {'text': 'توزيع المهام على أعضاء الفريق وتوثيق محضر الزيارة الميدانية.', 'done': False},
                    {'text': 'إعداد التقرير الأولي المقارن ورفع مخرجات الزيارة للسكرتارية.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/evaluation-rubrics/",
                    'label': 'استمارة التقييم المعياري ومطابقة الشواهد',
                    'icon': 'fa-solid fa-star-half-stroke',
                    'class': 'btn-success',
                }
            else:
                guidance['headline'] = 'مطلوب منك (عضو الفريق): تنفيذ مهامك المسندة ورصد تقييم المؤشرات'
                guidance['tasks'] = [
                    {'text': 'مراجعة التقييم الذاتي والشواهد وتنفيذ المهام الموكلة من رئيس الفريق.', 'done': False},
                    {'text': 'رصد درجات الروباركس للمؤشرات المسندة ورفع تقرير المهمة لرئيس الفريق.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/team-tasks/",
                    'label': 'مهامي المسندة من رئيس الفريق',
                    'icon': 'fa-solid fa-clipboard-list',
                    'class': 'btn-primary',
                }
        elif is_qo or role in [User.Roles.COLLEGE_DEAN, User.Roles.UNIVERSITY_PRESIDENT]:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'INFORMATIONAL'
            guidance['headline'] = 'البرنامج في مرحلة الزيارة الميدانية والتقييم الخارجي'
            guidance['tasks'] = [
                {'text': 'تسهيل مهام لجنة الخبراء والمحكمين الميدانيين وتوفير القاعات والمعامل والوثائق الأصلية.', 'done': True},
                {'text': 'الاستجابة لأي طلبات استيضاح أو ملاحظات عدم تطابق واردة من رئيس الفريق.', 'done': False},
            ]
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'INFORMATIONAL'
            guidance['headline'] = 'فريق التقييم الخارجي ينفذ الزيارة الميدانية وتدقيق المؤشرات'
            guidance['tasks'] = [
                {'text': 'متابعة تنفيذ خطة الزيارة الميدانية واستلام المحاضر الأولية.', 'done': False},
            ]

    # -------------------------------------------------------------------------
    # STAGE 5: مسودة التقرير، حق الرد، والتقرير النهائي
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_5:
        if role == User.Roles.EXTERNAL_REVIEWER and is_chair:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب منك (رئيس الفريق): صياغة وتجميع التقرير النهائي للتقييم الخارجي (12 قسماً)'
            guidance['tasks'] = [
                {'text': 'مراجعة تقارير أعضاء الفريق وردود المؤسسة على المسودة.', 'done': False},
                {'text': 'تجميع وتوقيع التقرير النهائي للتقييم الخارجي وإرساله للأمانة العامة.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/final-report/edit/",
                'label': 'تجميع وتوقيع التقرير النهائي (12 قسماً)',
                'icon': 'fa-solid fa-file-shield',
                'class': 'btn-danger',
            }
        elif (is_qo or role in [User.Roles.COLLEGE_DEAN, User.Roles.UNIVERSITY_PRESIDENT]) and status in [
            ApplicationStatus.DRAFT_REPORT_ISSUED,
            ApplicationStatus.WAITING_INSTITUTION_RESPONSE,
        ]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: ممارسة حق الرد المؤسسي على مسودة التقرير الخارجي'
            guidance['tasks'] = [
                {'text': 'مراجعة ملاحظات فريق التقييم الخارجي ومسودة التقرير.', 'done': True},
                {'text': 'تسجيل رد المؤسسة الرسمي وإرفاق أي إيضاحات أو تعديلات على التقييم الذاتي.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/external-report/",
                'label': 'تسجيل رد المؤسسة (حق الرد القانوني)',
                'icon': 'fa-solid fa-reply',
                'class': 'btn-warning text-dark',
            }
        elif role in [User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.COUNCIL_SECRETARY, User.Roles.DG_EVALUATION, User.Roles.ADMIN]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: إعداد التقرير المقارن وملف الاعتماد المتكامل وإحالته لمجلس الإدارة'
            guidance['tasks'] = [
                {'text': 'استعراض التقرير النهائي ومطابقته مع التقييم الذاتي والشواهد.', 'done': False},
                {'text': 'حفظ التقرير المقارن وإدراج الملف في جدول أعمال جلسة المجلس.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': f"/accreditation/{application.pk}/comparison-dashboard/",
                'label': 'إعداد التقرير المقارن التحليلي',
                'icon': 'fa-solid fa-code-compare',
                'class': 'btn-info',
            }
        elif role == User.Roles.LEGAL_DIRECTOR:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'المراجعة القانونية لملف الاعتماد والتأكد من سلامة الإجراءات'
            guidance['tasks'] = [
                {'text': 'التحقق من استيفاء المواعيد وحق الرد والإجراءات القانونية باللائحة.', 'done': False},
            ]
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'INFORMATIONAL'
            guidance['headline'] = 'الملف في مرحلة صياغة التقرير النهائي وحق الرد المؤسسي'
            guidance['tasks'] = [
                {'text': 'يجري استكمال التقرير النهائي ومناقشة ردود المؤسسة تمهيداً للعرض على المجلس.', 'done': False},
            ]

    # -------------------------------------------------------------------------
    # STAGE 6: المداولة وإصدار قرار الاعتماد والشهادة
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_6:
        if role in [User.Roles.BOARD_MEMBER, User.Roles.COUNCIL_CHAIRMAN, User.Roles.COUNCIL_VICE_CHAIRMAN, User.Roles.ADMIN]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مطلوب إجراء فوري: مداولة المجلس والتصويت وإصدار قرار الاعتماد'
            guidance['tasks'] = [
                {'text': 'عقد الجلسة الرسمية لمجلس الإدارة ومداولة نتائج التقييم بالأغلبية القانونية.', 'done': False},
                {'text': 'التصويت الرسمي على منح الاعتماد (كامل / مشروط / رفض).', 'done': False},
                {'text': 'إصدار القرار الرسمي والشهادة الوطنية وتفعيل النشر والإشهار.', 'done': hasattr(application, 'council_decision')},
            ]
            guidance['primary_btn'] = {
                'url': f"/decisions/phase3/dossier/{application.pk}/",
                'label': 'استعراض ملف التقييم الجامع وجلسة القرار',
                'icon': 'fa-solid fa-stamp',
                'class': 'btn-danger',
            }
        elif is_qo or role in [User.Roles.COLLEGE_DEAN, User.Roles.UNIVERSITY_PRESIDENT]:
            if status in [ApplicationStatus.FULL_ACCREDITATION, ApplicationStatus.CONDITIONAL_ACCREDITATION]:
                guidance['is_my_turn'] = False
                guidance['urgency_level'] = 'COMPLETED'
                guidance['headline'] = 'تهانينا! صدر قرار مجلس الاعتماد الأكاديمي رسمياً'
                guidance['tasks'] = [
                    {'text': 'تم منح الاعتماد الأكاديمي بموجب قرار مجلس الإدارة الرسمي.', 'done': True},
                    {'text': 'تحميل وثيقة الشهادة الرسمية برمز التحقق (QR).', 'done': False},
                    {'text': 'البدء في إعداد خطة التحسين المستمر في دورة المتابعة ذات المراحل الست.', 'done': False},
                ]
                if hasattr(application, 'council_decision') and hasattr(application.council_decision, 'certificate'):
                    guidance['primary_btn'] = {
                        'url': f"/decisions/certificate/{application.council_decision.certificate.pk}/",
                        'label': 'استعراض وتحميل شهادة الاعتماد الرسمية',
                        'icon': 'fa-solid fa-award',
                        'class': 'btn-warning text-dark',
                    }
            elif status == ApplicationStatus.DENIED:
                guidance['is_my_turn'] = True
                guidance['urgency_level'] = 'ACTION_REQUIRED'
                guidance['headline'] = 'صدر قرار المجلس برفض/تأجيل الاعتماد — متاح قيد تظلم قانوني'
                guidance['tasks'] = [
                    {'text': 'الاطلاع على الحيثيات والأسباب القانونية والفنية لقرار المجلس.', 'done': True},
                    {'text': 'يحق للمؤسسة قيد تظلم رسمي إلى لجنة التظلمات المستقلة خلال 30 يوماً.', 'done': False},
                ]
                guidance['primary_btn'] = {
                    'url': f"/accreditation/{application.pk}/grievance/create/",
                    'label': 'قيد تظلم وطعن رسمي في قرار المجلس',
                    'icon': 'fa-solid fa-scale-unbalanced-flip',
                    'class': 'btn-danger',
                }

    # -------------------------------------------------------------------------
    # STAGE 7: المتابعة الدورية ودورة التحسين المستمر (6 مراحل)
    # -------------------------------------------------------------------------
    elif stage == StageChoices.STAGE_7:
        decision = getattr(application, 'council_decision', None)
        cycle_url = f"/surveillance/cycle/{decision.pk}/" if decision else "/surveillance/"
        if is_qo or role in [User.Roles.COLLEGE_DEAN, User.Roles.UNIVERSITY_PRESIDENT]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'مرحلة استدامة الجودة: تنفيذ خطة التحسين ورفع تقارير المتابعة الدورية'
            guidance['tasks'] = [
                {'text': 'تقديم الخطة التنفيذية لمعالجة الفجوات والتوصيات المرفقة بقرار الاعتماد.', 'done': False},
                {'text': 'رفع تقارير الإنجاز الدورية والشواهد الدالة على إغلاق الفجوات.', 'done': False},
            ]
            guidance['improvement_tip'] = 'الاعتماد الأكاديمي انطلاقة لثقافة التحسين المستمر وضمان استدامة الجودة.'
            guidance['primary_btn'] = {
                'url': cycle_url,
                'label': 'فتح دورة التحسين والمتابعة (6 مراحل)',
                'icon': 'fa-solid fa-arrows-spin',
                'class': 'btn-success',
            }
        elif role in [User.Roles.DG_QUALITY, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.COUNCIL_SECRETARY]:
            guidance['is_my_turn'] = True
            guidance['urgency_level'] = 'ACTION_REQUIRED'
            guidance['headline'] = 'الإشراف على دورة التحسين المستمر وتقارير المتابعة الدورية'
            guidance['tasks'] = [
                {'text': 'مراجعة خطة التحسين وتقارير الإنجاز الدورية وتنفيذ التحقق الميداني عند اللزوم.', 'done': False},
                {'text': 'رفع تقرير الإغلاق لمجلس الإدارة لاعتماد استمرارية الشهادة.', 'done': False},
            ]
            guidance['primary_btn'] = {
                'url': cycle_url,
                'label': 'إدارة دورة التحسين والمتابعة (6 مراحل)',
                'icon': 'fa-solid fa-sliders',
                'class': 'btn-primary',
            }
        else:
            guidance['is_my_turn'] = False
            guidance['urgency_level'] = 'COMPLETED'
            guidance['headline'] = 'الملف في مرحلة المتابعة الدورية والتحسين المستمر بعد نيل الاعتماد'
            guidance['tasks'] = [
                {'text': 'الشهادة مسجلة وخاضعة لدورة المتابعة والتحسين المستمر.', 'done': True},
            ]

    return guidance
