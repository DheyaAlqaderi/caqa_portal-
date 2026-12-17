"""
Phase 3 Verification Suite — Interactive News Posts Feed & AJAX Reactions/Comments:
1. /decisions/news/posts/ & /decisions/news/?tab=posts rendering, category/search filters, Scroll-to-Top button
2. Strict non-leakage of unpublished posts and hidden comments
3. Instant AJAX Like/Dislike toggle & atomic switching (401 for anonymous, 404 for unpublished)
4. Instant AJAX Comment create & delete with strict author / Media Director authorization
"""
import json
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.decisions.models import MediaNewsPost, MediaPostComment


class MediaCenterPhase3InteractiveFeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.media_dir = User.objects.create_user(
            username='media_dir_p3', password='TestPassword123!', role='MEDIA_DIRECTOR',
            first_name='طارق', last_name='الإعلامي',
        )
        cls.user_a = User.objects.create_user(
            username='user_a_p3', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
            first_name='أحمد', last_name='الصنعاني',
        )
        cls.user_b = User.objects.create_user(
            username='user_b_p3', password='TestPassword123!', role='COLLEGE_DEAN',
            first_name='خالد', last_name='العدني',
        )
        png = SimpleUploadedFile('pic.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 32, content_type='image/png')
        mp4 = SimpleUploadedFile('vid.mp4', b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 32, content_type='video/mp4')
        cls.pub_post = MediaNewsPost.objects.create(
            title='خبر تفاعلي رسمي حول التعليم العالي باليمن',
            category=MediaNewsPost.PostCategory.HIGHER_ED_NEWS,
            summary='ملخص الخبر الرسمي.',
            body='تفاصيل الخبر الكامل للجمهور والجامعات.',
            image=png,
            video=mp4,
            is_pinned=True,
            is_published=True,
            allow_comments=True,
            author=cls.media_dir,
        )
        cls.draft_post = MediaNewsPost.objects.create(
            title='مسودة سرية غير منشورة نهائياً',
            category=MediaNewsPost.PostCategory.COUNCIL_NEWS,
            body='لا يجوز ظهور هذا النص.',
            is_published=False,
            author=cls.media_dir,
        )
        cls.locked_post = MediaNewsPost.objects.create(
            title='إعلان رسمي مغلق التعليقات',
            category=MediaNewsPost.PostCategory.GENERAL_ANNOUNCEMENT,
            body='إعلان للتنويه فقط.',
            is_published=True,
            allow_comments=False,
            author=cls.media_dir,
        )

    def test_posts_feed_renders_media_filters_and_hides_drafts_and_hidden_comments(self):
        MediaPostComment.objects.create(post=self.pub_post, user=self.user_a, body='تعليق عام ظاهر')
        MediaPostComment.objects.create(post=self.pub_post, user=self.user_b, body='تعليق مخفي سري', is_hidden=True)

        anon = Client()
        resp = anon.get('/decisions/news/posts/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('خبر تفاعلي رسمي حول التعليم العالي باليمن', html)
        self.assertIn('<video', html)
        self.assertIn('caqaScrollTopBtn', html)
        self.assertIn('تعليق عام ظاهر', html)
        self.assertNotIn('مسودة سرية غير منشورة نهائياً', html)
        self.assertNotIn('تعليق مخفي سري', html)

        # Category filter narrows properly
        r_cat = anon.get('/decisions/news/?tab=posts&post_category=GENERAL_ANNOUNCEMENT')
        self.assertIn('إعلان رسمي مغلق التعليقات', r_cat.content.decode('utf-8'))
        self.assertNotIn('خبر تفاعلي رسمي حول التعليم العالي باليمن', r_cat.content.decode('utf-8'))

    def test_ajax_like_dislike_toggle_and_auth_enforcement(self):
        # Anonymous gets 401 JSON
        anon = Client()
        r_anon = anon.post(
            f'/decisions/news/posts/{self.pub_post.pk}/react/',
            data=json.dumps({'reaction_type': 'LIKE'}),
            content_type='application/json',
        )
        self.assertEqual(r_anon.status_code, 401)

        c = Client()
        c.force_login(self.user_a)

        # 1. Like
        r1 = c.post(
            f'/decisions/news/posts/{self.pub_post.pk}/react/',
            data=json.dumps({'reaction_type': 'LIKE'}),
            content_type='application/json',
        ).json()
        self.assertTrue(r1['ok'])
        self.assertEqual(r1['user_reaction'], 'LIKE')
        self.assertEqual((r1['likes_count'], r1['dislikes_count']), (1, 0))

        # 2. Switch to Dislike atomically
        r2 = c.post(
            f'/decisions/news/posts/{self.pub_post.pk}/react/',
            data=json.dumps({'reaction_type': 'DISLIKE'}),
            content_type='application/json',
        ).json()
        self.assertEqual(r2['user_reaction'], 'DISLIKE')
        self.assertEqual((r2['likes_count'], r2['dislikes_count']), (0, 1))

        # 3. Click Dislike again -> toggles OFF
        r3 = c.post(
            f'/decisions/news/posts/{self.pub_post.pk}/react/',
            data=json.dumps({'reaction_type': 'DISLIKE'}),
            content_type='application/json',
        ).json()
        self.assertIsNone(r3['user_reaction'])
        self.assertEqual((r3['likes_count'], r3['dislikes_count']), (0, 0))

        # 4. Cannot react to unpublished draft post -> 404
        r_draft = c.post(
            f'/decisions/news/posts/{self.draft_post.pk}/react/',
            data=json.dumps({'reaction_type': 'LIKE'}),
            content_type='application/json',
        )
        self.assertEqual(r_draft.status_code, 404)

    def test_ajax_comment_create_and_strict_delete_permissions(self):
        # Anonymous blocked (401)
        anon = Client()
        r_anon = anon.post(
            f'/decisions/news/posts/{self.pub_post.pk}/comment/',
            data=json.dumps({'body': 'تعليق غير مسجل'}),
            content_type='application/json',
        )
        self.assertEqual(r_anon.status_code, 401)

        c_a = Client()
        c_a.force_login(self.user_a)

        # Disabled comments post blocked (403)
        r_locked = c_a.post(
            f'/decisions/news/posts/{self.locked_post.pk}/comment/',
            data=json.dumps({'body': 'محاولة تعليق'}),
            content_type='application/json',
        )
        self.assertEqual(r_locked.status_code, 403)

        # Valid comment succeeds
        r_ok = c_a.post(
            f'/decisions/news/posts/{self.pub_post.pk}/comment/',
            data=json.dumps({'body': 'بارك الله في جهود مجلس الاعتماد!'}),
            content_type='application/json',
        )
        self.assertEqual(r_ok.status_code, 200)
        data = r_ok.json()
        self.assertTrue(data['ok'])
        cid = data['comment']['id']
        self.assertEqual(data['comment']['author_name'], 'أحمد الصنعاني')

        # Another normal user CANNOT delete User A's comment (403)
        c_b = Client()
        c_b.force_login(self.user_b)
        self.assertEqual(c_b.post(f'/decisions/news/comments/{cid}/delete/').status_code, 403)

        # Media Director CAN delete any comment (200)
        c_m = Client()
        c_m.force_login(self.media_dir)
        r_del = c_m.post(f'/decisions/news/comments/{cid}/delete/')
        self.assertEqual(r_del.status_code, 200)
        self.assertFalse(MediaPostComment.objects.filter(pk=cid).exists())
