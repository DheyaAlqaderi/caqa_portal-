"""
Automated Test Suite for Legal Director & Appeals 3-Section Hub (المرحلة الخامسة)
Verifies strict RBAC, all 3 sections rendering, portal auto-routing (/portal/legal/),
inline Legal Formal Admissibility Review for Grievances (Section 1 -> Secretariat Section 6),
Legal Opinions on Policies & Board Nominations (Section 2 -> Secretariat Section 7),
and Section 3 Legal Archive.
"""
from datetime import date
from django.test import TestCase, Client
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.accreditation.models import AccreditationApplication, SecretariatActionLog
from apps.decisions.models import (
    CouncilMeeting,
    AccreditationDecision,
    CouncilPolicy,
    BoardNomination,
)
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal, GrievanceLegalReview


class LegalDirectorHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة إب الأهلية',
            code='IBB-LEG-01',
            institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='إب',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الشريعة والقانون')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس القانون', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير البرامج القانونية',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.legal_dir = self._mk_user('legal_hub_dir', User.Roles.LEGAL_DIRECTOR)
        self.secretary = self._mk_user('sec_leg_peer', User.Roles.COUNCIL_SECRETARY)
        self.dg_fin = self._mk_user('dg_fin_leg_peer', User.Roles.DG_FINANCE_ADMIN)
        self.uni_pres = self._mk_user('uni_pres_leg_peer', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.uni_qo = self._mk_user('uni_qo_leg_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)
        self.chairman = self._mk_user('chair_leg_peer', User.Roles.COUNCIL_CHAIRMAN)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_legal_director_3_sections_rbac_grievance_review_and_opinions(self):
        # 1. Strict RBAC: Only LEGAL_DIRECTOR may enter Legal Director Hub
        for u in [self.secretary, self.dg_fin, self.uni_pres]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:legal_director_hub')).status_code, 403)

        # 2. Portal auto-routes LEGAL_DIRECTOR (/portal/legal/) & all 3 sections render HTTP 200
        self.client.force_login(self.legal_dir)
        self.assertEqual(self.client.get(reverse('portal:legal_dashboard')).status_code, 200)
        for sec in range(1, 4):
            r = self.client.get(f"{reverse('accreditation:legal_director_hub')}?section={sec}")
            self.assertEqual(r.status_code, 200)

        # 3. Section 1: Formal Admissibility Review on incoming Grievance -> notifies COUNCIL_SECRETARY
        app = AccreditationApplication.objects.create(
            application_number='CAQA-LEG-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
        )
        mtg = CouncilMeeting.objects.create(
            meeting_number='MTG-LEG-2026-01',
            meeting_date=date.today(),
            location='مقر المجلس',
        )
        dec = AccreditationDecision.objects.create(
            application=app,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.DENIED,
            decree_number='DEC-LEG-2026-1',
            decision_date=date.today(),
            legal_justifications='قرار رفض',
        )
        pdf = SimpleUploadedFile('p.pdf', b'%PDF-1.4 leg', content_type='application/pdf')
        grv = RegistryGrievanceAppeal.objects.create(
            grievance_number='GRV-LEG-2026-0001',
            institution=self.inst,
            decision=dec,
            submitted_by=self.uni_pres,
            ground_category=RegistryGrievanceAppeal.GroundCategory.PROCEDURAL_VIOLATION,
            petition_summary='مخالفة إجرائية في الفحص',
            petition_document=pdf,
            fee_receipt_document=pdf,
            status=RegistryGrievanceAppeal.AppealStatus.SUBMITTED,
        )

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:legal_hub_review_grievance', kwargs={'grievance_pk': grv.pk}),
            {
                'standing_verified': '1',
                'deadline_verified': '1',
                'documents_complete': '1',
                'admissibility_recommendation': GrievanceLegalReview.Recommendation.ACCEPT_FORMALLY,
                'legal_notes': 'العريضة مستوفية للشروط الشكلية والميعاد القانوني',
            },
        )
        self.assertRedirects(resp, '/accreditation/legal-hub/?section=1')
        grv.refresh_from_db()
        self.assertEqual(grv.status, RegistryGrievanceAppeal.AppealStatus.FORMALLY_ACCEPTED)
        self.assertIn(User.Roles.COUNCIL_SECRETARY, set(Notification.objects.values_list('recipient__role', flat=True)))

        # 4. Section 2: Legal Opinion on Policy & BoardNomination -> notifies COUNCIL_SECRETARY ONLY
        policy = CouncilPolicy.objects.create(
            title='لائحة الاعتماد المحدثة 2026',
            council_session_ref='جلسة 5/2026',
            summary='خلاصة اللائحة',
        )
        nom = BoardNomination.objects.create(
            nominee_name='أ.د. عبدالكريم الحداد',
            specialization='القانون الإداري',
            current_institution='جامعة إب',
            cv_summary='خبرات قانونية وأكاديمية',
        )

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:legal_hub_policy_opinion', kwargs={'policy_pk': policy.pk}),
            {'legal_verdict': 'COMPLIANT', 'legal_notes': 'مطابقة لقانون التعليم العالي'},
        )
        self.assertRedirects(resp, '/accreditation/legal-hub/?section=2')
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('accreditation:legal_hub_nomination_opinion', kwargs={'nomination_pk': nom.pk}),
            {'legal_verdict': 'COMPLIANT', 'legal_notes': 'مستوفي الشروط القانونية'},
        )
        self.assertRedirects(resp, '/accreditation/legal-hub/?section=2')
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_SECRETARY})

        # 5. Section 3 Archive displays completed legal reviews and opinions
        r3 = self.client.get(f"{reverse('accreditation:legal_director_hub')}?section=3")
        self.assertEqual(r3.status_code, 200)
        self.assertContains(r3, 'GRV-LEG-2026-0001')
        self.assertGreaterEqual(SecretariatActionLog.objects.filter(actor=self.legal_dir).count(), 3)
