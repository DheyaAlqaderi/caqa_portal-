# تقرير تفصيلي حول محتويات مجلد apps

## الغرض
شرح المكونات البرمجية داخل مجلد apps ودور كل تطبيق ونماذجه وواجهاته ومسارات العمل.

## التطبيقات

### 1. تطبيق accounts

**الوصف الرئيسي:** إدارة الهوية والحسابات والأدوار والصلاحيات والإشعارات والمكتبات الرقمية والتشغيل الفني.

**النماذج الأساسية:**
- User: الحساب الأساسي، يحتوي الدور وحالة الموافقة والمؤسسة واللقب والتخصص وحالة القفل ومحاولات الدخول.
- Notification وSMSLog: إشعارات المستخدم ورسائل الجوال وسجلاتها.
- UserDocument وDocumentShare: مستندات المستخدم ومشاركة المستندات داخلياً.
- AuditLog وScheduledReminderLog: سجل التدقيق والتنبيهات المجدولة.
- DynamicPermission وRolePermissionAssignment وUserPermissionOverride: الصلاحيات الديناميكية والتعيين حسب الدور والاستثناءات الفردية.
- PermissionAuditRecord وPermissionAuditQuerySet: سجل من يفعل أو يعطل صلاحية وأي دور أو مستخدم تأثر.
- SystemConfiguration وSystemBackupRecord: إعدادات النظام وعمليات النسخ الاحتياطي.

**دوال العرض والمنطق:** تسجيل الدخول والخروج والتسجيل واختيار الدور وموافقة الحسابات؛ لوحة المستخدمين؛ مصفوفة الصلاحيات والاستثناءات وسجل التدقيق؛ التنبيهات ومكتبة المستندات؛ لوحة النظام الفني والنسخ الاحتياطي والمراقبة الصحية والسجلات.

**الواجهات/Templates:** صفحات login وregister وprofile وpending approval وnotification وlibrary ولوحات sysadmin وpermission matrix وأدوات النسخ الاحتياطي.

**الملفات الأساسية:** models.py وviews.py وsysadmin_views.py وpermissions.py وlibrary_service.py وsms_service.py وurls.py.

### 2. تطبيق institutions

**الوصف الرئيسي:** قاعدة السجل الوطني للمؤسسات التعليمية والهيكل الأكاديمي.

**النماذج الأساسية:**
- Institution: اسم المؤسسة ورمزها ونوعها والمحافظة والعنوان وسنة التأسيس ورئيسها ومركز الجودة.
- College: الكليات التابعة للمؤسسة وعميدها وبياناتها.
- Department: الأقسام الأكاديمية ورؤساء الأقسام.
- AcademicProgram: البرنامج الأكاديمي ومستواه ونظام دراستهم وعدد الساعات وعدد الطلاب والخريجين.

**دوال العرض والمنطق:** قوائم المؤسسات وإضافة مؤسسة وتفاصيلها؛ إنشاء كلية وقسم وبرنامج؛ واجهة API لاسترداد الهيكل التابع لمؤسسة.

**الواجهات/Templates:** قوائم المؤسسات والنماذج والتفاصيل وسجل المؤسسات والبرامج العام دون تسجيل دخول.

**الملفات الأساسية:** models.py وviews.py وpublic_views.py وpublic_urls.py وurls.py.

### 3. تطبيق standards

**الوصف الرئيسي:** إدارة الدلائل والمعايير الوطنية والمؤشرات وسلالم التقييم المستخدمة في الاعتماد.

**النماذج الأساسية:**
- AccreditationTrackType: الاعتماد المؤسسي والبرامجي واعتماد برامج الطب البشري.
- StandardVersion: إصدار دليل معياري بحالة مسودة أو مراجعة أو معتمد أو سارٍ أو متقاعد.
- StandardCategory: المعيار الرئيسي ورمزه ووزنه النسبي وترتيبه ومساره.
- StandardIndicator: المؤشر الفرعي وشرح تحققـه والشواهد المقترحة وخاصية الجوهرية.
- RubricEvaluationLevel: درجات التقدير من 0 إلى 3.

**دوال العرض والمنطق:** دليل المعايير؛ إدارة الفئات والمؤشرات وإصدارات المعايير؛ إنشاء وتعديل عناصر قاعدة المعايير.

**الواجهات/Templates:** guide وmanage dashboard ونماذج الفئة والمؤشر وإصدار الدليل.

**الملفات الأساسية:** models.py وviews.py وurls.py.

### 4. تطبيق accreditation

**الوصف الرئيسي:** القلب التشغيلي للمشروع؛ يدير طلب الاعتماد والدراسة الذاتية والشواهد والفحص واللجان والتقرير.

**النماذج الأساسية:**
- StageChoices وApplicationStatus: المراحل الإجرائية السبعة وحالات الطلب التفصيلية.
- AccreditationApplication: الطلب ومرجعه ومساره والمؤسسة والبرنامج وإصدار المعايير والرسوم ورئيس الجامعة المعتمد عليه.
- SelfStudyReport وSelfStudyIndicatorResponse: الدراسة الذاتية وردود المؤسسة بحسب المؤشرات.
- EvidenceDocument: شواهد الأدلة المرفوعة وارتباطها بالمعيار والمؤشر.
- DeskReviewEvaluation وDeskReviewChecklistItem: الفحص المكتبي ونتائج الاستيفاء وقائمة النواقص.
- ReviewTeam وReviewTeamMember: فريق المحكمين وأدوار كل عضو.
- IndicatorEvaluationScore وExternalReviewReport: درجات التقييم والتقرير الخارجي.
- ConflictOfInterestDeclaration وApplicationStatusHistory: النزاهة وسجل الانتقالات.
- GrievanceAppeal وSecretariatAssessmentComparisonReport: التظلمات داخل الاعتماد وتقرير المقارنة بالأمانة.

**دوال العرض والمنطق:** قوائم المسارين؛ إنشاء الطلب وعرضه؛ الدراسة الذاتية والأدلة؛ الفحص المكتبي؛ تشكيل الفريق؛ تعارض المصالح؛ التقييم بالrubrics والتقرير الخارجي؛ حق الرد والتقارير؛ لوحة المجلس والمقارنة والتوصيات؛ تحليل الجودة وواجهات API.

**الواجهات/Templates:** application create/detail/list/report، self-study، evidence، desk-review، review-team، rubrics، external report، grievance، timeline، dossier، board review.

**الملفات الأساسية:** models.py وviews.py وworkflow.py وapi_views.py وai_analyzer.py وguidance_engine.py وurls.py وapi_urls.py.

### 5. تطبيق site_visits

**الوصف الرئيسي:** توثيق الزيارة الميدانية والحصول على أدلة واقعية من أرض المؤسسة.

**النماذج الأساسية:**
- SiteVisitSchedule: جدولة الزيارة وموعدها ومكانها وجدولها وحالةها وبيانات اللقاء الختامي.
- FacilityInspection: معاينات القاعات والمعامل والمكتبات والمرافق السريرية والبنية التحتية والسلامة.
- StakeholderInterview: مقابلات القيادة وأعضاء التدريس والطلاب والإدارة والخريجين وأرباب العمل.
- AcademicAuditRecord: تدقيق نماذج الامتحانات وأعمال الطلاب وملفات المقررات ودرجات الكنترول.

**دوال العرض والمنطق:** لوحة الزيارة الموحدة؛ تسجيل المرافق والمقابلات والتدقيق الأكاديمي وإتمام الزيارة.

**الواجهات/Templates:** console.html، وهي واجهة مركزة لأنشطة الزيارة.

**الملفات الأساسية:** models.py وviews.py وservices.py وurls.py.

### 6. تطبيق decisions

**الوصف الرئيسي:** حوكمة جلسات المجلس والقرارات والتصويت والمحاضر والشهادات والتحقق العام والمعاملات السيادية.

**النماذج الأساسية:**
- CouncilMeeting وCouncilMeetingAttendance وCouncilMeetingAttachment: اجتماع المجلس والحضور والمرفقات.
- CouncilAgendaItem وCouncilAgendaDiscussion: بنود جدول الأعمال والمناقشات.
- CouncilBallot وCouncilBallotVoterRecord وCouncilSecretVote وCouncilPublicVote: التصويت المفتوح والسريري وسجل الأصوات.
- CouncilMeetingMinutes وCouncilMeetingMinutesVersion وCouncilResolution: المحاضر وإصداراتها والقرارات.
- AccreditationDecision وAccreditationCertificate وCertificateRevocationRecord: قرار الاعتماد والشهادة وإلغاءها.
- BoardNomination وCouncilPolicy وSovereignTransaction وTransactionMovementHistory: الترشيحات والسياسات والمعاملات السيادية وحركتها.

**دوال العرض والمنطق:** إدارة الاجتماعات وجدول الأعمال والدعوات والحضور والتصويت والمحاضر والقرارات؛ إصدار الشهادة والتحقق منها وإدارتها؛ ترشيحات الوزير والسياسات والحسابات السيادية.

**الواجهات/Templates:** مجلس workspace، meetings، agenda dossier، certificates، verification public، minister dashboard.

**الملفات الأساسية:** models.py وviews.py وminister_views.py وpdf_services.py وurls.py.

### 7. تطبيق surveillance

**الوصف الرئيسي:** متابعة الاعتماد بعد صدوره، وتغطية التحسين المستمر والتقارير السنوية والزيارات الرقابية.

**النماذج الأساسية:**
- ContinuousImprovementPlan: خطة إصلاح مرتبطة بقرار الاعتماد وحالتها ومراجعتها.
- AnnualMonitoringReport: تقرير متابعة سنوي للتقدم والتحسينات.
- SurveillanceVisit: زيارة استطلاعية دورية أو مشروطة أو استثنائية.
- CorrectiveActionItem: بند تصحيحي مسؤول وتاريخ استحقاق ومؤشر قياس وإثبات.
- ImprovementPlanEvidence: ملف شاهد مرتبط بالخطة أو الإجراء أو التقرير السنوي.

**دوال العرض والمنطق:** لوحة المتابعة؛ تقديم ومراجعة الخطة والتقرير؛ اعتماد المجلس؛ إنشاء بنود التصحيح ورفع الأدلة؛ تكليف المراجع وتوثيق الزيارة النهائية.

**الواجهات/Templates:** dashboard وmanage وreviewer assignments وreviewer visit detail.

**الملفات الأساسية:** models.py وviews.py وurls.py.

### 8. تطبيق operations

**الوصف الرئيسي:** الخدمات المساندة: التدريب والدعم الفني والرسوم والفواتير والتذكيرات.

**النماذج الأساسية:**
- TrainingProgram وTrainingParticipant: ورش وجلسات تدريبية وحضور المشتركين وشهادات المشاركة.
- SupportTicket: تذاكر الدعم الفني والإجرائي والمعايييري والمالي والتحقق.
- FeeSchedule وInvoice: لائحة الرسوم والمطالبة المالية وسدادها وإثباتها.

**دوال العرض والمنطق:** قوائم التدريب والتسجيل؛ إنشاء وتحديث التذاكر؛ لائحة الفواتير وإنشاء المطالبة وعرضها.

**الواجهات/Templates:** training وsupport tickets وinvoices.

**الملفات الأساسية:** models.py وviews.py وservices.py وdeadline_engine.py وurls.py.

### 9. تطبيق grievances

**الوصف الرئيسي:** إدارة التظلمات والطعون الأكاديمية بصورة منفصلة وحازمة لمنع تعارض المصالح.

**النماذج الأساسية:**
- GrievanceAppeal: عريضة الطعن والحالة والسند والرسوم والتقرير والقرار النهائي.
- GrievanceLegalReview: الفحص القانوني والشكلي للطلب.
- GrievanceCommittee وGrievanceCommitteeMember: لجنة مستقلة وأعضاؤها وتعارض مصالحهم.
- GrievanceVote وBlacklistedReviewerForApplication: التصويت وقائمة المحكمين المحظورين لطلب معين.

**دوال العرض والمنطق:** قائمة التظلمات؛ تقديم العريضة؛ المراجعة القانونية؛ تشكيل اللجنة؛ إعلان النزاهة؛ اجتماعات اللجنة والتصويت.

**الواجهات/Templates:** petition وdetail وlist ومنتديات لجنة التظلمات.

**الملفات الأساسية:** models.py وviews.py وservices.py وpermissions.py وurls.py.

## دورة البيانات

1. يتم تسجيل المستخدم وتحديد دوره ومؤسسته وحالة موافقته في تطبيق accounts.
2. يضاف الهيكل المؤسسي للجامعة والكليات والأقسام والبرامج عبر institutions.
3. يختار الطلب إصدار المعايير المناسب من standards.
4. يتم إنشاء طلب الاعتماد وتعبئة الدراسة الذاتية ورفع الأدلة في accreditation.
5. يمر الطلب بالفحص المكتبي وتشكيل فريق مراجعة وتضارب المصالح والتقييم المعياري.
6. توثق الزيارة الميدانية واللقاءات والتدقيق الأكاديمي في site_visits.
7. يورد التقرير النهائي لجدول أعمال المجلس في decisions، ثم تصدر الشهادة أو قرار التأجيل والرفض.
8. بعد الاعتماد، تدير surveillance خطط التحسين والتقارير السنوية والزيارات الاستطلاعية.
9. يستعمل operations للمناشط التدريبية والدعم والرسوم والفواتير.
10. في حال الاعتراض، ينتقل الطرف إلى grievances ويتم فحص الطعن عبر لجنة مستقلة.