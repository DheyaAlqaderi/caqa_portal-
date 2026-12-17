"""
CAQA Smart Assistant — Admin Knowledge Base Management & Analytics Hub (Phase 4)
لوحة إدارة وتوسيع قاعدة معرفة المساعد الذكي ومراقبة جودة الإجابات (حصراً لمدير النظام ومدير نظم المعلومات)
"""
import re
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from apps.accounts.models import User, record_audit_log
from apps.assistant.arabic_nlp import tokenize_arabic
from apps.assistant.engine import ensure_kb_seeded
from apps.assistant.knowledge_base import BUILTIN_KNOWLEDGE_ARTICLES
from apps.assistant.local_ollama import check_ollama_health, is_safe_local_ollama_url
from apps.assistant.models import AssistantConversation, AssistantMessage, AssistantRuntimeSettings, KnowledgeArticle


def _is_kb_manager(user) -> bool:
    """Strictly ONLY ADMIN, IT_DIRECTOR, or superuser."""
    return bool(
        user and user.is_authenticated and (
            user.is_superuser or user.role in (User.Roles.ADMIN, User.Roles.IT_DIRECTOR)
        )
    )


def _make_unique_slug(title: str) -> str:
    base = slugify(title, allow_unicode=False)
    if not base:
        base = f"custom-kb-{uuid.uuid4().hex[:8]}"
    base = re.sub(r'[^a-z0-9-]+', '-', base.lower()).strip('-') or f"custom-kb-{uuid.uuid4().hex[:8]}"
    slug = base[:85]
    counter = 1
    while KnowledgeArticle.objects.filter(slug=slug).exists():
        slug = f"{base[:78]}-{counter}"
        counter += 1
    return slug


@login_required
def kb_manage_dashboard(request):
    """Admin dashboard to manage KnowledgeArticles, review low-confidence questions, and view analytics."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إدارة قاعدة معرفة المساعد الذكي مخصصة حصراً لمدير النظام ومدير نظم المعلومات."
        )

    ensure_kb_seeded()
    runtime_settings = AssistantRuntimeSettings.get_solo()
    active_tab = request.GET.get('tab', 'articles').strip()
    if active_tab not in ('articles', 'gaps', 'analytics', 'engine'):
        active_tab = 'articles'

    q = request.GET.get('q', '').strip()
    cat_filter = request.GET.get('category', '').strip()
    prefill_question = request.GET.get('prefill_q', '').strip()
    gap_msg_id = request.GET.get('gap_msg_id', '').strip()

    articles_qs = KnowledgeArticle.objects.select_related('updated_by').order_by('-is_active', '-priority', 'category', 'title')
    if q:
        articles_qs = articles_qs.filter(
            Q(title__icontains=q) | Q(summary__icontains=q) | Q(keywords__icontains=q) | Q(slug__icontains=q)
        )
    if cat_filter:
        articles_qs = articles_qs.filter(category=cat_filter)

    # Analytics KPIs
    total_articles = KnowledgeArticle.objects.count()
    active_articles = KnowledgeArticle.objects.filter(is_active=True).count()
    custom_articles = KnowledgeArticle.objects.filter(is_builtin=False).count()

    bot_msgs = AssistantMessage.objects.filter(sender=AssistantMessage.SenderType.ASSISTANT)
    total_answers = bot_msgs.count()
    total_conversations = AssistantConversation.objects.count()
    rated_msgs = bot_msgs.filter(was_helpful__isnull=False)
    helpful_count = rated_msgs.filter(was_helpful=True).count()
    helpful_pct = round(helpful_count * 100 / rated_msgs.count()) if rated_msgs.exists() else 100

    # Unresolved low-confidence or negatively rated answers (Self-Learning Queue!)
    gap_bot_msgs = (
        bot_msgs.filter(gap_resolved=False)
        .filter(Q(confidence_score__lt=0.55) | Q(was_helpful=False))
        .select_related('conversation__user')
        .prefetch_related('matched_articles')
        .order_by('-created_at')[:35]
    )
    resolved_gaps_count = bot_msgs.filter(gap_resolved=True).count()
    learning_queue = []
    for bm in gap_bot_msgs:
        prev_user_msg = (
            AssistantMessage.objects.filter(
                conversation=bm.conversation,
                sender=AssistantMessage.SenderType.USER,
                pk__lt=bm.pk,
            )
            .order_by('-pk')
            .first()
        )
        if prev_user_msg:
            learning_queue.append({
                'bot_msg': bm,
                'question': prev_user_msg.content,
                'user_role': bm.conversation.user.get_role_display(),
                'matched_list': list(bm.matched_articles.all()),
            })

    intent_breakdown = list(
        bot_msgs.exclude(detected_intent='')
        .values('detected_intent')
        .annotate(total=Count('id'))
        .order_by('-total')[:12]
    )
    all_active_articles = list(
        KnowledgeArticle.objects.filter(is_active=True).order_by('category', 'title').only('id', 'title', 'category')
    )

    return render(request, 'assistant/kb_manage.html', {
        'active_tab': active_tab,
        'articles': articles_qs,
        'all_active_articles': all_active_articles,
        'categories': KnowledgeArticle.KnowledgeCategory.choices,
        'roles_choices': User.Roles.choices,
        'query': q,
        'cat_filter': cat_filter,
        'prefill_question': prefill_question,
        'gap_msg_id': gap_msg_id,
        'runtime_settings': runtime_settings,
        'stats': {
            'total_articles': total_articles,
            'active_articles': active_articles,
            'custom_articles': custom_articles,
            'total_answers': total_answers,
            'total_conversations': total_conversations,
            'helpful_pct': helpful_pct,
            'gaps_count': len(learning_queue),
            'resolved_gaps_count': resolved_gaps_count,
        },
        'learning_queue': learning_queue,
        'intent_breakdown': intent_breakdown,
    })


@login_required
@require_POST
def kb_article_create(request):
    """Creates a new custom KnowledgeArticle immediately searchable by the Smart Assistant."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بإضافة مقالات لقاعدة معرفة المساعد الذكي.")

    title = request.POST.get('title', '').strip()
    category = request.POST.get('category', KnowledgeArticle.KnowledgeCategory.FAQ).strip()
    summary = request.POST.get('summary', '').strip()
    content = request.POST.get('content', '').strip()
    keywords = request.POST.get('keywords', '').strip()
    sample_q_raw = request.POST.get('sample_questions', '').strip()
    link_label = request.POST.get('link_label', '').strip()
    link_url = request.POST.get('link_url', '').strip()
    priority_raw = request.POST.get('priority', '80').strip()
    target_roles = request.POST.getlist('target_roles')

    if not title or not summary or not content:
        messages.error(request, 'يرجى تعبئة عنوان الموضوع والخلاصة والتفاصيل الكاملة.')
        return redirect('assistant:kb_manage')

    if category not in dict(KnowledgeArticle.KnowledgeCategory.choices):
        category = KnowledgeArticle.KnowledgeCategory.FAQ
    try:
        priority = min(100, max(1, int(priority_raw)))
    except ValueError:
        priority = 80

    sample_questions = [line.strip() for line in sample_q_raw.splitlines() if line.strip()]
    action_links = []
    if link_label and link_url and link_url.startswith('/'):
        action_links.append({'label': link_label, 'url': link_url, 'roles': target_roles})

    article = KnowledgeArticle.objects.create(
        slug=_make_unique_slug(title),
        category=category,
        title=title,
        summary=summary,
        content=content,
        keywords=keywords,
        sample_questions=sample_questions,
        action_links=action_links,
        target_roles=target_roles,
        priority=priority,
        is_active=True,
        is_builtin=False,
        updated_by=request.user,
    )
    # If created directly from a Knowledge Gap queue item, mark that gap resolved automatically
    gap_msg_id = request.POST.get('gap_msg_id', '').strip()
    if gap_msg_id.isdigit():
        AssistantMessage.objects.filter(
            pk=int(gap_msg_id), sender=AssistantMessage.SenderType.ASSISTANT
        ).update(gap_resolved=True)

    record_audit_log(
        user=request.user,
        action='ASSISTANT_KB_ARTICLE_CREATED',
        target_model='KnowledgeArticle',
        target_id=article.pk,
        details=f"أضاف ({request.user.username}) مقالاً معرفياً جديداً للمساعد الذكي: {article.title}",
        request=request,
    )
    messages.success(request, f'تمت إضافة المقال المعرفي «{article.title}» وتفعيله فوراً في المساعد الذكي.')
    return redirect('assistant:kb_manage')


@login_required
def kb_article_edit(request, pk):
    """Edits an existing KnowledgeArticle."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل قاعدة معرفة المساعد الذكي.")

    article = get_object_or_404(KnowledgeArticle, pk=pk)

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        category = request.POST.get('category', article.category).strip()
        summary = request.POST.get('summary', '').strip()
        content = request.POST.get('content', '').strip()
        keywords = request.POST.get('keywords', '').strip()
        sample_q_raw = request.POST.get('sample_questions', '').strip()
        priority_raw = request.POST.get('priority', str(article.priority)).strip()
        is_active = request.POST.get('is_active') == '1'
        target_roles = request.POST.getlist('target_roles')

        if not title or not summary or not content:
            messages.error(request, 'العنوان والخلاصة والتفاصيل حقول إلزامية.')
        else:
            article.title = title
            if category in dict(KnowledgeArticle.KnowledgeCategory.choices):
                article.category = category
            article.summary = summary
            article.content = content
            article.keywords = keywords
            article.sample_questions = [line.strip() for line in sample_q_raw.splitlines() if line.strip()]
            try:
                article.priority = min(100, max(1, int(priority_raw)))
            except ValueError:
                pass
            article.is_active = is_active
            article.target_roles = target_roles
            article.updated_by = request.user
            article.save()

            record_audit_log(
                user=request.user,
                action='ASSISTANT_KB_ARTICLE_UPDATED',
                target_model='KnowledgeArticle',
                target_id=article.pk,
                details=f"حدّث ({request.user.username}) المقال المعرفي: {article.title}",
                request=request,
            )
            messages.success(request, f'تم تحديث المقال المعرفي «{article.title}» بنجاح.')
            return redirect('assistant:kb_manage')

    return render(request, 'assistant/kb_article_edit.html', {
        'article': article,
        'categories': KnowledgeArticle.KnowledgeCategory.choices,
        'roles_choices': User.Roles.choices,
        'sample_questions_text': '\n'.join(article.sample_questions or []),
    })


@login_required
@require_POST
def kb_article_toggle(request, pk):
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل حالة مقالات المساعد الذكي.")

    article = get_object_or_404(KnowledgeArticle, pk=pk)
    article.is_active = not article.is_active
    article.updated_by = request.user
    article.save(update_fields=['is_active', 'updated_by', 'updated_at'])
    status_lbl = 'مفعّل' if article.is_active else 'معطّل'
    messages.success(request, f'تم تغيير حالة المقال «{article.title}» إلى: {status_lbl}.')
    return redirect('assistant:kb_manage')


@login_required
@require_POST
def kb_article_delete(request, pk):
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بحذف مقالات المساعد الذكي.")

    article = get_object_or_404(KnowledgeArticle, pk=pk)
    if article.is_builtin:
        messages.warning(request, 'لا يمكن حذف المقالات الأساسية المدمجة بالنظام؛ يمكنك تعطيلها بدلاً من الحذف.')
        return redirect('assistant:kb_manage')

    title = article.title
    article.delete()
    record_audit_log(
        user=request.user,
        action='ASSISTANT_KB_ARTICLE_DELETED',
        target_model='KnowledgeArticle',
        target_id=pk,
        details=f"حذف ({request.user.username}) المقال المعرفي المخصص: {title}",
        request=request,
    )
    messages.success(request, f'تم حذف المقال المعرفي المخصص «{title}» بنجاح.')
    return redirect('assistant:kb_manage')


@login_required
@require_POST
def kb_sync_builtin(request):
    """Safely re-synchronizes built-in encyclopedia entries without deleting custom articles."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بمزامنة قاعدة المعرفة.")

    synced = 0
    for item in BUILTIN_KNOWLEDGE_ARTICLES:
        KnowledgeArticle.objects.update_or_create(
            slug=item['slug'],
            defaults={
                'category': item['category'],
                'priority': item.get('priority', 50),
                'title': item['title'],
                'summary': item['summary'],
                'content': item['content'],
                'keywords': item.get('keywords', ''),
                'sample_questions': item.get('sample_questions', []),
                'action_links': item.get('action_links', []),
                'target_roles': item.get('target_roles', []),
                'is_active': True,
                'is_builtin': True,
            },
        )
        synced += 1
    messages.success(request, f'تمت مزامنة وتحديث ({synced}) مقالاً معرفياً أساسياً بنجاح مع الحفاظ على المقالات المخصصة.')
    return redirect('assistant:kb_manage')


@login_required
@require_POST
def kb_gap_attach_to_article(request, msg_id):
    """
    One-click self-learning: attaches an unanswered / poorly-rated user question directly
    to an existing KnowledgeArticle as a sample_question + keywords and marks the gap resolved!
    """
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتدريب قاعدة معرفة المساعد الذكي.")

    bot_msg = get_object_or_404(
        AssistantMessage,
        pk=msg_id,
        sender=AssistantMessage.SenderType.ASSISTANT,
    )
    article_id = request.POST.get('article_id', '').strip()
    if not article_id.isdigit():
        messages.error(request, 'يرجى اختيار المقال المعرفي المستهدف لربط السؤال به.')
        return redirect('/assistant/manage/?tab=gaps')

    article = get_object_or_404(KnowledgeArticle, pk=int(article_id))
    prev_user_msg = (
        AssistantMessage.objects.filter(
            conversation=bot_msg.conversation,
            sender=AssistantMessage.SenderType.USER,
            pk__lt=bot_msg.pk,
        )
        .order_by('-pk')
        .first()
    )
    question_text = (prev_user_msg.content if prev_user_msg else request.POST.get('question_text', '')).strip()
    if not question_text:
        messages.error(request, 'لم يُعثر على نص السؤال المرتبط بهذه الفجوة.')
        return redirect('/assistant/manage/?tab=gaps')

    samples = list(article.sample_questions or [])
    if question_text not in samples:
        samples.append(question_text)
        article.sample_questions = samples

    existing_kw = (article.keywords or '').strip()
    existing_kw_parts = [p.strip() for p in existing_kw.split(',') if p.strip()]
    if question_text not in existing_kw_parts and len(question_text) <= 120:
        existing_kw_parts.append(question_text)
    toks, _ = tokenize_arabic(question_text)
    for t in toks[:6]:
        if len(t) >= 3 and t not in existing_kw_parts:
            existing_kw_parts.append(t)
    article.keywords = ', '.join(existing_kw_parts)
    article.updated_by = request.user
    article.save(update_fields=['sample_questions', 'keywords', 'updated_by', 'updated_at'])

    bot_msg.gap_resolved = True
    bot_msg.save(update_fields=['gap_resolved'])

    record_audit_log(
        user=request.user,
        action='ASSISTANT_KB_GAP_LEARNED',
        target_model='KnowledgeArticle',
        target_id=article.pk,
        details=f"درّب ({request.user.username}) المساعد بربط السؤال «{question_text[:80]}» بالمقال: {article.title}",
        request=request,
    )
    messages.success(
        request,
        f'تم تدريب المساعد بنجاح! أُضيف السؤال «{question_text[:60]}» كمرادف ومثال للمقال «{article.title}» وأُغلقت الفجوة.',
    )
    return redirect('/assistant/manage/?tab=gaps')


@login_required
@require_POST
def kb_gap_dismiss(request, msg_id):
    """Marks a knowledge gap item as resolved/dismissed without adding noise to KB."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بإدارة فجوات المساعد الذكي.")

    bot_msg = get_object_or_404(
        AssistantMessage,
        pk=msg_id,
        sender=AssistantMessage.SenderType.ASSISTANT,
    )
    bot_msg.gap_resolved = True
    bot_msg.save(update_fields=['gap_resolved'])
    messages.info(request, 'تم إغلاق سجل الفجوة وإخفاؤه من طابور التحسين.')
    return redirect('/assistant/manage/?tab=gaps')


@login_required
@require_POST
def kb_save_ollama_settings(request):
    """Saves strictly local-only Ollama runtime settings (blocks any external internet URL)."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل إعدادات محرك المساعد الذكي.")

    cfg = AssistantRuntimeSettings.get_solo()
    ollama_enabled = request.POST.get('ollama_enabled') == '1'
    base_url = request.POST.get('ollama_base_url', 'http://127.0.0.1:11434').strip()
    model_name = request.POST.get('ollama_model', 'qwen2.5:7b').strip() or 'qwen2.5:7b'
    use_rag = request.POST.get('ollama_use_grounded_rag') == '1'
    try:
        timeout_sec = max(2, min(int(request.POST.get('ollama_timeout_seconds', '8').strip()), 25))
    except ValueError:
        timeout_sec = 8

    ok_url, err_msg = is_safe_local_ollama_url(base_url)
    if not ok_url:
        messages.error(request, err_msg)
        return redirect('/assistant/manage/?tab=engine')

    cfg.ollama_enabled = ollama_enabled
    cfg.ollama_base_url = base_url
    cfg.ollama_model = model_name
    cfg.ollama_timeout_seconds = timeout_sec
    cfg.ollama_use_grounded_rag = use_rag
    cfg.updated_by = request.user
    cfg.save()

    record_audit_log(
        user=request.user,
        action='ASSISTANT_LOCAL_ENGINE_SETTINGS_UPDATED',
        target_model='AssistantRuntimeSettings',
        target_id=cfg.pk,
        details=f"حدّث ({request.user.username}) إعدادات المحرك المحلي: Ollama={'مفعّل' if ollama_enabled else 'معطّل'} ({base_url} / {model_name})",
        request=request,
    )
    mode_lbl = f'الوضع الهجين المحلي (الموسوعة + Ollama المحلي: {model_name})' if ollama_enabled else 'المحرك المعرفي المحلي 100% (بدون نماذج خارجية)'
    messages.success(request, f'تم حفظ إعدادات محرك المساعد الذكي بنجاح — الوضع النشط الآن: {mode_lbl}.')
    return redirect('/assistant/manage/?tab=engine')


@login_required
@require_POST
def kb_test_ollama_connection(request):
    """Tests connectivity strictly against the configured local / private-LAN Ollama server."""
    if not _is_kb_manager(request.user):
        return HttpResponseForbidden("غير مصرح لك بفحص اتصال خادم Ollama المحلي.")

    cfg = AssistantRuntimeSettings.get_solo()
    test_url = request.POST.get('ollama_base_url', '').strip() or cfg.ollama_base_url
    res = check_ollama_health(test_url, timeout=3.0)
    if res['ok']:
        models_str = '، '.join(res['models'][:8]) if res['models'] else 'لا توجد نماذج محمّلة بعد (شغّل ollama pull qwen2.5:7b)'
        messages.success(request, f'تم الاتصال بخادم Ollama المحلي بنجاح على ({test_url})! النماذج المتوفرة محلياً: {models_str}.')
    else:
        messages.warning(request, res['error'])
    return redirect('/assistant/manage/?tab=engine')
