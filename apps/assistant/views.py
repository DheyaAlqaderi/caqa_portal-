"""
CAQA Smart Assistant — Views & Authenticated JSON API Endpoints
واجهة الـ API الآمنة للمساعد الذكي (محصورة بالمستخدمين المسجلين ومعزولة لكل حساب)
"""
import json
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from apps.assistant.engine import (
    ROLE_HOME_HUBS,
    ask_assistant,
    ensure_kb_seeded,
    get_quick_prompts_for_user,
    get_smart_autocomplete_suggestions,
)
from apps.assistant.models import AssistantConversation, AssistantMessage, KnowledgeArticle


@login_required
def assistant_chat_page(request):
    """Full-page interactive Smart Assistant workspace with conversation history sidebar."""
    ensure_kb_seeded()
    user = request.user
    conv_qs = AssistantConversation.objects.filter(user=user).order_by('-updated_at')
    active_conv_id = request.GET.get('conv')
    active_conv = None
    if active_conv_id and str(active_conv_id).isdigit():
        active_conv = conv_qs.filter(pk=int(active_conv_id)).first()
    if active_conv is None:
        active_conv = conv_qs.filter(is_active=True).first() or conv_qs.first()

    hub_label, hub_url = ROLE_HOME_HUBS.get(user.role, ('لوحة التحكم الرئيسية', '/'))
    categories = KnowledgeArticle.KnowledgeCategory.choices

    return render(request, 'assistant/chat_page.html', {
        'conversations': conv_qs[:25],
        'active_conv': active_conv,
        'quick_prompts': get_quick_prompts_for_user(user),
        'home_hub_label': hub_label,
        'home_hub_url': hub_url,
        'kb_categories': categories,
        'total_kb_articles': KnowledgeArticle.objects.filter(is_active=True).count(),
    })


def _parse_json_or_post(request) -> dict:
    if request.content_type and 'application/json' in request.content_type:
        try:
            data = json.loads(request.body.decode('utf-8') or '{}')
            if isinstance(data, dict):
                return data
        except (ValueError, UnicodeDecodeError):
            return {}
    return request.POST.dict()


@login_required
@require_GET
def api_bootstrap(request):
    """
    Returns personalized greeting, role-specific quick prompts, and the user's
    latest active conversation messages (strictly scoped to request.user).
    """
    ensure_kb_seeded()
    user = request.user
    display_name = user.get_full_name() or user.username
    role_label = user.get_role_display()
    hub_label, hub_url = ROLE_HOME_HUBS.get(user.role, ('لوحة التحكم الرئيسية', '/'))

    req_conv_id = request.GET.get('conversation_id')
    conv = None
    if req_conv_id and str(req_conv_id).isdigit():
        conv = AssistantConversation.objects.filter(pk=int(req_conv_id), user=user).first()
    if conv is None:
        conv = (
            AssistantConversation.objects.filter(user=user, is_active=True)
            .order_by('-updated_at')
            .first()
        )
    history = []
    if conv:
        for m in conv.messages.order_by('created_at', 'pk')[:50]:
            history.append({
                'id': m.pk,
                'sender': m.sender,
                'content': m.content,
                'detected_intent': m.detected_intent,
                'suggested_links': m.suggested_links or [],
                'was_helpful': m.was_helpful,
                'created_at': m.created_at.strftime('%H:%M'),
            })

    return JsonResponse({
        'ok': True,
        'user_name': display_name,
        'role_label': role_label,
        'greeting': f'مرحباً {display_name}، أنا المساعد الذكي لبوابة مجلس الاعتماد الأكاديمي (CAQA). كيف يمكنني مساعدتك اليوم؟',
        'home_hub': {'label': hub_label, 'url': hub_url},
        'quick_prompts': get_quick_prompts_for_user(user),
        'conversation_id': conv.pk if conv else None,
        'messages': history,
    })


@login_required
@require_POST
def api_ask(request):
    """
    Accepts a natural-language Arabic/English question from the authenticated user,
    runs the hybrid NLP + Live Role-Aware DB engine, persists history, and returns JSON.
    """
    payload = _parse_json_or_post(request)
    question = str(payload.get('question', '')).strip()
    conversation_id = payload.get('conversation_id')

    if not question:
        return JsonResponse(
            {'ok': False, 'error': 'يرجى إدخال نص السؤال أولاً.'},
            status=400,
        )
    if len(question) > 1500:
        return JsonResponse(
            {'ok': False, 'error': 'نص السؤال طويل جداً (الحد الأقصى 1500 حرف).'},
            status=400,
        )

    try:
        conv_id_int = int(conversation_id) if conversation_id not in (None, '', 'null') else None
    except (TypeError, ValueError):
        conv_id_int = None

    result = ask_assistant(
        user=request.user,
        question=question,
        conversation_id=conv_id_int,
    )
    return JsonResponse(result)


@login_required
@require_POST
def api_new_conversation(request):
    """Archives current active conversations for request.user and starts a fresh session."""
    AssistantConversation.objects.filter(user=request.user, is_active=True).update(is_active=False)
    conv = AssistantConversation.objects.create(
        user=request.user,
        title='محادثة مع المساعد الذكي',
        is_active=True,
    )
    return JsonResponse({
        'ok': True,
        'conversation_id': conv.pk,
        'quick_prompts': get_quick_prompts_for_user(request.user),
    })


@login_required
@require_POST
def api_feedback(request, message_id):
    """Records helpful/unhelpful feedback strictly for an AssistantMessage owned by request.user."""
    msg = get_object_or_404(
        AssistantMessage,
        pk=message_id,
        conversation__user=request.user,
        sender=AssistantMessage.SenderType.ASSISTANT,
    )
    payload = _parse_json_or_post(request)
    raw_val = payload.get('helpful')
    if raw_val in (True, 'true', '1', 1):
        msg.was_helpful = True
    elif raw_val in (False, 'false', '0', 0):
        msg.was_helpful = False
    else:
        return JsonResponse({'ok': False, 'error': 'قيمة التقييم غير صالحة.'}, status=400)
    msg.save(update_fields=['was_helpful'])
    return JsonResponse({'ok': True, 'message_id': msg.pk, 'was_helpful': msg.was_helpful})


@login_required
@require_GET
def api_suggest(request):
    """Live smart Arabic autocomplete suggestions (KB + comparisons + user's own live codes)."""
    raw_q = request.GET.get('q', '').strip()
    suggestions = get_smart_autocomplete_suggestions(request.user, raw_q, limit=6)
    return JsonResponse({'ok': True, 'suggestions': suggestions})
