"""Tests for System Admin Exclusive Global Deletion of Board Nominations, Policy Drafts & Draft Records."""
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AuditLog, Notification, User, UserDocument
from apps.decisions.models import (
    BoardNomination,
    CouncilAgendaItem,
    CouncilMeeting,
    CouncilPolicy,
    OfficialCircular,
    PolicyAcknowledgment,
)


class AdminExclusiveDraftAndNominationDeletionTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            username='sys_admin_del', email='admin_del@caqa.gov.ye', password='Password123!',
            role=User.Roles.ADMIN, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.it_dir = User.objects.create_user(
            username='it_dir_del', email='it_del@caqa.gov.ye', password='Password123!',
            role=User.Roles.IT_DIRECTOR, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.minister = User.objects.create_user(
            username='minister_del', email='min_del@mohe.gov.ye', password='Password123!',
            role=User.Roles.MINISTER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.pm = User.objects.create_user(
            username='pm_del', email='pm_del@gov.ye', password='Password123!',
            role=User.Roles.PRIME_MINISTER, approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='chair_del', email='chair_del@caqa.gov.ye', password='Password123!',
            role=User.Roles.COUNCIL_CHAIRMAN, approval_status=User.ApprovalStatus.APPROVED,
        )

        self.nom = BoardNomination.objects.create(
            nominee_name='أ.د. مرشح اختباري للحذف',
            academic_rank='أستاذ دكتور',
            current_institution='جامعة صنعاء',
            specialization='جودة التعليم',
            proposed_position=BoardNomination.ProposedPosition.BOARD_MEMBER_EXPERT,
            status=BoardNomination.NominationStatus.SUBMITTED_TO_PM,
            nomination_letter_ref='NOM-TEST-999',
            nomination_date=timezone.localdate(),
            created_by=self.minister,
        )
        self.policy = CouncilPolicy.objects.create(
            title='مسودة لائحة اختبارية للحذف الشامل',
            policy_type=CouncilPolicy.PolicyType.choices[0][0],
            reference_code='POL-DEL-888',
            summary='ملخص تجريبي',
            status=CouncilPolicy.RatificationStatus.DRAFT,
            proposed_by=self.chairman,
        )
        self.draft_meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-DRAFT-DEL-1',
            meeting_date=timezone.localdate(),
            status=CouncilMeeting.MeetingStatus.DRAFT,
            chairperson_name='رئيس المجلس',
        )
        self.completed_meeting = CouncilMeeting.objects.create(
            meeting_number='MTG-DONE-LOCKED',
            meeting_date=timezone.localdate(),
            status=CouncilMeeting.MeetingStatus.COMPLETED,
            chairperson_name='رئيس المجلس',
        )
        self.circular = OfficialCircular.objects.create(
            circular_number='CIR-DEL-777',
            title='تعميم تجريبي للحذف',
            body='نص تجريبي',
            issued_by=self.chairman,
        )

    def test_all_non_admin_roles_strictly_blocked_403(self):
        hub_url = reverse('decisions:admin_drafts_nominations_hub')
        nom_del_url = reverse('decisions:admin_delete_nomination', args=[self.nom.pk])
        pol_del_url = reverse('decisions:admin_delete_policy', args=[self.policy.pk])
        cir_del_url = reverse('decisions:admin_delete_draft_record', args=['circular', self.circular.pk])

        for actor in [self.it_dir, self.minister, self.pm, self.chairman]:
            self.client.force_login(actor)
            self.assertEqual(self.client.get(hub_url).status_code, 403, f"{actor.role} must be blocked from hub")
            self.assertEqual(self.client.post(nom_del_url).status_code, 403, f"{actor.role} must be blocked from deleting nomination")
            self.assertEqual(self.client.post(pol_del_url).status_code, 403, f"{actor.role} must be blocked from deleting policy")
            self.assertEqual(self.client.post(cir_del_url).status_code, 403, f"{actor.role} must be blocked from deleting circular")

        # All records must still exist untouched!
        self.assertTrue(BoardNomination.objects.filter(pk=self.nom.pk).exists())
        self.assertTrue(CouncilPolicy.objects.filter(pk=self.policy.pk).exists())
        self.assertTrue(OfficialCircular.objects.filter(pk=self.circular.pk).exists())

    def test_admin_deletes_nomination_globally_across_all_stakeholders(self):
        # Create stakeholder notifications and library copy
        Notification.objects.create(
            recipient=self.pm,
            title='ترشيح جديد: أ.د. مرشح اختباري للحذف',
            message='مرجع الترشيح NOM-TEST-999 بانتظار الاعتماد',
            url='/decisions/minister/nominations/',
        )
        UserDocument.objects.create(
            owner=self.minister,
            title='مذكرة ترشيح NOM-TEST-999 - أ.د. مرشح اختباري للحذف',
            doc_type='NOMINATION',
        )

        self.client.force_login(self.admin)
        hub = self.client.get(reverse('decisions:admin_drafts_nominations_hub'))
        self.assertEqual(hub.status_code, 200)
        self.assertContains(hub, self.nom.nominee_name)

        resp = self.client.post(reverse('decisions:admin_delete_nomination', args=[self.nom.pk]))
        self.assertEqual(resp.status_code, 302)

        # Gone everywhere!
        self.assertFalse(BoardNomination.objects.filter(pk=self.nom.pk).exists())
        self.assertFalse(Notification.objects.filter(message__icontains='NOM-TEST-999').exists())
        self.assertFalse(UserDocument.objects.filter(title__icontains='NOM-TEST-999').exists())
        self.assertTrue(AuditLog.objects.filter(user=self.admin, action='ADMIN_DELETED_BOARD_NOMINATION').exists())

        # Verify disappeared from Minister & PM views in an independent session!
        minister_client = Client()
        minister_client.force_login(self.minister)
        r_min = minister_client.get(reverse('decisions:minister_nominations_list'))
        self.assertEqual(r_min.status_code, 200)
        self.assertNotContains(r_min, 'أ.د. مرشح اختباري للحذف')

    def test_admin_deletes_policy_draft_and_other_drafts_globally(self):
        CouncilAgendaItem.objects.create(
            meeting=self.draft_meeting,
            item_number='1',
            title=self.policy.title,
            policy=self.policy,
        )
        PolicyAcknowledgment.objects.create(policy=self.policy, user=self.chairman)
        Notification.objects.create(
            recipient=self.minister,
            title=f'مسودة لائحة: {self.policy.title}',
            message='مرجع POL-DEL-888',
        )

        self.client.force_login(self.admin)
        r_pol = self.client.post(reverse('decisions:admin_delete_policy', args=[self.policy.pk]))
        self.assertEqual(r_pol.status_code, 302)

        self.assertFalse(CouncilPolicy.objects.filter(pk=self.policy.pk).exists())
        self.assertFalse(CouncilAgendaItem.objects.filter(title=self.policy.title).exists())
        self.assertFalse(PolicyAcknowledgment.objects.filter(policy_id=self.policy.pk).exists())
        self.assertFalse(Notification.objects.filter(message__icontains='POL-DEL-888').exists())
        self.assertTrue(AuditLog.objects.filter(user=self.admin, action='ADMIN_DELETED_COUNCIL_POLICY').exists())

        # Delete draft meeting & circular
        r_mtg = self.client.post(reverse('decisions:admin_delete_draft_record', args=['meeting_draft', self.draft_meeting.pk]))
        self.assertEqual(r_mtg.status_code, 302)
        self.assertFalse(CouncilMeeting.objects.filter(pk=self.draft_meeting.pk).exists())

        r_cir = self.client.post(reverse('decisions:admin_delete_draft_record', args=['circular', self.circular.pk]))
        self.assertEqual(r_cir.status_code, 302)
        self.assertFalse(OfficialCircular.objects.filter(pk=self.circular.pk).exists())

        # Completed meeting MUST NOT be deletable via meeting_draft endpoint (404)
        r_done = self.client.post(reverse('decisions:admin_delete_draft_record', args=['meeting_draft', self.completed_meeting.pk]))
        self.assertEqual(r_done.status_code, 404)
        self.assertTrue(CouncilMeeting.objects.filter(pk=self.completed_meeting.pk).exists())
