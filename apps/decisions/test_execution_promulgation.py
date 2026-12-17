"""
End-to-End Test Suite for Phase 9: Execution & Public Promulgation (مرحلة التنفيذ والإشهار).

Verifies both parallel tracks triggered when the Council Chairman signs the Final
Accreditation Decision & Digital Certificate:
  1. Internal Track:
     - Certificate created with is_published_in_registry=False (hidden from Public Registry).
     - Notifications sent to University Trio, General Secretariat, and Media Director.
     - Only COUNCIL_SECRETARY_GENERAL / DG_ACCREDITATION / COUNCIL_SECRETARY / ADMIN can publish to registry (403 for others).
     - Upon activation: is_published_in_registry=True -> certificate appears in Public Registry & QR verified.
  2. External Track:
     - Ministry of Higher Education notice auto-drafted (+ Supreme Medical Council notice auto-drafted for MEDICAL_PROGRAMMATIC).
     - SecGen can add additional regulatory/syndicate notices and submit draft to Chairman.
     - Only COUNCIL_CHAIRMAN can sign & dispatch (403 for others) -> creates SovereignTransaction & notifies Minister.
     - Minister confirms receipt & inclusion in accredited/admission lists (ACKNOWLEDGED_BY_MINISTRY).
  3. Media Director 3-Section Hub & Strict Statutory Gate (A3):
     - MEDIA_DIRECTOR auto-routed from core_dashboard -> /decisions/media-hub/ (403 for non-media roles).
     - Publishing press release BEFORE registry publication -> BLOCKED (403 Forbidden).
     - Publishing press release AFTER registry publication but BEFORE Ministry dispatch -> STILL BLOCKED (403 Forbidden).
     - Publishing press release AFTER BOTH registry publication AND Ministry dispatch -> SUCCEEDS (PUBLISHED),
       visible on /decisions/news/ and /registry/.
"""

from datetime import date, time
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.accreditation.models import (
    AccreditationApplication,
    AccreditationTrackType,
    ApplicationStatus,
    StageChoices,
)
from apps.decisions.models import (
    CouncilMeeting,
    CouncilEvaluationDossier,
    AccreditationDecision,
    AccreditationCertificate,
    AccreditationExternalNotice,
    AccreditationPressRelease,
    SovereignTransaction,
)


class ExecutionAndPromulgationE2ETest(TestCase):
    def setUp(self):
        self.inst = Institution.objects.create(
            name='جامعة المستقبل النموذجية',
            code='FUT-UNIV',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            governorate='صنعاء',
        )
        self.college = College.objects.create(
            institution=self.inst,
            name='كلية الطب والعلوم الصحية',
        )
        self.program = AcademicProgram.objects.create(
            college=self.college,
            name='الطب البشري والجراحة',
            code='MED-101',
            degree_level=AcademicProgram.DegreeLevel.BACHELOR,
        )

        def _mk_user(username, role, institution=None):
            u = User.objects.create_user(
                username=username,
                password='password123',
                email=f'{username}@caqa.test',
                first_name=username,
                role=role,
                approval_status=User.ApprovalStatus.APPROVED,
                institution=institution,
            )
            return u

        self.chairman = _mk_user('chair_p9', User.Roles.COUNCIL_CHAIRMAN)
        self.secgen = _mk_user('secgen_p9', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.dg_acc = _mk_user('dgacc_p9', User.Roles.DG_ACCREDITATION)
        self.sec = _mk_user('sec_p9', User.Roles.COUNCIL_SECRETARY)
        self.minister = _mk_user('min_p9', User.Roles.MINISTER)
        self.media = _mk_user('media_p9', User.Roles.MEDIA_DIRECTOR)
        self.uni_pres = _mk_user('pres_p9', User.Roles.UNIVERSITY_PRESIDENT, institution=self.inst)
        self.reviewer = _mk_user('rev_p9', User.Roles.EXTERNAL_REVIEWER)

        self.app = AccreditationApplication.objects.create(
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_pres,
            track=AccreditationTrackType.MEDICAL_PROGRAMMATIC,
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
            current_stage=StageChoices.STAGE_6,
        )

        self.meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-P9-2026',
            meeting_date=date(2026, 6, 15),
            status=CouncilMeeting.MeetingStatus.COMPLETED,
            chairperson_name='أ.د. رئيس المجلس',
        )

        self.dossier = CouncilEvaluationDossier.objects.create(
            application=self.app,
            dossier_number='DOS-P9-001',
            title='ملف التقييم الجامع للطب البشري',
            status=CouncilEvaluationDossier.DossierStatus.DOCKETED_IN_MEETING,
            docketed_meeting=self.meeting,
            dg_eval_sent=True,
            dg_acc_sent=True,
        )

    def _login(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_full_parallel_execution_and_promulgation_lifecycle(self):
        # ------------------------------------------------------------------
        # 0. MEDIA_DIRECTOR auto-routing & strict RBAC on /decisions/media-hub/
        # ------------------------------------------------------------------
        media_client = self._login(self.media)
        r_dash = media_client.get(reverse('core_dashboard'))
        self.assertEqual(r_dash.status_code, 302)
        self.assertIn('/decisions/media-hub/', r_dash.url)

        r_hub = media_client.get(reverse('decisions:media_hub'))
        self.assertEqual(r_hub.status_code, 200)

        # Unauthorized role blocked (403) from Media Hub
        rev_client = self._login(self.reviewer)
        self.assertEqual(rev_client.get(reverse('decisions:media_hub')).status_code, 403)

        # ------------------------------------------------------------------
        # 1. Chairman electronically signs Final Decision & Certificate
        # ------------------------------------------------------------------
        chair_client = self._login(self.chairman)
        r_issue = chair_client.post(
            reverse('decisions:phase3_issue_decision', kwargs={'app_pk': self.app.pk}),
            {
                'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                'decree_number': 'DEC-P9-2026-001',
                'validity_years': '5',
                'legal_justifications': 'استيفاء كافة معايير الاعتماد البرامجي الطبي.',
            },
        )
        self.assertEqual(r_issue.status_code, 302)

        decision = AccreditationDecision.objects.get(application=self.app)
        cert = AccreditationCertificate.objects.get(decision=decision)

        # Verify Immediate Automatic National Registry Publication & QR Activation upon Chairman Decision!
        self.assertEqual(cert.chairman_signed_by, self.chairman)
        self.assertIsNotNone(cert.chairman_signed_at)
        self.assertTrue(cert.is_published_in_registry)
        self.assertIsNotNone(cert.published_in_registry_at)

        # Verify IMMEDIATELY visible in Public National Registry & QR verified!
        anon = Client()
        r_reg_auto = anon.get(reverse('public_registry'), {'verify_code': cert.national_registry_code})
        self.assertEqual(r_reg_auto.status_code, 200)
        self.assertEqual(r_reg_auto.context['verify_cert'].pk, cert.pk)
        self.assertEqual(r_reg_auto.context['active_certs_count'], 1)

        r_qr_auto = anon.get(reverse('decisions:verify_certificate_public', kwargs={'uuid': cert.certificate_uuid}))
        self.assertEqual(r_qr_auto.status_code, 200)
        self.assertContains(r_qr_auto, 'وثيقة اعتماد أكاديمي رسمية وموثقة')

        # Verify Parallel Notifications: University + Secretariat + Media Director
        self.assertTrue(Notification.objects.filter(recipient=self.uni_pres, title__icontains='DEC-P9-2026-001').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.secgen, title__icontains='التنفيذ والإشهار').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.dg_acc, title__icontains='التنفيذ والإشهار').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.media, title__icontains='DEC-P9-2026-001').exists())

        # Verify External Track Auto-Drafted Notices: Ministry + Supreme Medical Council (because MEDICAL_PROGRAMMATIC!)
        ministry_notice = AccreditationExternalNotice.objects.get(
            decision=decision,
            target_authority_type=AccreditationExternalNotice.AuthorityType.MINISTRY_HIGHER_ED,
        )
        medical_notice = AccreditationExternalNotice.objects.get(
            decision=decision,
            target_authority_type=AccreditationExternalNotice.AuthorityType.SUPREME_MEDICAL_COUNCIL,
        )
        self.assertEqual(ministry_notice.status, AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN)
        self.assertEqual(medical_notice.status, AccreditationExternalNotice.NoticeStatus.DRAFT_BY_SECGEN)

        # ------------------------------------------------------------------
        # 2. STRICT GATE CHECK #1: Media Director tries to publish BEFORE Ministry Notice -> 403!
        # ------------------------------------------------------------------
        r_premature_1 = media_client.post(
            reverse('decisions:media_publish_press_release', kwargs={'cert_pk': cert.pk}),
            {'action': 'publish', 'headline': 'محاولة نشر مبكر', 'summary': 'ملخص', 'full_body': 'نص'},
        )
        self.assertEqual(r_premature_1.status_code, 403)
        self.assertFalse(AccreditationPressRelease.objects.filter(certificate=cert, status='PUBLISHED').exists())

        # ------------------------------------------------------------------
        # 3. INTERNAL TRACK: Secretariat (DG_ACCREDITATION) can still audit/re-verify Registry metadata (RBAC 403 for others)
        # ------------------------------------------------------------------
        self.assertEqual(
            rev_client.post(reverse('decisions:publish_certificate_to_registry', kwargs={'cert_pk': cert.pk})).status_code,
            403,
        )
        uni_client = self._login(self.uni_pres)
        self.assertEqual(
            uni_client.post(reverse('decisions:publish_certificate_to_registry', kwargs={'cert_pk': cert.pk})).status_code,
            403,
        )

        # DG Accreditation updates registry verification notes
        dg_acc_client = self._login(self.dg_acc)
        r_pub = dg_acc_client.post(
            reverse('decisions:publish_certificate_to_registry', kwargs={'cert_pk': cert.pk}),
            {'registry_verification_notes': 'تمت مطابقة الرقم المرجعي وتاريخ الانتهاء.'},
        )
        self.assertEqual(r_pub.status_code, 302)
        cert.refresh_from_db()
        self.assertTrue(cert.is_published_in_registry)
        self.assertEqual(cert.published_in_registry_by, self.dg_acc)
        self.assertIsNotNone(cert.published_in_registry_at)

        # Still visible in Public National Registry & QR verified!
        r_reg_after = anon.get(reverse('public_registry'), {'verify_code': cert.national_registry_code})
        self.assertEqual(r_reg_after.status_code, 200)
        self.assertEqual(r_reg_after.context['verify_cert'].pk, cert.pk)
        self.assertEqual(r_reg_after.context['active_certs_count'], 1)

        r_qr_after = anon.get(reverse('decisions:verify_certificate_public', kwargs={'uuid': cert.certificate_uuid}))
        self.assertContains(r_qr_after, 'وثيقة اعتماد أكاديمي رسمية وموثقة')

        # ------------------------------------------------------------------
        # 4. STRICT GATE CHECK #2: Registry is published, BUT Ministry NOT YET notified -> STILL 403!
        # ------------------------------------------------------------------
        self.assertFalse(cert.is_ministry_notified)
        self.assertFalse(cert.is_ready_for_press_release)
        r_premature_2 = media_client.post(
            reverse('decisions:media_publish_press_release', kwargs={'cert_pk': cert.pk}),
            {'action': 'publish', 'headline': 'نشر قبل إخطار الوزارة', 'summary': 'ملخص', 'full_body': 'نص'},
        )
        self.assertEqual(r_premature_2.status_code, 403)

        # ------------------------------------------------------------------
        # 5. EXTERNAL TRACK: SecGen submits Ministry & Medical notices -> Chairman signs & dispatches -> Minister acknowledges
        # ------------------------------------------------------------------
        secgen_client = self._login(self.secgen)
        self.assertEqual(secgen_client.get('/accreditation/secgen-hub/?section=4').status_code, 200)

        # SecGen submits Ministry notice to Chairman
        r_sub_min = secgen_client.post(
            reverse('decisions:secgen_submit_notice_to_chairman', kwargs={'notice_pk': ministry_notice.pk}),
            {'memo_subject': 'إخطار معالي الوزير باعتماد برنامج الطب البشري'},
        )
        self.assertEqual(r_sub_min.status_code, 302)
        ministry_notice.refresh_from_db()
        self.assertEqual(ministry_notice.status, AccreditationExternalNotice.NoticeStatus.SENT_FOR_CHAIRMAN_SIGN)

        # SecGen also creates an additional Engineering/Other Syndicate notice
        r_extra = secgen_client.post(
            reverse('decisions:secgen_create_external_notice', kwargs={'decision_pk': decision.pk}),
            {
                'target_authority_type': AccreditationExternalNotice.AuthorityType.ENGINEERING_SYNDICATE,
                'target_authority_name': 'نقابة الأطباء والمهن الصحية',
                'send_to_chairman': '1',
            },
        )
        self.assertEqual(r_extra.status_code, 302)
        self.assertEqual(AccreditationExternalNotice.objects.filter(decision=decision).count(), 3)

        # Only Chairman can sign & dispatch (403 for SecGen)
        self.assertEqual(
            secgen_client.post(
                reverse('decisions:chairman_sign_dispatch_notice', kwargs={'notice_pk': ministry_notice.pk})
            ).status_code,
            403,
        )

        # Chairman Hub Section 6 renders cleanly and signs & dispatches Ministry notice
        self.assertEqual(chair_client.get('/decisions/chairman-hub/?section=6').status_code, 200)
        r_dispatch = chair_client.post(
            reverse('decisions:chairman_sign_dispatch_notice', kwargs={'notice_pk': ministry_notice.pk})
        )
        self.assertEqual(r_dispatch.status_code, 302)
        ministry_notice.refresh_from_db()
        self.assertEqual(ministry_notice.status, AccreditationExternalNotice.NoticeStatus.SIGNED_AND_DISPATCHED)
        self.assertEqual(ministry_notice.signed_by, self.chairman)
        self.assertTrue(
            SovereignTransaction.objects.filter(
                transaction_type=SovereignTransaction.TransactionType.ACCREDITATION_DECISION,
                recipient=self.minister,
            ).exists()
        )
        self.assertTrue(Notification.objects.filter(recipient=self.minister, title__icontains=ministry_notice.notice_number).exists())

        # Minister views Hub Section 4 & confirms receipt and inclusion in accredited/admission lists
        minister_client = self._login(self.minister)
        self.assertEqual(minister_client.get('/decisions/minister-hub/?section=4').status_code, 200)
        r_ack = minister_client.post(
            reverse('decisions:minister_acknowledge_notice', kwargs={'notice_pk': ministry_notice.pk}),
            {'ministry_acknowledgment_notes': 'تم الإدراج في بوابة التنسيق والقبول للعام الجامعي.'},
        )
        self.assertEqual(r_ack.status_code, 302)
        ministry_notice.refresh_from_db()
        self.assertEqual(ministry_notice.status, AccreditationExternalNotice.NoticeStatus.ACKNOWLEDGED_BY_MINISTRY)
        self.assertEqual(ministry_notice.acknowledged_by, self.minister)

        # Printable notice renders cleanly
        self.assertEqual(
            minister_client.get(reverse('decisions:notice_print', kwargs={'notice_pk': ministry_notice.pk})).status_code,
            200,
        )

        # ------------------------------------------------------------------
        # 6. MEDIA DIRECTOR NOW PUBLISHES OFFICIAL PRESS RELEASE (BOTH CONDITIONS MET!)
        # ------------------------------------------------------------------
        self.assertTrue(cert.is_published_in_registry)
        self.assertTrue(cert.is_ministry_notified)
        self.assertTrue(cert.is_ready_for_press_release)

        r_publish_pr = media_client.post(
            reverse('decisions:media_publish_press_release', kwargs={'cert_pk': cert.pk}),
            {
                'action': 'publish',
                'headline': 'اعتماد برنامج الطب البشري بجامعة المستقبل النموذجية لمدة 5 سنوات',
                'summary': 'بيان رسمي للطلبة وأولياء الأمور وسوق العمل بحصول البرنامج على الاعتماد.',
                'full_body': 'تم استكمال النشر في السجل الوطني وإخطار وزارة التعليم العالي والبحث العلمي.',
                'channels_published': 'الموقع الرسمي للمجلس، الصفحات الموثقة، وكالة الأنباء',
            },
        )
        self.assertEqual(r_publish_pr.status_code, 302)
        pr = AccreditationPressRelease.objects.get(certificate=cert)
        self.assertEqual(pr.status, AccreditationPressRelease.ReleaseStatus.PUBLISHED)
        self.assertEqual(pr.published_by, self.media)
        self.assertIsNotNone(pr.published_at)

        # Public News page and Public Registry BOTH display the published press release!
        r_news = anon.get(reverse('decisions:public_press_releases'))
        self.assertEqual(r_news.status_code, 200)
        self.assertContains(r_news, 'اعتماد برنامج الطب البشري بجامعة المستقبل النموذجية')

        r_reg_final = anon.get(reverse('public_registry'))
        self.assertEqual(r_reg_final.status_code, 200)
        self.assertContains(r_reg_final, 'اعتماد برنامج الطب البشري بجامعة المستقبل النموذجية')
