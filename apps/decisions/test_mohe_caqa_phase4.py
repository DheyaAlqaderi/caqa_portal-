"""
Phase 4 Tests — Article (41) National Quality Status Reports, Historical Equivalency
& Attestation Verifier, and Ministry-Sponsored Joint Qualification Agreements:
  1. Full Article 41 lifecycle: CAQA Chairman generates report with live KPI snapshot ->
     submits to Minister -> Minister endorses with directives -> Supreme Council adopts ->
     strict 403 RBAC enforced at every step!
  2. Historical Equivalency Verifier (/decisions/equivalency-verify/) verifies all 4 verdicts:
       - ACCREDITED_AND_LICENSED (graduation year within active certificate range)
       - LICENSED_NOT_ACCREDITED (graduation year after final license, before accreditation)
       - SUSPENDED_OR_REVOKED_WARNING (graduation year impacted by suspended/revoked cert)
       - UNVERIFIED_OR_NOT_FOUND (graduation year before any license or accreditation)
  3. Ministry-sponsored Joint Qualification Agreement creation in operations notifies Minister.
"""
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Notification, User
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
)
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    CouncilMeeting,
    NationalQualityStatusReport,
)
from apps.institutions.models import (
    AcademicProgram,
    College,
    HigherEducationLicense,
    Institution,
    OpeningRequest,
)
from apps.operations.models import TrainingProgram


class MoheCaqaPhase4ReportsEquivalencyAndAgreementsTests(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة الحكمة اليمنية',
            code='HIKMA-P4-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الطب')
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='بكالوريوس طب الأسنان',
            code='DENT-401',
            approved_seat_capacity=80,
            admissions_status=AcademicProgram.AdmissionsStatus.OPEN,
        )
        self.minister = self._mk('min_p4', User.Roles.MINISTER)
        self.sup_he = self._mk('sup_p4', User.Roles.SUPREME_COUNCIL_HE)
        self.chair = self._mk('chair_p4', User.Roles.COUNCIL_CHAIRMAN)
        self.dg_qual = self._mk('dgq_p4', User.Roles.DG_QUALITY)
        self.qo = self._mk('qo_p4', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_article41_national_quality_report_full_sovereign_lifecycle_and_rbac(self):
        # Unauthorized role blocked (403)
        self.assertEqual(
            self._c(self.qo).get(reverse('decisions:national_quality_reports_list')).status_code,
            403,
        )

        # 1) Chairman creates Article 41 Report
        r_create = self._c(self.chair).post(
            reverse('decisions:national_quality_reports_list'),
            {
                'title': 'التقرير الوطني السنوي لحالة جودة التعليم العالي 2025/2026',
                'academic_year': '2025/2026',
                'period_type': NationalQualityStatusReport.PeriodType.ANNUAL,
                'executive_summary': 'تقدم ملحوظ في التزام الجامعات بمعايير الجودة الوطنية.',
                'key_challenges': 'استكمال تجهيز المختبرات الطبية في بعض الكليات الأهلية.',
                'strategic_recommendations': 'ربط الطاقة الاستيعابية بنتائج الاعتماد الأكاديمي.',
            },
        )
        self.assertEqual(r_create.status_code, 302)
        report = NationalQualityStatusReport.objects.first()
        self.assertEqual(report.status, NationalQualityStatusReport.ReportStatus.DRAFT)
        self.assertEqual(report.metrics_snapshot['total_institutions'], 1)

        # Minister cannot submit as Chairman (403)
        self.assertEqual(
            self._c(self.minister).post(
                reverse('decisions:national_quality_report_action', args=[report.pk]),
                {'report_action': 'submit_to_minister'},
            ).status_code,
            403,
        )

        # 2) Chairman submits to Minister
        Notification.objects.all().delete()
        r_sub = self._c(self.chair).post(
            reverse('decisions:national_quality_report_action', args=[report.pk]),
            {'report_action': 'submit_to_minister'},
        )
        self.assertEqual(r_sub.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_MINISTER)
        self.assertIn(User.Roles.MINISTER, set(Notification.objects.values_list('recipient__role', flat=True)))

        # 3) Minister endorses & refers to Supreme Council
        r_end = self._c(self.minister).post(
            reverse('decisions:national_quality_report_action', args=[report.pk]),
            {
                'report_action': 'minister_endorse',
                'minister_directives': 'يُعتمد ويرفع للمجلس الأعلى للتعليم العالي لإقراره وتعميمه.',
            },
        )
        self.assertEqual(r_end.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, NationalQualityStatusReport.ReportStatus.SUBMITTED_TO_SUPREME_COUNCIL)

        # 4) Supreme Council adopts sovereignly
        r_adp = self._c(self.sup_he).post(
            reverse('decisions:national_quality_report_action', args=[report.pk]),
            {
                'report_action': 'supreme_council_adopt',
                'supreme_council_resolution_ref': 'قرار-أعلى-14-2026',
                'supreme_council_directives': 'أقرّ المجلس الأعلى التقرير ووجّه بتطبيق توصياته على القبول الموحد.',
            },
        )
        self.assertEqual(r_adp.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, NationalQualityStatusReport.ReportStatus.ADOPTED_PUBLISHED)
        self.assertEqual(report.supreme_council_resolution_ref, 'قرار-أعلى-14-2026')

        # Printable detail view renders all directives & snapshot cleanly
        r_det = self._c(self.minister).get(reverse('decisions:national_quality_report_detail', args=[report.pk]))
        self.assertEqual(r_det.status_code, 200)
        self.assertContains(r_det, 'قرار-أعلى-14-2026')

    def test_historical_equivalency_verifier_all_four_verdicts(self):
        # Program licensed in 2021 (Final Active License)
        HigherEducationLicense.objects.create(
            license_number='LIC-FIN-2021-01',
            license_type=HigherEducationLicense.LicenseType.FINAL,
            entity_type=OpeningRequest.EntityType.BACHELOR_PROGRAM,
            entity_name=self.program.name,
            institution=self.inst,
            college=self.college,
            program=self.program,
            issue_date=date(2021, 5, 1),
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        )
        # Program accredited 2023–2027 (GOLD tier)
        app = AccreditationApplication.objects.create(
            application_number='CAQA-EQ-P4-01',
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.qo,
            status=ApplicationStatus.FULL_ACCREDITATION,
        )
        mtg = CouncilMeeting.objects.create(meeting_number='MEET-EQ-P4', meeting_date=date(2023, 6, 1))
        dec = AccreditationDecision.objects.create(
            application=app,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            accreditation_tier=AccreditationTier.GOLD,
            decree_number='DEC-EQ-2023',
            decision_date=date(2023, 6, 1),
            start_date=date(2023, 6, 1),
            expiry_date=date(2027, 6, 1),
            legal_justifications='استيفاء كامل.',
        )
        cert = AccreditationCertificate.objects.create(
            decision=dec,
            national_registry_code='CAQA-EQ-GOLD-2023',
            issue_date=date(2023, 6, 1),
            status=AccreditationCertificate.CertificateStatus.ACTIVE,
            is_published_in_registry=True,
        )

        anon = Client()
        url = reverse('decisions:historical_equivalency_verifier')

        # 1) Graduation year 2025 -> ACCREDITED_AND_LICENSED (with GOLD tier!)
        r_2025 = anon.get(url, {'institution_id': self.inst.pk, 'program_id': self.program.pk, 'graduation_year': '2025'})
        self.assertEqual(r_2025.status_code, 200)
        self.assertContains(r_2025, 'data-verdict="ACCREDITED_AND_LICENSED"')
        self.assertContains(r_2025, 'اعتماد ذهبي')

        # 2) Graduation year 2022 -> LICENSED_NOT_ACCREDITED (licensed since 2021, accredited starting 2023)
        r_2022 = anon.get(url, {'institution_id': self.inst.pk, 'program_id': self.program.pk, 'graduation_year': '2022'})
        self.assertContains(r_2022, 'data-verdict="LICENSED_NOT_ACCREDITED"')

        # 3) Graduation year 2019 -> UNVERIFIED_OR_NOT_FOUND (prior to 2021 license)
        r_2019 = anon.get(url, {'institution_id': self.inst.pk, 'program_id': self.program.pk, 'graduation_year': '2019'})
        self.assertContains(r_2019, 'data-verdict="UNVERIFIED_OR_NOT_FOUND"')

        # 4) Suspend certificate in 2025 -> Graduation year 2026 shows SUSPENDED_OR_REVOKED_WARNING!
        cert.status = AccreditationCertificate.CertificateStatus.SUSPENDED
        cert.is_revoked = True
        cert.revocation_date = date(2025, 9, 1)
        cert.revocation_reason = 'تعليق إثر عدم استيفاء خطة التحسين.'
        cert.save()
        r_2026 = anon.get(url, {'institution_id': self.inst.pk, 'program_id': self.program.pk, 'graduation_year': '2026'})
        self.assertContains(r_2026, 'data-verdict="SUSPENDED_OR_REVOKED_WARNING"')

    def test_ministry_sponsored_joint_qualification_agreement_notifies_minister(self):
        Notification.objects.all().delete()
        r = self._c(self.dg_qual).post(
            reverse('operations:training_create'),
            {
                'title': 'اتفاقية التأهيل والدعم الفني لبرنامج طب الأسنان',
                'program_kind': TrainingProgram.ProgramKind.QUALIFICATION_AGREEMENT,
                'is_ministry_sponsored': '1',
                'partner_institution_id': str(self.inst.pk),
                'trainer_name': 'فريق التأهيل الوطني المشترك',
                'start_date': '2026-01-10',
                'end_date': '2026-06-10',
                'target_audience': 'مركز ضمان الجودة وكلية الطب',
            },
        )
        self.assertEqual(r.status_code, 302)
        tp = TrainingProgram.objects.get(title='اتفاقية التأهيل والدعم الفني لبرنامج طب الأسنان')
        self.assertTrue(tp.is_ministry_sponsored)
        self.assertEqual(tp.program_kind, TrainingProgram.ProgramKind.QUALIFICATION_AGREEMENT)
        self.assertEqual(tp.partner_institution_id, self.inst.pk)
        self.assertIn(User.Roles.MINISTER, set(Notification.objects.values_list('recipient__role', flat=True)))
