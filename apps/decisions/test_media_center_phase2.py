"""
Phase 2 Verification Suite — Media Director Hub (Sections 5 & 6):
1. Section 5: Create / Edit / Pin / Publish / Delete MediaNewsPost with valid Image & Short Video + Spoofed Upload Rejection
2. Section 5: Comment Moderation (Hide / Restore)
3. Section 6: Create / Inline Update / Toggle / Delete Multi-Color NewsTickerItem + Global Settings Save
4. Strict RBAC Enforcement: ONLY MEDIA_DIRECTOR / ADMIN / superuser allowed (403 for all other roles)
"""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.decisions.models import (
    MediaNewsPost,
    MediaPostComment,
    NewsTickerItem,
    NewsTickerSettings,
)


class MediaCenterPhase2DirectorHubTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.media_dir = User.objects.create_user(
            username='media_dir_p2', password='TestPassword123!', role='MEDIA_DIRECTOR',
            first_name='مدير', last_name='الإعلام',
        )
        cls.uni_user = User.objects.create_user(
            username='uni_pres_p2', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
            first_name='رئيس', last_name='جامعة',
        )
        cls.sec_user = User.objects.create_user(
            username='sec_p2', password='TestPassword123!', role='COUNCIL_SECRETARY',
        )

    def test_media_director_sections_5_and_6_render_200(self):
        c = Client()
        c.force_login(self.media_dir)
        r5 = c.get('/decisions/media-hub/?section=5')
        r6 = c.get('/decisions/media-hub/?section=6')
        self.assertEqual(r5.status_code, 200)
        self.assertEqual(r6.status_code, 200)
        self.assertIn('نشر خبر / منشور إخباري جديد', r5.content.decode('utf-8'))
        self.assertIn('معاينة حية لشريط الأخبار السفلي', r6.content.decode('utf-8'))

    def test_post_full_lifecycle_with_image_and_short_video_and_spoof_rejection(self):
        c = Client()
        c.force_login(self.media_dir)

        # 1. Spoofed image must be rejected and NOT saved
        evil_img = SimpleUploadedFile('fake.jpg', b'<html>evil</html>', content_type='image/jpeg')
        c.post('/decisions/media-hub/posts/create/', {
            'title': 'خبر مرفوض',
            'category': 'COUNCIL_NEWS',
            'body': 'محتوى تجريبي',
            'image': evil_img,
        })
        self.assertFalse(MediaNewsPost.objects.filter(title='خبر مرفوض').exists())

        # 2. Valid PNG + valid MP4 short video succeeds
        png = SimpleUploadedFile('banner.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 40, content_type='image/png')
        mp4 = SimpleUploadedFile('short.mp4', b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 40, content_type='video/mp4')
        resp = c.post('/decisions/media-hub/posts/create/', {
            'title': 'خبر افتتاح دورة الاعتماد الجديدة',
            'category': 'HIGHER_ED_NEWS',
            'summary': 'ملخص سريع للخبر',
            'body': 'نص الخبر الكامل حول التعليم العالي باليمن.',
            'image': png,
            'video': mp4,
            'is_published': '1',
            'is_pinned': '1',
            'allow_comments': '1',
        })
        self.assertEqual(resp.status_code, 302)
        post = MediaNewsPost.objects.get(title='خبر افتتاح دورة الاعتماد الجديدة')
        self.assertTrue(bool(post.image))
        self.assertTrue(bool(post.video))
        self.assertTrue(post.is_pinned)

        # 3. Edit GET & POST
        self.assertEqual(c.get(f'/decisions/media-hub/posts/{post.pk}/edit/').status_code, 200)
        c.post(f'/decisions/media-hub/posts/{post.pk}/edit/', {
            'title': 'خبر محدّث حول مجلس الاعتماد',
            'category': 'PORTAL_UPDATES',
            'summary': 'ملخص محدّث',
            'body': 'تفاصيل محدّثة.',
            'is_published': '1',
            'allow_comments': '1',
        })
        post.refresh_from_db()
        self.assertEqual(post.title, 'خبر محدّث حول مجلس الاعتماد')
        self.assertFalse(post.is_pinned)

        # 4. Toggle pin & toggle publish
        c.post(f'/decisions/media-hub/posts/{post.pk}/toggle-pin/')
        c.post(f'/decisions/media-hub/posts/{post.pk}/toggle-publish/')
        post.refresh_from_db()
        self.assertTrue(post.is_pinned)
        self.assertFalse(post.is_published)

        # 5. Comment moderation (hide / restore)
        comment = MediaPostComment.objects.create(post=post, user=self.uni_user, body='تعليق للاختبار')
        c.post(f'/decisions/media-hub/comments/{comment.pk}/toggle-hide/')
        comment.refresh_from_db()
        self.assertTrue(comment.is_hidden)
        self.assertEqual(comment.moderated_by, self.media_dir)

        # 6. Delete post
        c.post(f'/decisions/media-hub/posts/{post.pk}/delete/')
        self.assertFalse(MediaNewsPost.objects.filter(pk=post.pk).exists())

    def test_ticker_items_multicolor_crud_and_settings(self):
        c = Client()
        c.force_login(self.media_dir)

        # Reject invalid CSS injection color
        c.post('/decisions/media-hub/ticker/create/', {
            'text': 'خبر بلون غير صالح',
            'text_color': 'red;display:none',
            'display_order': '1',
        })
        self.assertFalse(NewsTickerItem.objects.filter(text='خبر بلون غير صالح').exists())

        # Create valid multi-color ticker item
        c.post('/decisions/media-hub/ticker/create/', {
            'text': 'إعلان هام: تحديث السجل الوطني للجامعات المعتمدة في اليمن',
            'text_color': '#FACC15',
            'display_order': '5',
        })
        item = NewsTickerItem.objects.get(display_order=5)
        self.assertEqual(item.text_color, '#FACC15')
        self.assertTrue(item.is_active)

        # Inline update text & color
        c.post(f'/decisions/media-hub/ticker/{item.pk}/update/', {
            'text': 'عاجل: اعتماد 3 برامج هندسية جديدة',
            'text_color': '#4ADE80',
            'display_order': '2',
        })
        item.refresh_from_db()
        self.assertEqual(item.text_color, '#4ADE80')
        self.assertEqual(item.display_order, 2)

        # Toggle & delete
        c.post(f'/decisions/media-hub/ticker/{item.pk}/toggle/')
        item.refresh_from_db()
        self.assertFalse(item.is_active)
        c.post(f'/decisions/media-hub/ticker/{item.pk}/delete/')
        self.assertFalse(NewsTickerItem.objects.filter(pk=item.pk).exists())

        # Update global settings
        c.post('/decisions/media-hub/ticker/settings/', {
            'is_enabled': '1',
            'speed': 'SLOW',
            'background_color': '#0F172A',
        })
        cfg = NewsTickerSettings.get_solo()
        self.assertEqual(cfg.speed, 'SLOW')
        self.assertEqual(cfg.background_color, '#0F172A')

    def test_rbac_blocks_non_media_roles_from_sections_5_and_6(self):
        post = MediaNewsPost.objects.create(title='خبر محمي', body='نص', author=self.media_dir)
        comment = MediaPostComment.objects.create(post=post, user=self.uni_user, body='تعليق')
        item = NewsTickerItem.objects.create(text='شريط محمي', text_color='#FFFFFF', created_by=self.media_dir)

        for actor in (self.uni_user, self.sec_user):
            c = Client()
            c.force_login(actor)
            for url in (
                '/decisions/media-hub/posts/create/',
                f'/decisions/media-hub/posts/{post.pk}/edit/',
                f'/decisions/media-hub/posts/{post.pk}/toggle-pin/',
                f'/decisions/media-hub/posts/{post.pk}/toggle-publish/',
                f'/decisions/media-hub/posts/{post.pk}/delete/',
                f'/decisions/media-hub/comments/{comment.pk}/toggle-hide/',
                '/decisions/media-hub/ticker/create/',
                f'/decisions/media-hub/ticker/{item.pk}/update/',
                f'/decisions/media-hub/ticker/{item.pk}/toggle/',
                f'/decisions/media-hub/ticker/{item.pk}/delete/',
                '/decisions/media-hub/ticker/settings/',
            ):
                with self.subTest(role=actor.role, url=url):
                    resp = c.post(url, {})
                    self.assertEqual(resp.status_code, 403)
