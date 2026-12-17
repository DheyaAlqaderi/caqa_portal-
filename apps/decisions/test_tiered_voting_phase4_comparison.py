"""
Phase 4 Verification Suite — Interactive Analytical Comparison Inside Council Voting Sessions:
  1. Meeting room renders the "مقارنة تحليلية" button & interactive file selection modal.
  2. Strict RBAC blocks uninvited Board Members & non-council users (403).
  3. Selecting < 2 files shows a clear validation prompt without crashing.
  4. Selecting 2+ docketed files (SSR + Final External Report + Evidences) generates a Formal Printable
     Analytical Comparison Report with side-by-side matrix, indicator-level Δ variance,
     evidence counts, advisory tier guidance, and AuditLog trace.
  5. Anti-IDOR protection strictly ignores file keys belonging to other meetings.
"""
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import AuditLog, User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
    EvidenceDocument,
    FinalExternalEvaluationReport,
    IndicatorEvaluationScore,
    SelfStudyIndicatorResponse,
    SelfStudyReport,
)
from apps.decisions.models import (
    CouncilAgendaItem,
    CouncilEvaluationDossier,
    CouncilMeeting,
    CouncilMeetingAttendance,
)
from apps.institutions.models import Institution
from apps.standards.models import (
    RubricEvaluationLevel,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)


class SessionAnalyticalComparisonPhase4Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.chairman = User.objects.create_user(
            username='chair_cmp4', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
            first_name='رئيس', last_name='المجلس',
        )
        cls.bm_invited = User.objects.create_user(
            username='bm_inv_cmp4', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='د. خالد', last_name='المدعو',
        )
        cls.bm_uninvited = User.objects.create_user(
            username='bm_uninv_cmp4', password='TestPassword123!', role='BOARD_MEMBER',
            first_name='عضو', last_name='غير مدعو',
        )
        cls.reviewer = User.objects.create_user(
            username='rev_cmp4', password='TestPassword123!', role='EXTERNAL_REVIEWER',
        )
        cls.inst = Institution.objects.create(
            name='جامعة الحكمة للاختبار', code='UNI-CMP4', governorate='صنعاء',
        )
        cls.applicant = User.objects.create_user(
            username='qo_cmp4', password='TestPassword123!', role='INSTITUTION_OFFICER',
            institution=cls.inst,
        )

        cls.std_ver = StandardVersion.objects.create(
            version_number='V-CMP4-2026',
            title='معايير الاعتماد المؤسسي 2026',
            track=AccreditationTrackType.INSTITUTIONAL,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        cls.cat = StandardCategory.objects.create(
            version=cls.std_ver,
            track=AccreditationTrackType.INSTITUTIONAL,
            code='CMP-STD-01',
            title='الحوكمة والقيادة الأكاديمية',
            order=1,
        )
        cls.ind1 = StandardIndicator.objects.create(
            category=cls.cat,
            code='CMP-IND-1.1',
            title='الخطة الاستراتيجية والرسالة',
            explanation='وجود خطة استراتيجية محدثة ومعتمدة.',
            order=1,
        )
        cls.ind2 = StandardIndicator.objects.create(
            category=cls.cat,
            code='CMP-IND-1.2',
            title='تجهيز المعامل والمختبرات البحثية',
            explanation='توفر معامل بحثية وتجهيزات حديثة.',
            order=2,
        )

        cls.app = AccreditationApplication.objects.create(
            institution=cls.inst,
            applicant_user=cls.applicant,
            track=AccreditationTrackType.INSTITUTIONAL,
            standard_version=cls.std_ver,
            application_number='CAQA-CMP4-2026-0001',
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
            president_endorsed=True,
        )
        cls.ssr = SelfStudyReport.objects.create(
            application=cls.app,
            executive_summary='ملخص الدراسة الذاتية لجامعة الحكمة.',
            internal_committee_names='لجنة الجودة المركزية',
            strengths_overview='حوكمة مؤسسية راسخة وبرامج حديثة.',
            weaknesses_and_challenges='تطوير بعض التجهيزات المخبرية.',
            is_locked=True,
        )
        # Self-study claims MET (100%) on BOTH ind1 & ind2
        SelfStudyIndicatorResponse.objects.create(
            report=cls.ssr, indicator=cls.ind1,
            compliance_level=SelfStudyIndicatorResponse.ComplianceLevel.MET,
            justification='الخطة معتمدة ومنفذة بالكامل.',
        )
        SelfStudyIndicatorResponse.objects.create(
            report=cls.ssr, indicator=cls.ind2,
            compliance_level=SelfStudyIndicatorResponse.ComplianceLevel.MET,
            justification='المعامل جاهزة وفق التقييم الذاتي.',
        )
        # Evidence uploaded only for ind1 (1 of 2 -> 50% coverage)
        EvidenceDocument.objects.create(
            application=cls.app, indicator=cls.ind1,
            code='EV-CMP-01', title='وثيقة الخطة الاستراتيجية المعتمدة',
        )
        # External evaluator scores ind1 FULLY_MET (100%) and ind2 PARTIALLY_MET (45% -> delta -55% self-inflation!)
        IndicatorEvaluationScore.objects.create(
            application=cls.app, indicator=cls.ind1, evaluator=cls.reviewer,
            score_level=RubricEvaluationLevel.FULLY_MET,
            strengths='خطة استراتيجية نموذجية',
        )
        IndicatorEvaluationScore.objects.create(
            application=cls.app, indicator=cls.ind2, evaluator=cls.reviewer,
            score_level=RubricEvaluationLevel.PARTIALLY_MET,
            weaknesses='نقص في تجهيزات المعامل البحثية مقارنة بالتقييم الذاتي',
        )
        cls.final_rep = FinalExternalEvaluationReport.objects.create(
            application=cls.app,
            cover_title='التقرير النهائي للتقييم الخارجي — جامعة الحكمة',
            executive_summary='نتائج متميزة في الحوكمة مع فجوة مخبرية قابلة للمعالجة.',
            team_composition_and_expertise='فريق مراجعة مستقل',
            evaluation_methodology='زيارة ميدانية وفحص شواهد',
            standards_evaluation_results='متوسط استيفاء مرتفع في الحوكمة',
            evidence_analysis='شواهد الحوكمة مكتملة وتنقص شواهد المعامل',
            key_strengths='قيادة أكاديمية فاعلة وخطة استراتيجية قوية',
            deficiencies_and_gaps='نقص تجهيزات معمل البحث العلمي',
            actionable_recommendations='استكمال تجهيز المختبر خلال 6 أشهر',
            technical_opinion='توصية بالاعتماد مع متابعة تجهيز المعمل',
            final_recommendation=FinalExternalEvaluationReport.RecommendationType.FULL_ACCREDITATION,
            is_signed_by_chair=True,
        )
        cls.dossier = CouncilEvaluationDossier.objects.create(
            application=cls.app,
            dossier_number='DOSS-CMP4-0001',
            title='ملف التقييم الجامع — جامعة الحكمة',
            status=CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            dg_eval_sent=True,
            dg_acc_sent=True,
            secgen_executive_memo='نرفع الملف الجامع للمجلس للتصويت.',
        )

        # Meeting 1 (target meeting)
        cls.meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-CMP4-01',
            meeting_date=date.today(),
            chairperson_name=cls.chairman.get_full_name(),
            chairperson_user=cls.chairman,
            status=CouncilMeeting.MeetingStatus.IN_SESSION,
            quorum_required=2,
        )
        cls.dossier.docketed_meeting = cls.meeting
        cls.dossier.save(update_fields=['docketed_meeting'])
        CouncilMeetingAttendance.objects.create(
            meeting=cls.meeting, member=cls.chairman,
            attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
            status=CouncilMeetingAttendance.RSVPStatus.ATTENDED,
            is_currently_present=True,
        )
        CouncilMeetingAttendance.objects.create(
            meeting=cls.meeting, member=cls.bm_invited,
            attendee_category=CouncilMeetingAttendance.AttendeeCategory.VOTING_MEMBER,
            status=CouncilMeetingAttendance.RSVPStatus.ATTENDED,
            is_currently_present=True,
        )
        cls.agenda_item = CouncilAgendaItem.objects.create(
            meeting=cls.meeting,
            item_number='بند-1',
            position=1,
            title='التصويت على ملف جامعة الحكمة',
            item_category=CouncilAgendaItem.ItemCategory.INSTITUTIONAL_ACCREDITATION,
            description='ملف التقييم الجامع',
            application=cls.app,
            evaluation_dossier=cls.dossier,
        )

        # Separate Meeting 2 (for anti-IDOR verification)
        cls.other_meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-CMP4-OTHER',
            meeting_date=date.today(),
            chairperson_name=cls.chairman.get_full_name(),
            chairperson_user=cls.chairman,
            status=CouncilMeeting.MeetingStatus.IN_SESSION,
        )
        cls.other_item = CouncilAgendaItem.objects.create(
            meeting=cls.other_meeting,
            item_number='بند-أجنبي',
            position=1,
            title='ملف سري في جلسة أخرى',
            item_category=CouncilAgendaItem.ItemCategory.OTHER_TOPIC,
            description='لا يجوز تسريبه للجلسة الأولى',
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_analytical_comparison_button_selection_report_and_rbac_idor(self):
        # 1. Invited Board Member sees "مقارنة تحليلية" button & modal inside meeting room
        c_bm = self._c(self.bm_invited)
        r_room = c_bm.get(reverse('decisions:phase3_meeting_room', args=[self.meeting.pk]))
        self.assertEqual(r_room.status_code, 200)
        room_html = r_room.content.decode('utf-8')
        self.assertIn('مقارنة تحليلية', room_html)
        self.assertIn('caqaAnalyticalCompareModal', room_html)
        self.assertIn(f'ssr:{self.agenda_item.pk}', room_html)
        self.assertIn(f'external_final:{self.agenda_item.pk}', room_html)

        # 2. Strict RBAC: Uninvited Board Member & Reviewer get 403
        cmp_url = reverse('decisions:phase3_analytical_comparison', args=[self.meeting.pk])
        self.assertEqual(self._c(self.bm_uninvited).get(cmp_url).status_code, 403)
        self.assertEqual(self._c(self.reviewer).get(cmp_url).status_code, 403)

        # 3. Selecting only 1 file -> friendly warning, no crash
        r_one = c_bm.post(cmp_url, {'file_keys': [f'ssr:{self.agenda_item.pk}']})
        self.assertEqual(r_one.status_code, 200)
        self.assertFalse(r_one.context['comparison_ready'])
        self.assertContains(r_one, 'ملفين أو تقريرين على الأقل')

        # 4. Selecting 3 files (SSR + External Final + Evidences) + injecting foreign key (IDOR attempt)
        r_cmp = c_bm.post(cmp_url, {
            'file_keys': [
                f'ssr:{self.agenda_item.pk}',
                f'external_final:{self.agenda_item.pk}',
                f'evidences:{self.agenda_item.pk}',
                f'ssr:{self.other_item.pk}',  # Foreign meeting key -> MUST be ignored!
            ],
        })
        self.assertEqual(r_cmp.status_code, 200)
        self.assertTrue(r_cmp.context['comparison_ready'])
        self.assertEqual(len(r_cmp.context['selected_files']), 3)
        html = r_cmp.content.decode('utf-8')
        self.assertIn('تقرير المقارنة التحليلي الرسمي', html)
        self.assertIn('CMP-IND-1.1', html)
        self.assertIn('CMP-IND-1.2', html)
        self.assertIn('100.0%', html)
        self.assertIn('45.0%', html)
        self.assertIn('-55.0%', html)
        self.assertIn('تضخيم ذاتي ملحوظ', html)
        self.assertIn('مؤشر التطابق', html)
        self.assertNotIn('ملف سري في جلسة أخرى', html)  # Anti-IDOR verified!

        # 5. AuditLog recorded
        self.assertTrue(
            AuditLog.objects.filter(
                user=self.bm_invited,
                action='PHASE3_SESSION_ANALYTICAL_COMPARISON_GENERATED',
                target_id=str(self.meeting.pk),
            ).exists()
        )
