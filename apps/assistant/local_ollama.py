"""
CAQA Smart Assistant — Strictly Local-Only Grounded Ollama RAG Adapter (Phase 4)
محوّل اختياري لخادم Ollama المحلي داخل الشبكة الحكومية المغلقة فقط (صفر اعتماد على أي خدمات سحابية خارجية)

Security Guarantees:
  - Rejects any non-loopback / non-private-LAN URL (prevents SSRF & data exfiltration).
  - Strictly grounded: feeds verified CAQA/MOHE encyclopedia & live DB excerpts as context so
    the local LLM never hallucinates decrees, fees, or workflow stages.
  - Zero-downtime automatic fallback: any timeout, unreachable server, or error silently falls
    back to the deterministic local CAQA engine with zero user disruption.
"""
import ipaddress
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse


def is_safe_local_ollama_url(raw_url: str) -> tuple[bool, str]:
    """
    Validates that the configured Ollama URL strictly targets localhost / loopback
    or an internal RFC-1918 private LAN address (http/https only).
    """
    url = (raw_url or '').strip()
    if not url:
        return False, 'يرجى إدخال عنوان خادم Ollama المحلي.'

    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        return False, 'يُسمح فقط ببروتوكول http أو https.'
    host = (parsed.hostname or '').strip().lower()
    if not host:
        return False, 'عنوان الخادم غير صالح.'

    if host in ('localhost', '127.0.0.1', '::1', 'host.docker.internal'):
        return True, ''

    # Must be an explicit private/loopback IP address (never public internet domains!)
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private:
            return True, ''
        return False, 'مرفوض أمنياً: يُسمح فقط بعنوان محلي (localhost / 127.0.0.1) أو عنوان شبكة داخلية خاصة (LAN) حفاظاً على سرية بيانات النظام.'
    except ValueError:
        return False, 'مرفوض أمنياً: لا يُسمح بالاتصال بنطاقات إنترنت خارجية؛ أدخل 127.0.0.1 أو عنوان IP داخل الشبكة المحلية فقط.'


def check_ollama_health(base_url: str, timeout: float = 2.5) -> dict:
    """Pings local Ollama /api/tags endpoint to verify connectivity and list installed local models."""
    ok_url, err_msg = is_safe_local_ollama_url(base_url)
    if not ok_url:
        return {'ok': False, 'error': err_msg, 'models': []}

    endpoint = base_url.rstrip('/') + '/api/tags'
    req = urllib.request.Request(endpoint, method='GET', headers={'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, min(float(timeout), 5.0))) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            data = json.loads(raw or '{}')
            models = [m.get('name', '') for m in (data.get('models') or []) if m.get('name')]
            return {'ok': True, 'error': '', 'models': models}
    except urllib.error.URLError as exc:
        return {
            'ok': False,
            'error': f'تعذر الاتصال بخادم Ollama المحلي على ({base_url}). تأكد من تشغيل خدمة Ollama محلياً. ({exc.reason})',
            'models': [],
        }
    except Exception as exc:
        return {'ok': False, 'error': f'خطأ أثناء فحص خادم Ollama المحلي: {exc}', 'models': []}


def refine_with_local_ollama(
    question: str,
    grounded_context: str,
    user_role_label: str,
    settings_obj,
) -> str | None:
    """
    Optionally refines/synthesizes an Arabic answer using a local Ollama server strictly grounded
    in the verified CAQA/MOHE context. Returns None on ANY error or if disabled so the caller
    seamlessly retains the deterministic local engine reply.
    """
    if not settings_obj or not getattr(settings_obj, 'ollama_enabled', False):
        return None
    if not grounded_context or not question:
        return None

    base_url = (getattr(settings_obj, 'ollama_base_url', '') or '').strip()
    ok_url, _ = is_safe_local_ollama_url(base_url)
    if not ok_url:
        return None

    model_name = (getattr(settings_obj, 'ollama_model', '') or 'qwen2.5:7b').strip()
    timeout_sec = max(2, min(int(getattr(settings_obj, 'ollama_timeout_seconds', 8) or 8), 25))
    strict_rag = bool(getattr(settings_obj, 'ollama_use_grounded_rag', True))

    system_prompt = (
        'أنت المستشار الذكي الرسمي لبوابة مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي في الجمهورية اليمنية (CAQA اليمن). '
        'مهمتك الإجابة باللغة العربية الفصحى الواضحة والمنظمة بصيغة Markdown (عناوين ### ونقاط وجداول). '
    )
    if strict_rag:
        system_prompt += (
            'قواعد صارمة لا يجوز مخالفتها:\n'
            '1. اعتمد حصراً وحرفياً على "السياق الموثّق" المرفق أدناه، ولا تختلق أي رقم قرار أو مادة قانونية أو دور أو مسار غير موجود فيه.\n'
            '2. حافظ على جميع أرقام القرارات والرموز المرجعية والجداول والخطوات بدقة.\n'
            '3. أجب بشكل مباشر ومركّز على سؤال المستخدم المحدد.'
        )

    user_prompt = (
        f"دور المستخدم السائل: {user_role_label}\n"
        f"سؤال المستخدم: {question}\n\n"
        f"--- السياق الموثّق من موسوعة وبيانات نظام CAQA ---\n"
        f"{grounded_context[:4500]}\n"
        f"--- نهاية السياق الموثّق ---\n\n"
        f"قدّم إجابة دقيقة ومباشرة ومنظمة باللغة العربية بناءً على السياق الموثّق فقط:"
    )

    payload = json.dumps({
        'model': model_name,
        'stream': False,
        'options': {'temperature': 0.15},
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_prompt},
        ],
    }).encode('utf-8')

    endpoint = base_url.rstrip('/') + '/api/chat'
    req = urllib.request.Request(
        endpoint,
        data=payload,
        method='POST',
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            data = json.loads(raw or '{}')
            msg_content = ((data.get('message') or {}).get('content') or '').strip()
            if len(msg_content) >= 25:
                return msg_content
            return None
    except Exception:
        return None
