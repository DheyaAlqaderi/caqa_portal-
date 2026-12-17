"""
Media Center Management Views for MEDIA_DIRECTOR & ADMIN (Phase 2):
  - Section 5: Create / Edit / Pin / Publish / Delete News Posts (Images & Short Videos) + Comment Moderation
  - Section 6: Create / Update / Toggle / Delete News Ticker Items (Multi-Color Plain Text) + Global Ticker Settings
Strictly enforces RBAC (MEDIA_DIRECTOR / ADMIN / is_superuser only) + full AuditLog trail.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
import json

from apps.accounts.models import User, record_audit_log
from apps.decisions.media_validators import (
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


def is_media_manager(user) -> bool:
    """Strictly ONLY MEDIA_DIRECTOR, ADMIN, or superuser."""
    return bool(
        user
        and user.is_authenticated
        and (user.is_superuser or user.role in (User.Roles.MEDIA_DIRECTOR, User.Roles.ADMIN))
    )


def _clean_plain_ticker_text(raw: str) -> str:
    """Strips line breaks and excess spaces so the bottom news ticker contains clean plain text only."""
    return ' '.join((raw or '').replace('\r', ' ').replace('\n', ' ').split())[:320]


# ==============================================================================
# SECTION 5: INTERACTIVE NEWS POSTS (IMAGES & SHORT VIDEOS) + COMMENT MODERATION
# ==============================================================================

@login_required
@require_POST
def media_post_create(request):
    if not is_media_manager(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إضافة المنشورات الإخبارية مخصصة حصراً لمدير الإعلام والعلاقات العامة أو مدير النظام."
        )

    title = request.POST.get('title', '').strip()
    category = request.POST.get('category', MediaNewsPost.PostCategory.COUNCIL_NEWS).strip()
    summary = request.POST.get('summary', '').strip()
    body = request.POST.get('body', '').strip()
    is_pinned = request.POST.get('is_pinned') == '1'
    is_published = request.POST.get('is_published', '1') == '1'
    allow_comments = request.POST.get('allow_comments', '1') == '1'
    image_file = request.FILES.get('image')
    video_file = request.FILES.get('video')

    if not title or not body:
        messages.error(request, 'يرجى إدخال عنوان الخبر والمحتوى الكامل للمنشور.')
        return redirect('/decisions/media-hub/?section=5')

    if category not in dict(MediaNewsPost.PostCategory.choices):
        category = MediaNewsPost.PostCategory.COUNCIL_NEWS

    try:
        if image_file:
            validate_news_image(image_file)
        if video_file:
            validate_news_video(video_file)
    except ValidationError as exc:
        err_text = ' '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        messages.error(request, err_text)
        return redirect('/decisions/media-hub/?section=5')

    post = MediaNewsPost.objects.create(
        title=title[:260],
        category=category,
        summary=summary,
        body=body,
        image=image_file if image_file else None,
        video=video_file if video_file else None,
        is_pinned=is_pinned,
        is_published=is_published,
        allow_comments=allow_comments,
        author=request.user,
        published_at=timezone.now(),
    )
    record_audit_log(
        user=request.user,
        action='MEDIA_NEWS_POST_CREATED',
        target_model='MediaNewsPost',
        target_id=post.pk,
        details=f"نشر ({request.user.username}) منشوراً إخبارياً جديداً: {post.title}",
        request=request,
    )
    messages.success(request, f'تم نشر المنشور الإخباري «{post.title}» بنجاح في المركز الإعلامي.')
    return redirect('/decisions/media-hub/?section=5')


@login_required
def media_post_edit(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: تعديل المنشورات الإخبارية مخصص حصراً لمدير الإعلام والعلاقات العامة أو مدير النظام."
        )

    post = get_object_or_404(MediaNewsPost, pk=pk)

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        category = request.POST.get('category', post.category).strip()
        summary = request.POST.get('summary', '').strip()
        body = request.POST.get('body', '').strip()
        is_pinned = request.POST.get('is_pinned') == '1'
        is_published = request.POST.get('is_published') == '1'
        allow_comments = request.POST.get('allow_comments') == '1'
        remove_image = request.POST.get('remove_image') == '1'
        remove_video = request.POST.get('remove_video') == '1'
        new_image = request.FILES.get('image')
        new_video = request.FILES.get('video')

        if not title or not body:
            messages.error(request, 'عنوان الخبر والمحتوى حقول إلزامية.')
        else:
            try:
                if new_image:
                    validate_news_image(new_image)
                if new_video:
                    validate_news_video(new_video)
            except ValidationError as exc:
                err_text = ' '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
                messages.error(request, err_text)
                return render(request, 'decisions/media_post_edit.html', {
                    'post': post,
                    'post_categories': MediaNewsPost.PostCategory.choices,
                })

            post.title = title[:260]
            if category in dict(MediaNewsPost.PostCategory.choices):
                post.category = category
            post.summary = summary
            post.body = body
            post.is_pinned = is_pinned
            post.is_published = is_published
            post.allow_comments = allow_comments

            if remove_image and not new_image:
                if post.image:
                    post.image.delete(save=False)
                post.image = None
            elif new_image:
                post.image = new_image

            if remove_video and not new_video:
                if post.video:
                    post.video.delete(save=False)
                post.video = None
            elif new_video:
                post.video = new_video

            post.save()
            record_audit_log(
                user=request.user,
                action='MEDIA_NEWS_POST_UPDATED',
                target_model='MediaNewsPost',
                target_id=post.pk,
                details=f"حدّث ({request.user.username}) المنشور الإخباري: {post.title}",
                request=request,
            )
            messages.success(request, f'تم تحديث المنشور الإخباري «{post.title}» بنجاح.')
            return redirect('/decisions/media-hub/?section=5')

    return render(request, 'decisions/media_post_edit.html', {
        'post': post,
        'post_categories': MediaNewsPost.PostCategory.choices,
    })


@login_required
@require_POST
def media_post_toggle_pin(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتثبيت أو إلغاء تثبيت المنشورات.")
    post = get_object_or_404(MediaNewsPost, pk=pk)
    post.is_pinned = not post.is_pinned
    post.save(update_fields=['is_pinned', 'updated_at'])
    messages.success(
        request,
        f'تم {"تثبيت" if post.is_pinned else "إلغاء تثبيت"} المنشور «{post.title}».',
    )
    return redirect('/decisions/media-hub/?section=5')


@login_required
@require_POST
def media_post_toggle_publish(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتغيير حالة نشر المنشورات.")
    post = get_object_or_404(MediaNewsPost, pk=pk)
    post.is_published = not post.is_published
    post.save(update_fields=['is_published', 'updated_at'])
    messages.success(
        request,
        f'تم تغيير حالة المنشور «{post.title}» إلى: {"منشور" if post.is_published else "مخفي/مسودة"}.',
    )
    return redirect('/decisions/media-hub/?section=5')


@login_required
@require_POST
def media_post_delete(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بحذف المنشورات الإخبارية.")
    post = get_object_or_404(MediaNewsPost, pk=pk)
    title = post.title
    if post.image:
        post.image.delete(save=False)
    if post.video:
        post.video.delete(save=False)
    post.delete()
    record_audit_log(
        user=request.user,
        action='MEDIA_NEWS_POST_DELETED',
        target_model='MediaNewsPost',
        target_id=pk,
        details=f"حذف ({request.user.username}) المنشور الإخباري: {title}",
        request=request,
    )
    messages.success(request, f'تم حذف المنشور الإخباري «{title}» نهائياً.')
    return redirect('/decisions/media-hub/?section=5')


@login_required
@require_POST
def media_comment_toggle_hide(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بالإشراف على التعليقات.")
    comment = get_object_or_404(MediaPostComment, pk=pk)
    comment.is_hidden = not comment.is_hidden
    comment.moderated_by = request.user
    comment.save(update_fields=['is_hidden', 'moderated_by', 'updated_at'])
    record_audit_log(
        user=request.user,
        action='MEDIA_COMMENT_MODERATED',
        target_model='MediaPostComment',
        target_id=comment.pk,
        details=f"{'أخفى' if comment.is_hidden else 'أعاد إظهار'} ({request.user.username}) تعليق ({comment.user.username}) على المنشور #{comment.post_id}.",
        request=request,
    )
    messages.success(
        request,
        f'تم {"إخفاء" if comment.is_hidden else "إظهار"} التعليق بنجاح.',
    )
    return redirect('/decisions/media-hub/?section=5')


# ==============================================================================
# SECTION 6: SLIM FIXED BOTTOM NEWS TICKER MANAGEMENT (TEXT + MULTI-COLORS)
# ==============================================================================

@login_required
@require_POST
def media_ticker_item_create(request):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بإدارة شريط الأخبار المتحرك.")

    text = _clean_plain_ticker_text(request.POST.get('text', ''))
    text_color = (request.POST.get('text_color', '#FFFFFF') or '#FFFFFF').strip().upper()
    is_active = request.POST.get('is_active', '1') == '1'
    try:
        display_order = max(1, min(9999, int(request.POST.get('display_order', '10').strip())))
    except ValueError:
        display_order = 10

    if not text:
        messages.error(request, 'يرجى كتابة نص الخبر المراد إضافته إلى شريط الأخبار.')
        return redirect('/decisions/media-hub/?section=6')

    try:
        validate_hex_color(text_color)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('/decisions/media-hub/?section=6')

    item = NewsTickerItem.objects.create(
        text=text,
        text_color=text_color,
        display_order=display_order,
        is_active=is_active,
        created_by=request.user,
    )
    record_audit_log(
        user=request.user,
        action='MEDIA_TICKER_ITEM_CREATED',
        target_model='NewsTickerItem',
        target_id=item.pk,
        details=f"أضاف ({request.user.username}) خبراً في شريط الأخبار باللون ({item.text_color}): {item.text[:80]}",
        request=request,
    )
    messages.success(request, 'تمت إضافة الخبر بنجاح إلى شريط الأخبار المتحرك.')
    return redirect('/decisions/media-hub/?section=6')


@login_required
@require_POST
def media_ticker_item_update(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل أخبار الشريط المتحرك.")

    item = get_object_or_404(NewsTickerItem, pk=pk)
    text = _clean_plain_ticker_text(request.POST.get('text', ''))
    text_color = (request.POST.get('text_color', item.text_color) or item.text_color).strip().upper()
    try:
        display_order = max(1, min(9999, int(request.POST.get('display_order', str(item.display_order)).strip())))
    except ValueError:
        display_order = item.display_order

    if not text:
        messages.error(request, 'نص الخبر لا يمكن أن يكون فارغاً.')
        return redirect('/decisions/media-hub/?section=6')

    try:
        validate_hex_color(text_color)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('/decisions/media-hub/?section=6')

    item.text = text
    item.text_color = text_color
    item.display_order = display_order
    item.save(update_fields=['text', 'text_color', 'display_order', 'updated_at'])
    messages.success(request, 'تم تحديث نص ولون الخبر في شريط الأخبار بنجاح.')
    return redirect('/decisions/media-hub/?section=6')


@login_required
@require_POST
def media_ticker_item_toggle(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتفعيل أو إيقاف أخبار الشريط.")
    item = get_object_or_404(NewsTickerItem, pk=pk)
    item.is_active = not item.is_active
    item.save(update_fields=['is_active', 'updated_at'])
    messages.success(request, f'تم {"تفعيل" if item.is_active else "إيقاف"} الخبر في الشريط المتحرك.')
    return redirect('/decisions/media-hub/?section=6')


@login_required
@require_POST
def media_ticker_item_delete(request, pk):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بحذف أخبار الشريط المتحرك.")
    item = get_object_or_404(NewsTickerItem, pk=pk)
    snippet = item.text[:60]
    item.delete()
    record_audit_log(
        user=request.user,
        action='MEDIA_TICKER_ITEM_DELETED',
        target_model='NewsTickerItem',
        target_id=pk,
        details=f"حذف ({request.user.username}) خبراً من الشريط المتحرك: {snippet}",
        request=request,
    )
    messages.success(request, 'تم حذف الخبر من شريط الأخبار المتحرك.')
    return redirect('/decisions/media-hub/?section=6')


@login_required
@require_POST
def media_ticker_settings_save(request):
    if not is_media_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل إعدادات شريط الأخبار المتحرك.")

    cfg = NewsTickerSettings.get_solo()
    is_enabled = request.POST.get('is_enabled') == '1'
    speed = request.POST.get('speed', cfg.speed).strip()
    bg_color = (request.POST.get('background_color', cfg.background_color) or '#0B1F3A').strip().upper()

    if speed not in dict(NewsTickerSettings.TickerSpeed.choices):
        speed = NewsTickerSettings.TickerSpeed.MEDIUM
    try:
        validate_hex_color(bg_color)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('/decisions/media-hub/?section=6')

    cfg.is_enabled = is_enabled
    cfg.speed = speed
    cfg.background_color = bg_color
    cfg.updated_by = request.user
    cfg.save()
    record_audit_log(
        user=request.user,
        action='MEDIA_TICKER_SETTINGS_UPDATED',
        target_model='NewsTickerSettings',
        target_id=cfg.pk,
        details=f"حدّث ({request.user.username}) إعدادات شريط الأخبار: مفعّل={is_enabled}, السرعة={speed}, الخلفية={bg_color}",
        request=request,
    )
    messages.success(request, 'تم حفظ إعدادات شريط الأخبار السفلي بنجاح.')
    return redirect('/decisions/media-hub/?section=6')


# ==============================================================================
# PHASE 3: INTERACTIVE AJAX ENDPOINTS (LIKE / DISLIKE / COMMENT / DELETE)
# ==============================================================================

def _parse_json_or_post(request) -> dict:
    if request.content_type and 'application/json' in request.content_type:
        try:
            data = json.loads(request.body.decode('utf-8') or '{}')
            if isinstance(data, dict):
                return data
        except (ValueError, UnicodeDecodeError):
            return {}
    return request.POST.dict()


@require_POST
def media_post_react_api(request, pk):
    """
    AJAX endpoint toggling Like / Dislike for an authenticated user on a published MediaNewsPost.
    Clicking the same reaction toggles it OFF; clicking the opposite switches atomically.
    """
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': 'يرجى تسجيل الدخول للتفاعل مع المنشورات.'}, status=401)

    post = get_object_or_404(MediaNewsPost, pk=pk, is_published=True)
    payload = _parse_json_or_post(request)
    reaction_type = str(payload.get('reaction_type', '')).strip().upper()
    if reaction_type not in (MediaPostReaction.ReactionType.LIKE, MediaPostReaction.ReactionType.DISLIKE):
        return JsonResponse({'ok': False, 'error': 'نوع التفاعل غير صالح.'}, status=400)

    existing = MediaPostReaction.objects.filter(post=post, user=request.user).first()
    if existing:
        if existing.reaction_type == reaction_type:
            existing.delete()
            active_reaction = None
        else:
            existing.reaction_type = reaction_type
            existing.save(update_fields=['reaction_type', 'updated_at'])
            active_reaction = reaction_type
    else:
        MediaPostReaction.objects.create(post=post, user=request.user, reaction_type=reaction_type)
        active_reaction = reaction_type

    return JsonResponse({
        'ok': True,
        'post_id': post.pk,
        'user_reaction': active_reaction,
        'likes_count': post.likes_count,
        'dislikes_count': post.dislikes_count,
    })


@require_POST
def media_post_comment_create_api(request, pk):
    """AJAX endpoint allowing an authenticated user to post a comment on a published MediaNewsPost."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': 'يرجى تسجيل الدخول لإضافة تعليق.'}, status=401)

    post = get_object_or_404(MediaNewsPost, pk=pk, is_published=True)
    if not post.allow_comments:
        return JsonResponse({'ok': False, 'error': 'التعليقات مغلقة على هذا المنشور.'}, status=403)

    payload = _parse_json_or_post(request)
    body = str(payload.get('body', '')).strip()
    if not body:
        return JsonResponse({'ok': False, 'error': 'يرجى كتابة نص التعليق أولاً.'}, status=400)
    if len(body) > 1500:
        return JsonResponse({'ok': False, 'error': 'التعليق طويل جداً (الحد الأقصى 1500 حرف).'}, status=400)

    comment = MediaPostComment.objects.create(
        post=post,
        user=request.user,
        body=body,
    )
    return JsonResponse({
        'ok': True,
        'post_id': post.pk,
        'comments_count': post.visible_comments_count,
        'comment': {
            'id': comment.pk,
            'author_name': request.user.get_full_name() or request.user.username,
            'author_role': request.user.get_role_display(),
            'body': comment.body,
            'created_at': timezone.localtime(comment.created_at).strftime('%Y/%m/%d %H:%M'),
            'can_delete': True,
        },
    })


@require_POST
def media_post_comment_delete_api(request, pk):
    """AJAX endpoint allowing the comment author, MEDIA_DIRECTOR, or ADMIN to delete a comment."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': 'يرجى تسجيل الدخول.'}, status=401)

    comment = get_object_or_404(MediaPostComment.objects.select_related('post'), pk=pk)
    if comment.user_id != request.user.pk and not is_media_manager(request.user):
        return JsonResponse({'ok': False, 'error': 'غير مصرح لك بحذف تعليق مستخدم آخر.'}, status=403)

    post = comment.post
    comment_id = comment.pk
    comment.delete()
    return JsonResponse({
        'ok': True,
        'comment_id': comment_id,
        'post_id': post.pk,
        'comments_count': post.visible_comments_count,
    })
