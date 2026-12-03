"""
Automated Test Suite for Secretary General 4-Section Executive Hub (المرحلة السادسة)
Verifies strict RBAC, all 4 sections rendering, portal auto-routing (/portal/secretariat/),
inline Dossier Compilation & Dispatch to Council Chairman (Section 1 -> SENT_TO_CHAIRMAN),
Section 2 Policy/Nomination/Grievance elevation to Chairman, Section 3 Executive Oversight KPIs,
and Section 4 Council Decisions tracking.
"""
from datetime import date
from django.test import TestCase, Client
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import User, Notification
from apps.institutions.models import Institution, College, AcademicProgram
from apps.standards.models import AccreditationTrackType, StandardVersion
from apps.accreditation.models import AccreditationApplication, ApplicationStatus
from apps.decisions.models import (
    CouncilMeeting,
    AccreditationDecision,
    CouncilEvaluationDossier,
    CouncilPolicy,
    BoardNomination,
)
from apps.grievances.models import GrievanceAppeal as RegistryGrievanceAppeal


class SecretaryGeneralHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.inst = Institution.objects.create(
            name='جامعة ذمار الحكومية',
            code='DHAM-SG-01',
            institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY,
            structure_type=Institution.StructureType.MULTI_COLLEGE,
            governorate='ذمار',
        )
        self.college = College.objects.create(institution=self.inst, name='كلية الحاسوب وتقنية المعلومات')
        self.program = AcademicProgram.objects.create(
            college=self.college, name='بكالوريوس علوم حاسوب', degree_level='BACHELOR'
        )
        self.version = StandardVersion.objects.create(
            version_number='2026.1',
            title='معايير البرامج التقنية',
            track=AccreditationTrackType.PROGRAMMATIC,
            status=StandardVersion.VersionStatus.ACTIVE,
        )
        self.secgen = self._mk_user('sg_hub_user', User.Roles.COUNCIL_SECRETARY_GENERAL)
        self.secretary = self._mk_user('sec_sg_peer', User.Roles.COUNCIL_SECRETARY)
        self.dg_acc = self._mk_user('dg_acc_sg_peer', User.Roles.DG_ACCREDITATION)
        self.chairman = self._mk_user('chairman_sg_peer', User.Roles.COUNCIL_CHAIRMAN)
        self.uni_pres = self._mk_user('uni_pres_sg_peer', User.Roles.UNIVERSITY_PRESIDENT, inst=self.inst)
        self.uni_qo = self._mk_user('uni_qo_sg_peer', User.Roles.INSTITUTION_OFFICER, inst=self.inst)

    def _mk_user(self, username, role, inst=None):
        return User.objects.create_user(
            username=username,
            password='password123',
            role=role,
            institution=inst,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )

    def test_secgen_4_sections_rbac_compilation_elevation_and_oversight(self):
        # 1. Strict RBAC: Only COUNCIL_SECRETARY_GENERAL may enter SecGen Hub
        for u in [self.secretary, self.dg_acc, self.chairman, self.uni_pres]:
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('accreditation:secgen_hub')).status_code, 403)

        # 2. Portal auto-routes COUNCIL_SECRETARY_GENERAL & all 4 sections render HTTP 200
        self.client.force_login(self.secgen)
        self.assertEqual(self.client.get(reverse('portal:secretariat_dashboard')).status_code, 200)
        for sec in range(1, 5):
            r = self.client.get(f"{reverse('accreditation:secgen_hub')}?section={sec}")
            self.assertEqual(r.status_code, 200)

        # 3. Section 1: Compile Ready Dossier from Hub -> SENT_TO_CHAIRMAN + exclusive notification to COUNCIL_CHAIRMAN
        app = AccreditationApplication.objects.create(
            application_number='CAQA-SG-2026-01',
            track=AccreditationTrackType.PROGRAMMATIC,
            institution=self.inst,
            college=self.college,
            program=self.program,
            applicant_user=self.uni_qo,
            standard_version=self.version,
            status=ApplicationStatus.FINAL_REPORT_READY,
        )
        dossier = CouncilEvaluationDossier.objects.create(
            application=app,
            dossier_number='DOSSIER-SG-2026-01',
            title='ملف التقييم الجامع — جامعة ذمار',
            dg_acc_sent=True,
            dg_eval_sent=True,
            status=CouncilEvaluationDossier.DossierStatus.READY_FOR_COMPILATION,
        )

        Notification.objects.all().delete()
        resp = self.client.post(
            reverse('decisions:phase3_secgen_compile_dossier', kwargs={'app_pk': app.pk}),
            {
                'secgen_executive_memo': 'نوصي بإدراج الملف في جلسة المجلس القادمة',
                'financial_clearance_summary': 'تم الإخلاء المالي بالكامل',
                'from_hub': '1',
            },
        )
        self.assertRedirects(resp, '/accreditation/secgen-hub/?section=1')
        dossier.refresh_from_db()
        self.assertEqual(dossier.status, CouncilEvaluationDossier.DossierStatus.SENT_TO_CHAIRMAN)
        self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_CHAIRMAN})

        # 4. Section 2: Elevate Policy, Nomination & Grievance to Council Chairman
        policy = CouncilPolicy.objects.create(
            title='سياسة ضمان الجودة الوطنية 2026',
            council_session_ref='جلسة 8/2026',
            summary='خلاصة السياسة',
        )
        nom = BoardNomination.objects.create(
            nominee_name='أ.د. يحيى العريقي',
            specialization='هندسة الحاسوب',
            current_institution='جامعة ذمار',
            cv_summary='سيرة ذاتية متميزة',
        )
        mtg = CouncilMeeting.objects.create(
            meeting_number='MTG-SG-2026-01',
            meeting_date=date.today(),
            location='مقر المجلس',
        )
        dec = AccreditationDecision.objects.create(
            application=app,
            meeting=mtg,
            decision_type=AccreditationDecision.DecisionType.FULL_ACCREDITATION,
            decree_number='DEC-SG-2026-01',
            decision_date=date.today(),
            legal_justifications='قرار منح الاعتماد',
        )
        pdf = SimpleUploadedFile('sg.pdf', b'%PDF-1.4 sg', content_type='application/pdf')
        grv = RegistryGrievanceAppeal.objects.create(
            grievance_number='GRV-SG-2026-01',
            institution=self.inst,
            decision=dec,
            submitted_by=self.uni_pres,
            ground_category=RegistryGrievanceAppeal.GroundCategory.OMITTED_EVIDENCE,
            petition_summary='عريضة تظلم',
            petition_document=pdf,
            fee_receipt_document=pdf,
            status=RegistryGrievanceAppeal.AppealStatus.COMMITTEE_REPORT_SUBMITTED,
        )

        for url_name, kw in [
            ('accreditation:secgen_elevate_policy', {'policy_pk': policy.pk}),
            ('accreditation:secgen_elevate_nomination', {'nomination_pk': nom.pk}),
            ('accreditation:secgen_elevate_grievance', {'grievance_pk': grv.pk}),
        ]:
            Notification.objects.all().delete()
            resp = self.client.post(reverse(url_name, kwargs=kw), {'secgen_memo': 'مرفوع بمذكرة أمين عام المجلس'})
            self.assertRedirects(resp, '/accreditation/secgen-hub/?section=2')
            self.assertEqual(set(Notification.objects.values_list('recipient__role', flat=True)), {User.Roles.COUNCIL_CHAIRMAN})

        # 5. Section 3 Oversight & Section 4 Decisions render cleanly with real records
        r3 = self.client.get(f"{reverse('accreditation:secgen_hub')}?section=3")
        self.assertEqual(r3.status_code, 200)
        r4 = self.client.get(f"{reverse('accreditation:secgen_hub')}?section=4")
        self.assertEqual(r4.status_code, 200)
        self.assertContains(r4, 'DEC-SG-2026-01')
