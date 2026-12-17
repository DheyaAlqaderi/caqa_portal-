"""
Phase 3 Verification Suite — Tiered Certificates & Seals (HTML / SVG / PDF / QR) + Automatic National Registry Execution:
  1. All 4 tiers (GOLD / SILVER / BRONZE / GOOD) render distinct borders, badges, and engraved SVG seals
     in certificate_view.html, verify_public.html, and valid PDF bytes in certificate_pdf_export.
  2. Issuing a final accreditation decision in Phase 3 AUTOMATICALLY publishes the certificate
     into the Public National Registry & activates QR verification immediately (no manual hold).
  3. Public National Registry Institutions tab, Unified Verification Engine, and CSV export display the awarded tier.
"""
from datetime import date

from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType, ApplicationStatus
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    AccreditationTier,
    CouncilBallot,
    CouncilEvaluationDossier,
    CouncilMeeting,
)
from apps.institutions.models import Institution


class TieredCertificatesAndAutoRegistryPhase3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.chairman = User.objects.create_user(
            username='chair_tv3', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
            first_name='أ.د. رئيس', last_name='المجلس',
        )
        cls.bm1 = User.objects.create_user(
            username='bm1_tv3', password='TestPassword123!', role='BOARD_MEMBER',
        )
        cls.bm2 = User.objects.create_user(
            username='bm2_tv3', password='TestPassword123!', role='BOARD_MEMBER',
        )
        cls.inst = Institution.objects.create(
            name='جامعة النخبة الوطنية', code='UNI-TV3', governorate='صنعاء',
        )
        cls.applicant = User.objects.create_user(
            username='qo_tv3', password='TestPassword123!', role='INSTITUTION_OFFICER',
            institution=cls.inst,
        )

    def _c(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_all_four_tiered_certificates_seals_pdfs_and_qr_pages(self):
        meeting = CouncilMeeting.objects.create(
            meeting_number='MEET-TV3-ALL',
            meeting_date=date.today(),
            chairperson_name=self.chairman.get_full_name(),
            chairperson_user=self.chairman,
            status=CouncilMeeting.MeetingStatus.COMPLETED,
        )
        c_chair = self._c(self.chairman)
        anon = Client()

        cases = [
            (AccreditationTier.GOLD, 'اعتماد ذهبي', '#B8860B'),
            (AccreditationTier.SILVER, 'اعتماد فضي', '#64748B'),
            (AccreditationTier.BRONZE, 'اعتماد برونزي', '#9A5B1F'),
            (AccreditationTier.GOOD, 'مُعتمد — جيد', '#0B6848'),
        ]
        for idx, (tier_code, expected_ribbon, expected_hex) in enumerate(cases, start=1):
            with self.subTest(tier=tier_code):
                app = AccreditationApplication.objects.create(
                    institution=self.inst,
                    applicant_user=self.applicant,
                    track=AccreditationTrackType.INSTITUTIONAL,
                    application_number=f'CAQA-TV3-TIER-{idx}',
                    status=ApplicationStatus.FULL_ACCREDITATION,
                )
                dec = AccreditationDecision.objects.create(
                    meeting=meeting,
                    application=app,
                    decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
                    accreditation_tier=tier_code,
                    decree_number=f'DEC-TV3-TIER-{idx}',
                    decision_date=date.today(),
                    validity_years=5,
                    start_date=date.today(),
                    expiry_date=date(date.today().year + 5, date.today().month, min(28, date.today().day)),
                    legal_justifications='قرار اختباري للدرجات',
                )
                cert = AccreditationCertificate.objects.create(
                    decision=dec,
                    national_registry_code=f'CAQA-CERT-TV3-{idx:04d}',
                    issue_date=date.today(),
                    status=AccreditationCertificate.CertificateStatus.ACTIVE,
                    is_published_in_registry=True,
                )

                # 1. HTML Certificate + Engraved Tiered SVG Seal
                r_html = c_chair.get(reverse('decisions:certificate_detail', args=[cert.pk]))
                self.assertEqual(r_html.status_code, 200)
                html = r_html.content.decode('utf-8')
                self.assertIn(f'data-cert-tier="{tier_code}"', html)
                self.assertIn(f'data-seal-tier="{tier_code}"', html)
                self.assertIn(expected_ribbon, html)
                self.assertIn(expected_hex, html)

                # 2. A4 Landscape PDF Export (valid PDF header + non-empty bytes)
                r_pdf = c_chair.get(reverse('decisions:certificate_pdf_export', args=[cert.pk]))
                self.assertEqual(r_pdf.status_code, 200)
                self.assertEqual(r_pdf['Content-Type'], 'application/pdf')
                self.assertTrue(r_pdf.content.startswith(b'%PDF'))
                self.assertGreater(len(r_pdf.content), 2000)

                # 3. Public QR Verification Page with matching Tiered SVG Seal
                r_qr = anon.get(reverse('decisions:verify_certificate_public', args=[cert.certificate_uuid]))
                self.assertEqual(r_qr.status_code, 200)
                qr_html = r_qr.content.decode('utf-8')
                self.assertIn(f'data-seal-tier="{tier_code}"', qr_html)
                self.assertIn(expected_ribbon, qr_html)

    def test_chairman_decision_auto_executes_in_national_registry_with_gold_seal(self):
        app = AccreditationApplication.objects.create(
            institution=self.inst,
            applicant_user=self.applicant,
            track=AccreditationTrackType.INSTITUTIONAL,
            application_number='CAQA-TV3-AUTO-01',
            status=ApplicationStatus.IN_COUNCIL_REVIEW,
        )
        dossier = CouncilEvaluationDossier.objects.create(
            application=app,
            dossier_number='DOSS-TV3-AUTO-01',
            title='ملف اعتماد مؤسسي — جامعة النخبة',
            status=CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN,
            dg_eval_sent=True,
            dg_acc_sent=True,
        )

        c_chair = self._c(self.chairman)
        c_chair.post(reverse('decisions:phase3_meeting_create'), {
            'meeting_number': 'جلسة-تنفيذ-تلقائي-01',
            'meeting_date': str(date.today()),
            'quorum_required': '3',
            'dossier_ids': [str(dossier.pk)],
        })
        meeting = CouncilMeeting.objects.get(meeting_number='جلسة-تنفيذ-تلقائي-01')
        c_chair.post(reverse('decisions:phase3_invite_members', args=[meeting.pk]), {
            'member_ids': [str(self.bm1.pk), str(self.bm2.pk)],
        })
        for bm in (self.bm1, self.bm2):
            self._c(bm).post(reverse('decisions:phase3_accept_invite', args=[meeting.pk]))
        c_chair.post(reverse('decisions:phase3_start_session', args=[meeting.pk]))

        ballot = CouncilBallot.objects.get(meeting=meeting, application=app)
        for voter in (self.chairman, self.bm1, self.bm2):
            self._c(voter).post(reverse('decisions:phase3_cast_vote', args=[ballot.pk]), {
                'vote_choice': 'GOLD',
                'abstain_justification': 'أداء متميز يستحق الدرجة الذهبية',
            })
        c_chair.post(reverse('decisions:phase3_end_session', args=[meeting.pk]))

        # Chairman issues Final Decision (without explicitly sending tier -> auto-inherits winning GOLD!)
        r_issue = c_chair.post(reverse('decisions:phase3_issue_decision', args=[app.pk]), {
            'decision_type': AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            'decree_number': 'DEC-TV3-GOLD-AUTO',
            'validity_years': '5',
        })
        self.assertEqual(r_issue.status_code, 302)

        dec = AccreditationDecision.objects.get(application=app)
        cert = dec.certificate
        self.assertEqual(dec.accreditation_tier, AccreditationTier.GOLD)
        self.assertTrue(cert.is_published_in_registry)
        self.assertIsNotNone(cert.published_in_registry_at)

        # Immediately live in Public National Registry (Institutions + Verify + CSV) WITHOUT any manual step!
        anon = Client()
        r_inst = anon.get(reverse('public_registry'), {'tab': 'institutions', 'q': 'النخبة'})
        self.assertEqual(r_inst.status_code, 200)
        self.assertContains(r_inst, 'اعتماد ذهبي')
        self.assertContains(r_inst, cert.national_registry_code)

        r_ver = anon.get(reverse('public_registry'), {'verify_code': cert.national_registry_code})
        self.assertEqual(r_ver.status_code, 200)
        self.assertEqual(r_ver.context['verify_cert'].pk, cert.pk)
        self.assertContains(r_ver, 'اعتماد ذهبي')
        self.assertContains(r_ver, 'data-seal-tier="GOLD"')

        r_csv = anon.get(reverse('public_registry_export_csv'))
        self.assertEqual(r_csv.status_code, 200)
        csv_text = r_csv.content.decode('utf-8-sig')
        self.assertIn(cert.national_registry_code, csv_text)
        self.assertIn('اعتماد ذهبي', csv_text)
