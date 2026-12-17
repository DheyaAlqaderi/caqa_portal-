"""
Phase 1 Verification Suite — Interactive Media Center Models & Upload Security Validators:
1. MediaNewsPost (categories, pinning, likes/dislikes/comments counters)
2. MediaPostReaction (unique per user/post DB constraint & toggle behavior)
3. MediaPostComment (moderation & visibility count)
4. NewsTickerItem & NewsTickerSettings (hex color validation, preset palette, singleton speed)
5. Strict Upload Security Validators (rejects fake/spoofed images, fake videos, oversized files, invalid hex colors)
"""
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase

from apps.accounts.models import User
from apps.decisions.media_validators import (
    MAX_IMAGE_SIZE_BYTES,
    MAX_VIDEO_SIZE_BYTES,
    validate_hex_color,
    validate_news_image,
    validate_news_video,
)
from apps.decisions.models import (
    MediaNewsPost,
    MediaPostComment,
    MediaPostReaction,
    NewsTickerItem,
    NewsTickerSettings,
)


class MediaCenterPhase1ModelsAndSecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.media_dir = User.objects.create_user(
            username='media_dir_p1', password='TestPassword123!', role='MEDIA_DIRECTOR',
        )
        cls.user_a = User.objects.create_user(
            username='reader_a_p1', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
        )
        cls.user_b = User.objects.create_user(
            username='reader_b_p1', password='TestPassword123!', role='COLLEGE_DEAN',
        )

    def test_media_news_post_reactions_and_unique_constraint(self):
        post = MediaNewsPost.objects.create(
            title='إطلاق المرحلة الجديدة من بوابة الاعتماد الأكاديمي باليمن',
            category=MediaNewsPost.PostCategory.COUNCIL_NEWS,
            summary='تطوير شامل للمركز الإعلامي والخدمات الرقمية.',
            body='تفاصيل الخبر الرسمي حول تحديثات المجلس.',
            is_pinned=True,
            author=self.media_dir,
        )
        MediaPostReaction.objects.create(post=post, user=self.user_a, reaction_type=MediaPostReaction.ReactionType.LIKE)
        MediaPostReaction.objects.create(post=post, user=self.user_b, reaction_type=MediaPostReaction.ReactionType.DISLIKE)
        self.assertEqual(post.likes_count, 1)
        self.assertEqual(post.dislikes_count, 1)

        # Duplicate reaction by same user on same post MUST fail DB constraint
        with self.assertRaises(IntegrityError):
            MediaPostReaction.objects.create(post=post, user=self.user_a, reaction_type=MediaPostReaction.ReactionType.DISLIKE)

    def test_media_post_comments_and_moderation_visibility(self):
        post = MediaNewsPost.objects.create(
            title='ورشة وطنية حول معايير NARS',
            category=MediaNewsPost.PostCategory.EVENTS_WORKSHOPS,
            body='أقام مجلس الاعتماد ورشة تشاورية.',
            author=self.media_dir,
        )
        MediaPostComment.objects.create(post=post, user=self.user_a, body='جهود رائعة ومثمرة!')
        hidden_c = MediaPostComment.objects.create(
            post=post, user=self.user_b, body='تعليق مخالف', is_hidden=True, moderated_by=self.media_dir,
        )
        self.assertEqual(post.visible_comments_count, 1)
        self.assertTrue(hidden_c.is_hidden)

    def test_news_ticker_items_ordering_and_singleton_settings(self):
        cfg = NewsTickerSettings.get_solo()
        self.assertTrue(cfg.is_enabled)
        self.assertEqual(cfg.duration_seconds, 34)
        self.assertEqual(NewsTickerSettings.get_solo().pk, cfg.pk)

        item2 = NewsTickerItem.objects.create(text='خبر ثانٍ', text_color='#FACC15', display_order=20, created_by=self.media_dir)
        item1 = NewsTickerItem.objects.create(text='خبر عاجل أول', text_color='#F87171', display_order=5, created_by=self.media_dir)
        ordered = list(NewsTickerItem.objects.filter(is_active=True))
        self.assertEqual([i.pk for i in ordered[:2]], [item1.pk, item2.pk])

    def test_upload_security_validators_for_images_videos_and_colors(self):
        # 1. Valid PNG header passes; spoofed HTML/script renamed to .jpg fails!
        valid_png = SimpleUploadedFile('news.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 32, content_type='image/png')
        validate_news_image(valid_png)

        spoofed_img = SimpleUploadedFile('evil.jpg', b'<script>alert(1)</script>', content_type='image/jpeg')
        with self.assertRaises(ValidationError):
            validate_news_image(spoofed_img)

        svg_img = SimpleUploadedFile('xss.svg', b'<svg onload=alert(1)>', content_type='image/svg+xml')
        with self.assertRaises(ValidationError):
            validate_news_image(svg_img)

        # 2. Valid MP4 header passes; spoofed .mp4 script fails; oversized fails!
        valid_mp4 = SimpleUploadedFile('clip.mp4', b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 40, content_type='video/mp4')
        validate_news_video(valid_mp4)

        spoofed_vid = SimpleUploadedFile('shell.mp4', b'#!/bin/sh\nrm -rf /', content_type='video/mp4')
        with self.assertRaises(ValidationError):
            validate_news_video(spoofed_vid)

        bad_ext_vid = SimpleUploadedFile('clip.exe', b'\x00\x00\x00\x18ftypmp42', content_type='application/octet-stream')
        with self.assertRaises(ValidationError):
            validate_news_video(bad_ext_vid)

        # Oversized check (mocked size attribute)
        class _OversizedFile:
            name = 'big.mp4'
            size = MAX_VIDEO_SIZE_BYTES + 1

        with self.assertRaises(ValidationError):
            validate_news_video(_OversizedFile())

        class _OversizedImg:
            name = 'big.png'
            size = MAX_IMAGE_SIZE_BYTES + 1

        with self.assertRaises(ValidationError):
            validate_news_image(_OversizedImg())

        # 3. Hex color validator blocks CSS injection
        validate_hex_color('#FACC15')
        for bad_col in ('red;background:url(x)', '#FFF', 'javascript:alert(1)', '#GGGGGG'):
            with self.assertRaises(ValidationError):
                validate_hex_color(bad_col)
