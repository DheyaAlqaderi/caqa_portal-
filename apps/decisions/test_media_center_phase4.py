"""
Phase 4 Verification Suite — Global Slim Fixed Bottom News Ticker across All Dashboards:
1. Renders on every authenticated user page/dashboard with fixed 34px height, safe body padding,
   print-hidden class (d-print-none), stationary live Day+Clock, and per-item custom hex colors.
2. Respects is_active per item, global is_enabled toggle, and speed duration (SLOW/MEDIUM/FAST).
3. Does NOT render on unauthenticated/anonymous pages.
"""
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.decisions.models import NewsTickerItem, NewsTickerSettings


class MediaCenterPhase4BottomTickerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.media_dir = User.objects.create_user(
            username='media_dir_p4', password='TestPassword123!', role='MEDIA_DIRECTOR',
        )
        cls.uni_user = User.objects.create_user(
            username='uni_pres_p4', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
        )
        cls.chairman = User.objects.create_user(
            username='chair_p4', password='TestPassword123!', role='COUNCIL_CHAIRMAN',
        )

    def test_slim_fixed_ticker_renders_multicolor_items_and_clock_on_all_dashboards(self):
        cfg = NewsTickerSettings.get_solo()
        cfg.is_enabled = True
        cfg.speed = NewsTickerSettings.TickerSpeed.FAST
        cfg.background_color = '#0B1F3A'
        cfg.save()

        NewsTickerItem.objects.create(
            text='عاجل: اعتماد 4 برامج طبية وهندسية جديدة في الجامعات اليمنية',
            text_color='#FACC15',
            display_order=1,
            is_active=True,
            created_by=self.media_dir,
        )
        NewsTickerItem.objects.create(
            text='تحديث بوابة الاعتماد الأكاديمي الرقمي بالإصدار الجديد',
            text_color='#4ADE80',
            display_order=2,
            is_active=True,
            created_by=self.media_dir,
        )
        NewsTickerItem.objects.create(
            text='خبر متوقف لا يجب ظهوره في الشريط',
            text_color='#F87171',
            display_order=3,
            is_active=False,
            created_by=self.media_dir,
        )

        # Authenticated users across multiple dashboards & pages see the slim fixed ticker
        for actor, url in (
            (self.uni_user, '/'),
            (self.uni_user, '/decisions/news/posts/'),
            (self.uni_user, '/assistant/'),
            (self.media_dir, '/decisions/media-hub/?section=1'),
            (self.media_dir, '/decisions/media-hub/?section=6'),
            (self.chairman, '/decisions/chairman-hub/'),
        ):
            with self.subTest(role=actor.role, url=url):
                c = Client()
                c.force_login(actor)
                resp = c.get(url, follow=True)
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode('utf-8')
                self.assertIn('id="caqaBottomNewsTicker"', html)
                self.assertIn('height: 34px;', html)
                self.assertIn('position: fixed;', html)
                self.assertIn('padding-bottom: 38px', html)
                self.assertIn('d-print-none', html)
                self.assertIn('20s linear infinite', html)
                ticker_html = html.split('id="caqaBottomNewsTicker"', 1)[1]
                self.assertIn('id="caqaTickerClock"', ticker_html)
                self.assertIn('id="caqaTickerDayDate"', ticker_html)
                self.assertIn('عاجل: اعتماد 4 برامج طبية وهندسية جديدة', ticker_html)
                self.assertIn('color: #FACC15;', ticker_html)
                self.assertIn('color: #4ADE80;', ticker_html)
                self.assertNotIn('خبر متوقف لا يجب ظهوره في الشريط', ticker_html)

    def test_ticker_hidden_for_anonymous_and_when_disabled_globally(self):
        NewsTickerItem.objects.create(
            text='خبر نشط للاختبار',
            text_color='#FFFFFF',
            is_active=True,
            created_by=self.media_dir,
        )
        # Anonymous visitor does NOT see authenticated dashboard ticker
        anon = Client()
        r_anon = anon.get('/decisions/news/posts/')
        self.assertEqual(r_anon.status_code, 200)
        self.assertNotIn('id="caqaBottomNewsTicker"', r_anon.content.decode('utf-8'))

        # Disabled globally by Media Director -> disappears from authenticated dashboards
        cfg = NewsTickerSettings.get_solo()
        cfg.is_enabled = False
        cfg.save()

        c = Client()
        c.force_login(self.uni_user)
        r_off = c.get('/', follow=True)
        self.assertEqual(r_off.status_code, 200)
        self.assertNotIn('id="caqaBottomNewsTicker"', r_off.content.decode('utf-8'))
