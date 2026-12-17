from datetime import date
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution
from apps.standards.models import AccreditationTrackType
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.decisions.models import CouncilMeeting, AccreditationDecision, CouncilPolicy
from apps.surveillance.models import ContinuousImprovementPlan, AnnualMonitoringReport
from apps.operations.models import TrainingProgram, TrainingParticipant, SupportTicket


class DGQualityHubTests(TestCase):
    """
    اختبار شامل لبوابة مدير عام ضمان الجودة والتأهيل (5 أقسام):
      - عزل الصلاحيات (403 Forbidden) والتوجيه التلقائي من core_dashboard.
      - القسم 1: المراجعة الفنية لخطط التحسين وتقارير المتابعة والرفع لرئيس المجلس (القسم 5).
      - القسم 2: إنشاء برنامج تدريبي وإصدار شهادة مشاركة معتمدة.
      - القسم 3: رفع مسودة سياسة وطنية لضمان الجودة للسكرتارية (القسم 7).
      - القسم 4: الرد الفني على استفسارات المعايير وإغلاق التذكرة.
    """

    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة النهضة الأهلية',
            code='NAHDA-QUAL-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
        )

        def mk(username, role, inst=None):
            return User.objects.create_user(
                username=username,
                password='password123',
                role=role,
                institution=inst,
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )

        self.dg_quality = mk('dg_qual_test', User.Roles.DG_QUALITY)
        self.chairman = mk('dgq_chair', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = mk('dgq_secgen', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.sec = mk('dgq_sec', User.Roles.COUNCIL_SECRETARY)
        self.uni_pres = mk('dgq_uni_pres', User.Roles.UNIVERSITY_PRESIDENT, self.inst)
        self.uni_qo = mk('dgq_uni_qo', User.Roles.INSTITUTION_OFFICER, self.inst)

        self.app = AccreditationApplication.objects.create(
            application_number='CAQA-DGQ-2026-01',
            institution=self.inst,
            applicant_user=self.uni_qo,
            track=AccreditationTrackType.INSTITUTIONAL,
            status=ApplicationStatus.CONDITIONAL_ACCREDITATION,
        )
        self.meeting = CouncilMeeting.objects.create(
            meeting_number='CM-DGQ-2026-01',
            meeting_date=date(2026, 12, 1),
            location='قاعة المجلس',
            chairperson_user=self.chairman,
        )
        self.decision = AccreditationDecision.objects.create(
            meeting=self.meeting,
            application=self.app,
            decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            decree_number='قرار-جودة-2026-01',
            decision_date=date(2026, 12, 1),
            legal_justifications='اعتماد مشروط بخطة تحسين.',
        )
        self.cip = ContinuousImprovementPlan.objects.create(
            decision=self.decision,
            plan_title='خطة تحسين البنية التحتية والمختبرات',
            status=ContinuousImprovementPlan.PlanStatus.SUBMITTED,
            implementation_timeframe='12 شهراً',
            corrective_actions_matrix='تحديث المختبرات وتعيين كادر فني.',
            submitted_by=self.uni_qo,
        )
        self.amr = AnnualMonitoringReport.objects.create(
            decision=self.decision,
            year_number=1,
            reporting_period='2026/2027',
            progress_summary='نسبة الإنجاز 85% في توصيات الاعتماد.',
            quality_improvements_achieved='تطوير 4 مختبرات متخصصة.',
            review_status=AnnualMonitoringReport.ReviewStatus.SUBMITTED,
            submitted_by=self.uni_qo,
        )
        self.ticket = SupportTicket.objects.create(
            institution=self.inst,
            user=self.uni_qo,
            ticket_number='TKT-QUAL-001',
            category=SupportTicket.TicketCategory.STANDARDS,
            subject='استفسار حول شواهد المعيار الرابع',
            message='ما الشواهد المطلوبة لتوثيق مخرجات التعلم؟',
            status=SupportTicket.TicketStatus.OPEN,
        )

    def test_dg_quality_5_sections_rbac_surveillance_training_policy_and_tickets(self):
        # 0. Strict RBAC
        for forbidden in [self.chairman, self.uni_pres, self.sec]:
            self.client.force_login(forbidden)
            self.assertEqual(self.client.get(reverse('accreditation:dg_quality_hub')).status_code, 403)
            self.assertEqual(
                self.client.post(reverse('accreditation:dg_quality_review_cip', args=[self.cip.pk])).status_code,
                403,
            )

        # Auto-routing & all 5 sections return 200 for DG_QUALITY
        self.client.force_login(self.dg_quality)
        self.assertRedirects(self.client.get(reverse('core_dashboard')), reverse('accreditation:dg_quality_hub'))
        for s in range(1, 6):
            r = self.client.get(f"{reverse('accreditation:dg_quality_hub')}?section={s}")
            self.assertEqual(r.status_code, 200)

        # 1. Section 1: Review CIP -> NEEDS_REVISION then REFER_COUNCIL
        self.client.post(reverse('accreditation:dg_quality_review_cip', args=[self.cip.pk]), {
            'review_decision': 'NEEDS_REVISION',
            'review_notes': 'يرجى إرفاق جدول التكلفة التقديرية.',
        })
        self.cip.refresh_from_db()
        self.assertEqual(self.cip.status, ContinuousImprovementPlan.PlanStatus.NEEDS_REVISION)

        Notification.objects.all().delete()
        self.client.post(reverse('accreditation:dg_quality_review_cip', args=[self.cip.pk]), {
            'review_decision': 'REFER_COUNCIL',
            'review_notes': 'مستوفية فنياً وترفع لمجلس الإدارة لإصدار القرار.',
        })
        self.cip.refresh_from_db()
        self.assertEqual(self.cip.status, ContinuousImprovementPlan.PlanStatus.REFERRED_TO_COUNCIL)
        self.assertTrue(Notification.objects.filter(recipient=self.chairman, url='/decisions/chairman-hub/?section=5').exists())

        # Review Annual Monitoring Report -> REFER_COUNCIL
        Notification.objects.all().delete()
        self.client.post(reverse('accreditation:dg_quality_review_amr', args=[self.amr.pk]), {
            'review_decision': 'REFER_COUNCIL',
            'review_notes': 'التقرير السنوي مستوفٍ ويرفع للمجلس.',
        })
        self.amr.refresh_from_db()
        self.assertEqual(self.amr.review_status, AnnualMonitoringReport.ReviewStatus.REFERRED_TO_COUNCIL)
        self.assertTrue(Notification.objects.filter(recipient=self.chairman, url='/decisions/chairman-hub/?section=5').exists())

        # 2. Section 2: Create Training Program & Issue Certificate
        self.client.post(reverse('accreditation:dg_quality_create_training'), {
            'title': 'ورشة تأهيل مسؤولي ضمان الجودة 2026',
            'trainer_name': 'أ.د. خالد المنصور',
            'start_date': '2026-12-20',
            'end_date': '2026-12-22',
            'target_audience': 'عمداء ومسؤولو الجودة',
        })
        prog = TrainingProgram.objects.get(title='ورشة تأهيل مسؤولي ضمان الجودة 2026')
        part = TrainingParticipant.objects.create(program=prog, user=self.uni_qo, attendance_rate=80, certificate_issued=False)

        Notification.objects.all().delete()
        self.client.post(reverse('accreditation:dg_quality_issue_training_cert', args=[part.pk]), {
            'attendance_rate': '95',
        })
        part.refresh_from_db()
        self.assertTrue(part.certificate_issued)
        self.assertEqual(part.attendance_rate, 95)
        self.assertTrue(Notification.objects.filter(recipient=self.uni_qo, title__icontains=prog.title).exists())

        # 3. Section 3: Propose National Quality Policy Draft -> Routed to Secretariat Section 7
        Notification.objects.all().delete()
        self.client.post(reverse('decisions:policy_create_draft'), {
            'title': 'دليل ضمان الجودة الداخلية للجامعات 2026',
            'policy_type': CouncilPolicy.PolicyType.NATIONAL_QUALITY_POLICY,
            'version_number': '1.0',
            'target_audience': CouncilPolicy.TargetAudience.UNIVERSITIES_ONLY,
            'summary': 'إطار مرجعي لوحدات ضمان الجودة في الجامعات.',
            'next_url': '/accreditation/dg-quality-hub/?section=3',
        })
        pol = CouncilPolicy.objects.get(title='دليل ضمان الجودة الداخلية للجامعات 2026')
        self.assertEqual(pol.status, CouncilPolicy.RatificationStatus.DRAFT)
        self.assertTrue(Notification.objects.filter(recipient=self.sec, url='/accreditation/secretariat-hub/?section=7').exists())

        # 4. Section 4: Reply & Resolve Standards Support Ticket
        Notification.objects.all().delete()
        self.client.post(reverse('accreditation:dg_quality_reply_ticket', args=[self.ticket.pk]), {
            'response_notes': 'يرجى إرفاق مصفوفة مخرجات التعلم وتقارير قياس المقررات.',
            'status': SupportTicket.TicketStatus.RESOLVED,
        })
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, SupportTicket.TicketStatus.RESOLVED)
        self.assertTrue(Notification.objects.filter(recipient=self.uni_qo, title__icontains=self.ticket.ticket_number).exists())
