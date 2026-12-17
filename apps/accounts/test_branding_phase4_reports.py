"""
Phase 4 End-to-End Integration Tests:
Verifies that official logos (CAQA Council, MOHE, University, College) and personal electronic
signatures & official stamps (from User Profile) render automatically across official reports & certificates,
and immediately update when a user changes their signature/stamp or an entity changes its logo!
"""
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.branding_service import (
    compute_signature_stamp_hash,
    generate_logo_svg_file,
    generate_signature_svg_file,
    generate_stamp_svg_file,
)
from apps.accounts.models import SystemConfiguration, User
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationDecision,
    CouncilMeeting,
    CouncilMeetingMinutes,
)
from apps.institutions.models import AcademicProgram, College, HigherEducationLicense, Institution
from apps.standards.models import AccreditationTrackType


class Phase4ReportsLogosAndSignaturesE2ETests(TestCase):
    def setUp(self):
        self.client = Client()
        # 1. Configure Sovereign Logos (Council + MOHE)
        self.cfg = SystemConfiguration.get_solo()
        self.cfg.council_logo.save('c_logo.svg', generate_logo_svg_file('SOVEREIGN_CREST', 'مجلس الاعتماد'), save=False)
        self.cfg.mohe_logo.save('m_logo.svg', generate_logo_svg_file('CIRCULAR_SEAL', 'وزارة التعليم العالي'), save=False)
        self.cfg.save()

        # 2. Configure University + College with BOTH logos!
        self.uni = Institution.objects.create(
            name='جامعة صنعاء للتقارير',
            code='SU-RPT-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='صنعاء',
            official_email='rpt@su.edu.ye',
            official_phone='772222222',
            president_name='أ.د. القاسم عباس',
        )
        self.uni.logo.save('uni_logo.svg', generate_logo_svg_file('SHIELD_ACADEMIC', self.uni.name), save=True)

        self.col = College.objects.create(institution=self.uni, name='كلية الطب والعلوم الصحية')
        self.col.logo.save('col_logo.svg', generate_logo_svg_file('MEDICAL_EMBLEM', self.col.name), save=True)
        # Second college so is_single_college is False (MULTI_COLLEGE)
        College.objects.create(institution=self.uni, name='كلية الهندسة')

        self.prog = AcademicProgram.objects.create(
            college=self.col,
            name='بكالوريوس الطب والجراحة',
            code='MED-01',
        )

        # 3. Create Role Users & give each a verified personal signature + official stamp!
        def _make_signed_user(username, role, full_name, inst=None, col=None):
            parts = full_name.split(' ', 1)
            u = User.objects.create_user(
                username=username,
                email=f'{username}@caqa.local',
                password='Password123!',
                first_name=parts[0],
                last_name=parts[1] if len(parts) > 1 else '',
                role=role,
                institution=inst,
                college=col,
                approval_status=User.ApprovalStatus.APPROVED,
            )
            u.signature_image.save(f'sig_{username}.svg', generate_signature_svg_file('CALLIGRAPHY_FLOURISH', full_name), save=False)
            u.stamp_image.save(f'stamp_{username}.svg', generate_stamp_svg_file('CIRCULAR_DOUBLE', inst.name if inst else 'المجلس', u.get_role_display(), full_name), save=False)
            u.signature_hash = compute_signature_stamp_hash(u, username.encode(), b'stamp')
            u.signature_updated_at = timezone.now()
            u.save()
            return u

        self.qo = _make_signed_user('qo_rpt', User.Roles.COLLEGE_QUALITY_OFFICER, 'د. وفاء الخرساني', self.uni, self.col)
        self.dean = _make_signed_user('dean_rpt', User.Roles.COLLEGE_DEAN, 'أ.د. محمد الشهاري', self.uni, self.col)
        self.president = _make_signed_user('pres_rpt', User.Roles.UNIVERSITY_PRESIDENT, 'أ.د. القاسم عباس', self.uni)
        self.chairman = _make_signed_user('chair_rpt', User.Roles.COUNCIL_CHAIRMAN, 'أ.د. أحمد الحبوبي')
        self.secgen = _make_signed_user('secgen_rpt', User.Roles.COUNCIL_SECRETARY_GENERAL, 'د. عبدالسلام الجوفي')
        self.minister = _make_signed_user('min_rpt', User.Roles.MINISTER, 'معالي وزير التعليم العالي')

        self.col.dean_user = self.dean
        self.col.quality_officer_user = self.qo
        self.col.save()

    def test_accreditation_application_report_shows_all_logos_and_live_signatures(self):
        app = AccreditationApplication.objects.create(
            application_number='CAQA-RPT-2026-01',
            institution=self.uni,
            college=self.col,
            program=self.prog,
            track=AccreditationTrackType.PROGRAMMATIC,
            status=ApplicationStatus.SUBMITTED,
            applicant_user=self.qo,
            dean_endorsed=True,
            dean_endorsed_by=self.dean,
            dean_endorsed_at=timezone.now(),
            president_endorsed=True,
            president_endorsed_by=self.president,
            president_endorsed_at=timezone.now(),
        )

        self.client.force_login(self.president)
        resp = self.client.get(reverse('accreditation:application_report', args=[app.pk]))
        self.assertEqual(resp.status_code, 200)

        # All 4 logos must render in the report header!
        self.assertContains(resp, self.cfg.council_logo_url)
        self.assertContains(resp, self.cfg.mohe_logo_url)
        self.assertContains(resp, self.uni.logo_url)
        self.assertContains(resp, self.col.logo_url)

        # All 3 university signers' personal signatures & stamps must render!
        for signer in [self.qo, self.dean, self.president]:
            self.assertContains(resp, signer.signature_url)
            self.assertContains(resp, signer.stamp_url)

        # Dean updates their signature in Profile -> reloading report immediately shows NEW signature URL!
        old_dean_sig = self.dean.signature_url
        self.client.force_login(self.dean)
        self.client.post(reverse('accounts:profile_save_signature'), {
            'sig_mode': 'PRESET',
            'preset_code': 'EXECUTIVE_SLANT',
            'sig_display_name': 'أ.د. محمد الشهاري (محدّث)',
            'sig_ink_color': '#0b5d3b',
        })
        self.dean.refresh_from_db()
        self.assertNotEqual(self.dean.signature_url, old_dean_sig)

        resp2 = self.client.get(reverse('accreditation:application_report', args=[app.pk]))
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp2, self.dean.signature_url)

    def test_higher_ed_license_certificate_shows_mohe_council_uni_college_logos_and_minister_sig(self):
        lic = HigherEducationLicense.objects.create(
            institution=self.uni,
            college=self.col,
            entity_type='COLLEGE',
            entity_name=self.col.name,
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
            license_number='MOHE-2026-SIG-777',
            issue_date=timezone.localdate(),
            issued_by=self.minister,
        )
        self.client.force_login(self.president)
        resp = self.client.get(reverse('institutions:license_certificate_print', args=[lic.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.cfg.mohe_logo_url)
        self.assertContains(resp, self.cfg.council_logo_url)
        self.assertContains(resp, self.uni.logo_url)
        self.assertContains(resp, self.col.logo_url)
        self.assertContains(resp, self.minister.signature_url)
        self.assertContains(resp, self.minister.stamp_url)

    def test_accreditation_certificate_and_meeting_minutes_show_logos_and_council_signatures(self):
        app = AccreditationApplication.objects.create(
            application_number='CAQA-CERT-2026-99',
            institution=self.uni,
            college=self.col,
            program=self.prog,
            track=AccreditationTrackType.PROGRAMMATIC,
            status=ApplicationStatus.FULL_ACCREDITATION,
            applicant_user=self.qo,
        )
        today = timezone.localdate()
        meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-2026-10',
            meeting_date=today,
            location='قاعة مجلس الاعتماد - صنعاء',
            chairperson_name=self.chairman.get_full_name(),
            secretary_user=self.secgen,
        )
        dec = AccreditationDecision.objects.create(
            meeting=meeting,
            application=app,
            decree_number='DEC-2026-99',
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            validity_years=5,
            decision_date=today,
            start_date=today,
            expiry_date=today + timedelta(days=365 * 5),
        )
        cert = AccreditationCertificate.objects.create(
            decision=dec,
            national_registry_code='NAT-YEM-2026-099',
            issue_date=today,
            is_published_in_registry=True,
            chairman_signed_by=self.chairman,
            chairman_signed_at=timezone.now(),
        )

        self.client.force_login(self.chairman)
        r_cert = self.client.get(reverse('decisions:certificate_detail', args=[cert.pk]))
        self.assertEqual(r_cert.status_code, 200)
        self.assertContains(r_cert, self.cfg.council_logo_url)
        self.assertContains(r_cert, self.cfg.mohe_logo_url)
        self.assertContains(r_cert, self.uni.logo_url)
        self.assertContains(r_cert, self.col.logo_url)
        self.assertContains(r_cert, self.chairman.signature_url)
        self.assertContains(r_cert, self.chairman.stamp_url)
        self.assertContains(r_cert, self.secgen.signature_url)
        self.assertContains(r_cert, self.secgen.stamp_url)

        # Council Meeting Minutes print view
        CouncilMeetingMinutes.objects.create(
            meeting=meeting,
            minutes_number='MIN-2026-10',
            prepared_by=self.secgen,
            approved_by=self.chairman,
            approved_at=timezone.now(),
        )
        r_min = self.client.get(reverse('decisions:meeting_minutes_print', args=[meeting.pk]))
        self.assertEqual(r_min.status_code, 200)
        self.assertContains(r_min, self.cfg.council_logo_url)
        self.assertContains(r_min, self.chairman.signature_url)
        self.assertContains(r_min, self.secgen.signature_url)

    def test_protected_media_serves_logos_signatures_and_stamps_with_proper_mime(self):
        # 1. University President & College Dean get 200 OK with exact image MIME types
        for actor in [self.president, self.dean, self.qo]:
            self.client.force_login(actor)
            for logo_url in [self.cfg.council_logo_url, self.cfg.mohe_logo_url, self.uni.logo_url, self.col.logo_url]:
                r = self.client.get(logo_url)
                self.assertEqual(r.status_code, 200, f"{actor.role} must be able to view logo {logo_url}")
                self.assertEqual(r.get('Content-Type'), 'image/svg+xml')
                r.close()

            r_sig = self.client.get(self.president.signature_url)
            self.assertEqual(r_sig.status_code, 200)
            self.assertEqual(r_sig.get('Content-Type'), 'image/svg+xml')
            r_sig.close()

            r_st = self.client.get(self.president.stamp_url)
            self.assertEqual(r_st.status_code, 200)
            self.assertEqual(r_st.get('Content-Type'), 'image/svg+xml')
            r_st.close()

        # 2. Anonymous visitor can view public institutional logos, but NOT private staff signatures!
        self.client.logout()
        r_pub_logo = self.client.get(self.uni.logo_url)
        self.assertEqual(r_pub_logo.status_code, 200)
        r_pub_logo.close()

        r_anon_sig = self.client.get(self.president.signature_url)
        self.assertEqual(r_anon_sig.status_code, 302)

