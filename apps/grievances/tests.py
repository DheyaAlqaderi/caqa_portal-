"""
Grievance petition drafts: the institution's Quality Dean prepares a draft,
only the University President may file it officially.
"""
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution
from apps.standards.models import StandardVersion, AccreditationTrackType
from apps.accreditation.models import AccreditationApplication, StageChoices, ApplicationStatus
from apps.decisions.models import CouncilMeeting, AccreditationDecision
from apps.grievances.models import GrievanceAppeal

TEMP_MEDIA = tempfile.mkdtemp()


def pdf(name='doc.pdf'):
    return SimpleUploadedFile(name, b'%PDF-1.4 test', content_type='application/pdf')


@override_settings(
    MEDIA_ROOT=TEMP_MEDIA,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class GrievanceDraftWorkflowTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.client = Client()
        self.inst_a = Institution.objects.create(
            name="جامعة صنعاء", code="UNIV-SNA",
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
        )
        self.inst_b = Institution.objects.create(
            name="جامعة تعز", code="UNIV-TAIZ",
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
        )

        def make_user(username, role, institution=None):
            return User.objects.create_user(
                username=username, password="password123", role=role,
                institution=institution, approval_status=User.ApprovalStatus.APPROVED,
            )

        self.officer_a = make_user("officer_a", User.Roles.INSTITUTION_OFFICER, self.inst_a)
        self.officer_b = make_user("officer_b", User.Roles.INSTITUTION_OFFICER, self.inst_b)
        self.president_a = make_user("president_a", User.Roles.UNIVERSITY_PRESIDENT, self.inst_a)
        self.legal = make_user("legal_dir", User.Roles.LEGAL_DIRECTOR)

        std = StandardVersion.objects.create(
            title="المعايير المؤسسية الوطنية",
            track=AccreditationTrackType.INSTITUTIONAL, version_number="1.0",
        )
        meeting = CouncilMeeting.objects.create(
            meeting_number="COUNCIL-2026-M09", meeting_date=timezone.now().date(),
            chairperson_name="أ.د. رئيس المجلس", meeting_agenda="جلسة", minutes_summary="محضر",
        )
        app = AccreditationApplication.objects.create(
            application_number="APP-ACCRED-SNA-901", institution=self.inst_a,
            track=AccreditationTrackType.INSTITUTIONAL, standard_version=std,
            applicant_user=self.officer_a, current_stage=StageChoices.STAGE_7,
            status=ApplicationStatus.CONDITIONAL_ACCREDITATION,
        )
        today = timezone.now().date()
        self.decision = AccreditationDecision.objects.create(
            application=app, meeting=meeting,
            decision_type=AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
            decision_date=today, decree_number="قرار مجلس الاعتماد رقم (901) لسنة 2026",
            validity_years=2, start_date=today, expiry_date=today.replace(year=today.year + 2),
            legal_justifications="اعتماد مشروط",
        )

    # ── helpers ──────────────────────────────────────────────────────────────
    def _officer_creates_draft(self, with_docs=True):
        self.client.force_login(self.officer_a)
        data = {
            'action': 'save',
            'ground_category': GrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
            'petition_summary': 'أغفل فريق التقييم شواهد المعيار الثالث.',
        }
        if with_docs:
            data['petition_document'] = pdf('petition.pdf')
            data['fee_receipt_document'] = pdf('fee.pdf')
        resp = self.client.post(reverse('grievances:draft_create', args=[self.decision.pk]), data)
        self.assertEqual(resp.status_code, 302)
        return GrievanceAppeal.objects.get(decision=self.decision)

    # ── access ───────────────────────────────────────────────────────────────
    def test_officer_can_open_registry_and_sees_draft_action(self):
        self.client.force_login(self.officer_a)
        resp = self.client.get(reverse('grievances:list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('grievances:draft_create', args=[self.decision.pk]))
        self.assertContains(resp, reverse('grievances:submit', args=[self.decision.pk]))

    def test_officer_can_access_submit_form_directly(self):
        self.client.force_login(self.officer_a)
        resp = self.client.get(reverse('grievances:submit', args=[self.decision.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(GrievanceAppeal.objects.exists())

    def test_officer_cannot_reach_legal_review(self):
        draft = self._officer_creates_draft()
        resp = self.client.get(reverse('grievances:legal_review', args=[draft.pk]))
        self.assertEqual(resp.status_code, 403)

    # ── drafting ─────────────────────────────────────────────────────────────
    def test_officer_draft_is_private_and_notifies_president(self):
        draft = self._officer_creates_draft()
        self.assertEqual(draft.status, GrievanceAppeal.AppealStatus.DRAFT)
        self.assertTrue(draft.grievance_number.startswith('DRAFT-'))
        self.assertEqual(draft.prepared_by, self.officer_a)
        self.assertTrue(Notification.objects.filter(recipient=self.president_a, url__contains=str(draft.pk)).exists())

        # Hidden from the legal directorate until filed
        self.client.force_login(self.legal)
        self.assertNotContains(self.client.get(reverse('grievances:list')), draft.grievance_number)
        self.assertEqual(self.client.get(reverse('grievances:detail', args=[draft.pk])).status_code, 404)

    def test_other_institution_cannot_see_or_edit_draft(self):
        draft = self._officer_creates_draft()
        self.client.force_login(self.officer_b)
        self.assertEqual(self.client.get(reverse('grievances:detail', args=[draft.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('grievances:draft_edit', args=[draft.pk])).status_code, 404)

    def test_second_draft_on_same_decision_redirects_to_existing(self):
        draft = self._officer_creates_draft()
        resp = self.client.get(reverse('grievances:draft_create', args=[self.decision.pk]))
        self.assertRedirects(resp, reverse('grievances:draft_edit', args=[draft.pk]))

    # ── filing ───────────────────────────────────────────────────────────────
    def test_officer_can_submit_completed_draft(self):
        draft = self._officer_creates_draft()
        self.client.post(reverse('grievances:draft_submit', args=[draft.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.status, GrievanceAppeal.AppealStatus.SUBMITTED)

    def test_president_files_officer_draft(self):
        draft = self._officer_creates_draft()
        self.client.force_login(self.president_a)
        resp = self.client.post(reverse('grievances:draft_submit', args=[draft.pk]))
        self.assertRedirects(resp, reverse('grievances:detail', args=[draft.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.status, GrievanceAppeal.AppealStatus.SUBMITTED)
        self.assertTrue(draft.grievance_number.startswith('GRV-'))
        self.assertEqual(draft.submitted_by, self.president_a)
        self.assertEqual(draft.prepared_by, self.officer_a)
        self.assertTrue(draft.is_within_statutory_deadline)
        # Strict central broker: Legal is NOT notified until Secretariat forwards it
        self.assertFalse(Notification.objects.filter(recipient=self.legal).exists())

        # Now visible to the legal directorate, and locked for editing
        self.client.force_login(self.legal)
        self.assertEqual(self.client.get(reverse('grievances:detail', args=[draft.pk])).status_code, 200)
        self.client.force_login(self.officer_a)
        resp = self.client.get(reverse('grievances:draft_edit', args=[draft.pk]))
        self.assertRedirects(resp, reverse('grievances:detail', args=[draft.pk]))

    def test_president_cannot_file_incomplete_draft(self):
        draft = self._officer_creates_draft(with_docs=False)
        self.client.force_login(self.president_a)
        self.client.post(reverse('grievances:draft_submit', args=[draft.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.status, GrievanceAppeal.AppealStatus.DRAFT)

    def test_draft_can_be_discarded(self):
        draft = self._officer_creates_draft()
        resp = self.client.post(reverse('grievances:draft_discard', args=[draft.pk]))
        self.assertRedirects(resp, reverse('grievances:list'))
        self.assertFalse(GrievanceAppeal.objects.filter(pk=draft.pk).exists())
