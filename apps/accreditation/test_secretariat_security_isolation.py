"""
Strict Security & RBAC Isolation Tests for the 9 General Secretariat Roles
==========================================================================
Verifies Phase 1 security hardening:
  1. Every one of the 9 Secretariat roles is strictly isolated from all other
     Secretariat hubs (403 Forbidden) and from Admin-only destruction routes
     (/decisions/admin/drafts-nominations/).
  2. Each role with a dedicated hub receives 200 OK on its own hub.
  3. Non-admin roles (Secretariat, External Reviewer, Council Chairman,
     Board Member, Vice Chairman) can NEVER escape their dedicated hubs by
     appending ?legacy=1 to /portal/secretariat/, /portal/reviewer/, or
     /portal/council/.
  4. ADMIN / superuser retains full administrative access across all hubs.
"""
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.operations.models import SupportTicket


class SecretariatSecurityIsolationTests(TestCase):
    HUB_BY_ROLE = {
        User.Roles.COUNCIL_SECRETARY_GENERAL: '/accreditation/secgen-hub/',
        User.Roles.COUNCIL_SECRETARY: '/accreditation/secretariat-hub/',
        User.Roles.DG_ACCREDITATION: '/accreditation/dg-accreditation-hub/',
        User.Roles.DG_EVALUATION: '/accreditation/dg-evaluation-hub/',
        User.Roles.DG_QUALITY: '/accreditation/dg-quality-hub/',
        User.Roles.DG_FINANCE_ADMIN: '/accreditation/dg-finance-hub/',
        User.Roles.LEGAL_DIRECTOR: '/accreditation/legal-hub/',
        User.Roles.MEDIA_DIRECTOR: '/decisions/media-hub/',
        User.Roles.IT_DIRECTOR: '/accounts/it-director-hub/',
    }

    ALL_9_SECRETARIAT_ROLES = [
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.DG_ACCREDITATION,
        User.Roles.DG_EVALUATION,
        User.Roles.DG_QUALITY,
        User.Roles.DG_FINANCE_ADMIN,
        User.Roles.LEGAL_DIRECTOR,
        User.Roles.MEDIA_DIRECTOR,
        User.Roles.IT_DIRECTOR,
    ]

    ADMIN_ONLY_ROUTE = '/decisions/admin/drafts-nominations/'

    def setUp(self):
        self.pwd = 'TestPass1234!'
        self.users = {}

        for idx, role in enumerate(self.ALL_9_SECRETARIAT_ROLES, start=1):
            self.users[role] = User.objects.create_user(
                username=f'sec_iso_{idx}_{role.lower()}',
                password=self.pwd,
                role=role,
                is_staff=True,
                is_superuser=False,
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            )

        self.admin_user = User.objects.create_superuser(
            username='sec_iso_superadmin',
            password=self.pwd,
            email='admin@caqa.test',
            role=User.Roles.ADMIN,
            approval_status=User.ApprovalStatus.APPROVED,
        )

        self.reviewer = User.objects.create_user(
            username='sec_iso_reviewer',
            password=self.pwd,
            role=User.Roles.EXTERNAL_REVIEWER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.chairman = User.objects.create_user(
            username='sec_iso_chairman',
            password=self.pwd,
            role=User.Roles.COUNCIL_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.board_member = User.objects.create_user(
            username='sec_iso_board',
            password=self.pwd,
            role=User.Roles.BOARD_MEMBER,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
        self.vice_chairman = User.objects.create_user(
            username='sec_iso_vice',
            password=self.pwd,
            role=User.Roles.COUNCIL_VICE_CHAIRMAN,
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )

    def test_strict_cross_hub_isolation_for_all_9_secretariat_roles(self):
        """Each of the 9 Secretariat roles can ONLY open its own hub and gets 403 on all others."""
        for role in self.ALL_9_SECRETARIAT_ROLES:
            user = self.users[role]
            self.assertFalse(
                user.is_superuser,
                f'Secretariat role {role} must NEVER hold is_superuser=True',
            )
            client = Client()
            client.force_login(user)

            own_hub = self.HUB_BY_ROLE.get(role)
            for target_role, target_url in self.HUB_BY_ROLE.items():
                resp = client.get(target_url)
                if target_url == own_hub:
                    self.assertEqual(
                        resp.status_code,
                        200,
                        f'Role {role} should receive 200 on its own hub {target_url}, got {resp.status_code}',
                    )
                else:
                    self.assertEqual(
                        resp.status_code,
                        403,
                        f'RBAC BREACH: Role {role} accessed {target_role} hub ({target_url}) with HTTP {resp.status_code}',
                    )

            # None of the 9 Secretariat roles may access Admin-only deletion console
            admin_resp = client.get(self.ADMIN_ONLY_ROUTE)
            self.assertEqual(
                admin_resp.status_code,
                403,
                f'RBAC BREACH: Role {role} accessed admin route {self.ADMIN_ONLY_ROUTE} with HTTP {admin_resp.status_code}',
            )

    def test_legacy_query_param_cannot_bypass_secretariat_hubs(self):
        """Appending ?legacy=1 to /portal/secretariat/ must NOT leak legacy secretariat_dashboard.html."""
        secretariat_portal_roles = [
            User.Roles.COUNCIL_SECRETARY,
            User.Roles.DG_ACCREDITATION,
            User.Roles.DG_EVALUATION,
            User.Roles.COUNCIL_SECRETARY_GENERAL,
        ]
        for role in secretariat_portal_roles:
            client = Client()
            client.force_login(self.users[role])
            resp = client.get('/portal/secretariat/?legacy=1')
            self.assertEqual(
                resp.status_code,
                200,
                f'Role {role} on /portal/secretariat/?legacy=1 returned {resp.status_code}',
            )
            template_names = [t.name for t in resp.templates if t.name]
            self.assertNotIn(
                'dashboard/roles/secretariat_dashboard.html',
                template_names,
                f'LEGACY BYPASS BREACH: Role {role} escaped dedicated hub via ?legacy=1',
            )

    def test_legacy_query_param_cannot_bypass_reviewer_or_council_hubs(self):
        """Appending ?legacy=1 to /portal/reviewer/ or /portal/council/ must NOT leak legacy dashboards."""
        # External Reviewer
        c_rev = Client()
        c_rev.force_login(self.reviewer)
        r_rev = c_rev.get('/portal/reviewer/?legacy=1')
        self.assertEqual(r_rev.status_code, 200)
        self.assertNotIn(
            'dashboard/roles/reviewer_dashboard.html',
            [t.name for t in r_rev.templates if t.name],
            'LEGACY BYPASS BREACH: EXTERNAL_REVIEWER escaped reviewer hub via ?legacy=1',
        )

        # Council Chairman, Board Member, Vice Chairman
        for council_user in [self.chairman, self.board_member, self.vice_chairman]:
            c_board = Client()
            c_board.force_login(council_user)
            r_board = c_board.get('/portal/council/?legacy=1')
            self.assertEqual(r_board.status_code, 200)
            self.assertNotIn(
                'dashboard/roles/council_dashboard.html',
                [t.name for t in r_board.templates if t.name],
                f'LEGACY BYPASS BREACH: {council_user.role} escaped council hub via ?legacy=1',
            )

    def test_superuser_admin_retains_full_access(self):
        """System ADMIN superuser can still inspect all Secretariat hubs and admin routes."""
        client = Client()
        client.force_login(self.admin_user)
        for target_url in self.HUB_BY_ROLE.values():
            resp = client.get(target_url)
            self.assertEqual(
                resp.status_code,
                200,
                f'Admin should access {target_url}, got {resp.status_code}',
            )
        admin_resp = client.get(self.ADMIN_ONLY_ROUTE)
        self.assertEqual(admin_resp.status_code, 200)

    def test_it_director_hub_all_5_sections_routing_logos_and_ticket_response(self):
        """Phase 2: IT_DIRECTOR auto-routes to its 5-section hub, accesses Council logos, and resolves tech tickets."""
        it_user = self.users[User.Roles.IT_DIRECTOR]
        c_it = Client()
        c_it.force_login(it_user)

        # 1. Core dashboard auto-redirects IT_DIRECTOR to /accounts/it-director-hub/
        root_resp = c_it.get('/')
        self.assertEqual(root_resp.status_code, 302)
        self.assertEqual(root_resp.url, '/accounts/it-director-hub/')

        # 2. All 5 sections render 200 OK cleanly
        for sec in range(1, 6):
            r = c_it.get(f'/accounts/it-director-hub/?section={sec}')
            self.assertEqual(r.status_code, 200, f'IT Director hub section {sec} failed with {r.status_code}')

        # 3. Council Branding Logos Hub is accessible (200 OK)
        logo_resp = c_it.get('/accounts/branding/logos/')
        self.assertEqual(logo_resp.status_code, 200)

        # 4. Technical Support Ticket handling (POST allowed for IT_DIRECTOR, 403 for other Secretariat roles)
        ticket = SupportTicket.objects.create(
            user=self.reviewer,
            ticket_number='TKT-IT-TEST-001',
            category=SupportTicket.TicketCategory.TECHNICAL,
            subject='مشكلة تقنية في رفع المرفقات',
            message='نواجه بطئاً عند رفع ملفات التقييم.',
        )
        c_other = Client()
        c_other.force_login(self.users[User.Roles.MEDIA_DIRECTOR])
        forb = c_other.post(
            f'/accounts/it-director-hub/ticket/{ticket.pk}/respond/',
            {'response_notes': 'محاولة غير مصرح بها', 'new_status': 'RESOLVED'},
        )
        self.assertEqual(forb.status_code, 403)

        ok = c_it.post(
            f'/accounts/it-director-hub/ticket/{ticket.pk}/respond/',
            {'response_notes': 'تم رفع حد المرفقات ومعالجة الخلل بنجاح.', 'new_status': 'RESOLVED'},
        )
        self.assertEqual(ok.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, SupportTicket.TicketStatus.RESOLVED)
        self.assertEqual(ticket.responded_by, it_user)
        self.assertIn('تم رفع حد المرفقات', ticket.response_notes)

    def test_phase3_all_5_core_secretariat_hubs_sections_render_cleanly(self):
        """Phase 3: Verify Secretariat (1..10), SecGen (1..4), DG Acc (1..4), DG Eval (1..5), DG Finance (1..4)."""
        role_sections = [
            (User.Roles.COUNCIL_SECRETARY, '/accreditation/secretariat-hub/', 10),
            (User.Roles.COUNCIL_SECRETARY_GENERAL, '/accreditation/secgen-hub/', 4),
            (User.Roles.DG_ACCREDITATION, '/accreditation/dg-accreditation-hub/', 4),
            (User.Roles.DG_EVALUATION, '/accreditation/dg-evaluation-hub/', 5),
            (User.Roles.DG_FINANCE_ADMIN, '/accreditation/dg-finance-hub/', 4),
        ]
        for role, base_url, max_sec in role_sections:
            client = Client()
            client.force_login(self.users[role])
            for sec in range(1, max_sec + 1):
                resp = client.get(f'{base_url}?section={sec}')
                self.assertEqual(
                    resp.status_code,
                    200,
                    f'Phase 3 regression: {role} {base_url}?section={sec} returned {resp.status_code}',
                )
        # Verify Section 10 renders Opening & Improvement content for COUNCIL_SECRETARY
        c_sec = Client()
        c_sec.force_login(self.users[User.Roles.COUNCIL_SECRETARY])
        r10 = c_sec.get('/accreditation/secretariat-hub/?section=10')
        self.assertContains(r10, 'القسم العاشر')
        self.assertContains(r10, 'طلبات افتتاح')
        self.assertContains(r10, 'دورات التحسين المستمر')

    def test_phase4_legal_quality_media_hubs_all_sections_render_cleanly(self):
        """Phase 4: Verify LEGAL_DIRECTOR (1..4), DG_QUALITY (1..5), MEDIA_DIRECTOR (1..4) and new panels."""
        phase4_plan = [
            (User.Roles.LEGAL_DIRECTOR, '/accreditation/legal-hub/', 4),
            (User.Roles.DG_QUALITY, '/accreditation/dg-quality-hub/', 5),
            (User.Roles.MEDIA_DIRECTOR, '/decisions/media-hub/', 4),
        ]
        for role, base_url, max_sec in phase4_plan:
            client = Client()
            client.force_login(self.users[role])
            for sec in range(1, max_sec + 1):
                resp = client.get(f'{base_url}?section={sec}')
                self.assertEqual(
                    resp.status_code,
                    200,
                    f'Phase 4 regression: {role} {base_url}?section={sec} returned {resp.status_code}',
                )

        # Verify LEGAL_DIRECTOR Section 2 & Section 4
        c_leg = Client()
        c_leg.force_login(self.users[User.Roles.LEGAL_DIRECTOR])
        self.assertContains(c_leg.get('/accreditation/legal-hub/?section=2'), 'إصدارات المعايير الوطنية قيد المراجعة القانونية')
        self.assertContains(c_leg.get('/accreditation/legal-hub/?section=4'), 'الضمان البنكي')

        # Verify DG_QUALITY Section 3 shows unified standards & opening readiness
        c_q = Client()
        c_q.force_login(self.users[User.Roles.DG_QUALITY])
        rq3 = c_q.get('/accreditation/dg-quality-hub/?section=3')
        self.assertContains(rq3, 'معايير ومؤشرات جاهزية افتتاح')
        self.assertContains(rq3, 'توازن الأوزان')

        # Verify MEDIA_DIRECTOR Section 4 shows final licenses, warnings, and Council branding
        c_m = Client()
        c_m.force_login(self.users[User.Roles.MEDIA_DIRECTOR])
        rm4 = c_m.get('/decisions/media-hub/?section=4')
        self.assertContains(rm4, 'التراخيص الوزارية النهائية')
        self.assertContains(rm4, 'التنبيهات التحذيرية')
        self.assertContains(rm4, '/accounts/branding/logos/')



