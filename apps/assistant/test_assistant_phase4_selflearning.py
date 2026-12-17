"""
Phase 4 Verification Suite — Self-Learning Gap Closure & Strictly Local-Only Ollama RAG:
1. End-to-End One-Click Self-Learning (Unanswered question -> Attach to Article -> Immediately Learned!)
2. Gap Auto-Resolution on New Article Creation & Explicit Gap Dismissal
3. Strict Local-Network SSRF Guard (Allows 127.0.0.1 / localhost / RFC-1918 LAN; Blocks ALL External Internet URLs)
4. Grounded Local Ollama RAG Mode + Zero-Downtime Automatic Fallback when Ollama is Stopped/Unreachable
5. Strict RBAC Enforcement (ADMIN / IT_DIRECTOR Only) across All New Endpoints
"""
import io
import json
from unittest.mock import patch
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.assistant.engine import ask_assistant, ensure_kb_seeded, generate_assistant_reply
from apps.assistant.local_ollama import is_safe_local_ollama_url
from apps.assistant.models import AssistantMessage, AssistantRuntimeSettings, KnowledgeArticle


class _DummyHttpResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SmartAssistantPhase4SelfLearningAndLocalOllamaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_kb_seeded()
        cls.admin = User.objects.create_user(
            username='admin_p4_sl', password='TestPassword123!', role='ADMIN',
        )
        cls.uni_user = User.objects.create_user(
            username='uni_p4_sl', password='TestPassword123!', role='UNIVERSITY_PRESIDENT',
        )

    def test_one_click_gap_attach_teaches_assistant_immediately(self):
        # 1. Ask an out-of-vocabulary custom question not in KB -> produces low-confidence gap
        weird_q = 'زحل المريخ المدار الفضائي كود 9988'
        r1 = ask_assistant(self.uni_user, weird_q)
        self.assertLess(r1['confidence'], 0.55)
        gap_msg = AssistantMessage.objects.get(pk=r1['message_id'])
        self.assertFalse(gap_msg.gap_resolved)

        # 2. Verify it shows up in Admin Gaps Queue
        c_admin = Client()
        c_admin.force_login(self.admin)
        resp_gaps = c_admin.get('/assistant/manage/?tab=gaps')
        self.assertEqual(resp_gaps.status_code, 200)
        self.assertIn(weird_q, resp_gaps.content.decode('utf-8'))

        # 3. Admin performs One-Click Learn (Attach to an existing KnowledgeArticle)
        target_art = KnowledgeArticle.objects.get(slug='caqa-about-yemen')
        resp_attach = c_admin.post(
            f'/assistant/manage/gap/{gap_msg.pk}/attach/',
            {'article_id': target_art.pk},
        )
        self.assertEqual(resp_attach.status_code, 302)

        gap_msg.refresh_from_db()
        target_art.refresh_from_db()
        self.assertTrue(gap_msg.gap_resolved)
        self.assertIn(weird_q, target_art.sample_questions)

        # 4. Ask the EXACT same question again -> assistant now nails it with high confidence!
        r2 = generate_assistant_reply(self.uni_user, weird_q)
        self.assertGreaterEqual(r2['confidence'], 0.85)
        self.assertEqual(r2['matched_articles'][0].slug, target_art.slug)

    def test_gap_auto_resolves_on_create_and_on_dismiss(self):
        c_admin = Client()
        c_admin.force_login(self.admin)

        r_a = ask_assistant(self.uni_user, 'استفسار فجوة غامض رقم 101')
        msg_a = AssistantMessage.objects.get(pk=r_a['message_id'])

        # Auto-resolve via create article with gap_msg_id
        c_admin.post('/assistant/manage/create/', {
            'title': 'دليل الاستفسار رقم 101',
            'category': 'FAQ',
            'summary': 'خلاصة الدليل 101',
            'content': 'تفاصيل كاملة للاستفسار 101',
            'keywords': 'استفسار 101',
            'gap_msg_id': str(msg_a.pk),
        })
        msg_a.refresh_from_db()
        self.assertTrue(msg_a.gap_resolved)

        # Explicit dismiss
        r_b = ask_assistant(self.uni_user, 'ضوضاء اختبارية 202')
        msg_b = AssistantMessage.objects.get(pk=r_b['message_id'])
        resp_dis = c_admin.post(f'/assistant/manage/gap/{msg_b.pk}/dismiss/')
        self.assertEqual(resp_dis.status_code, 302)
        msg_b.refresh_from_db()
        self.assertTrue(msg_b.gap_resolved)

    def test_strict_local_only_ollama_ssrf_guard(self):
        # Allowed local / private LAN URLs
        for good_url in (
            'http://127.0.0.1:11434',
            'http://localhost:11434',
            'http://192.168.1.25:11434',
            'http://10.10.0.5:11434',
        ):
            ok, _ = is_safe_local_ollama_url(good_url)
            self.assertTrue(ok, f'Should allow local URL: {good_url}')

        # Blocked public internet / cloud / non-HTTP URLs
        for bad_url in (
            'https://api.openai.com/v1',
            'https://generativelanguage.googleapis.com',
            'http://8.8.8.8:11434',
            'http://example.com:11434',
            'file:///etc/passwd',
        ):
            ok, _ = is_safe_local_ollama_url(bad_url)
            self.assertFalse(ok, f'MUST block external URL: {bad_url}')

        # Admin endpoint also rejects external URL and refuses to save it
        c_admin = Client()
        c_admin.force_login(self.admin)
        resp = c_admin.post('/assistant/manage/ollama-settings/', {
            'ollama_enabled': '1',
            'ollama_base_url': 'https://api.openai.com',
            'ollama_model': 'gpt-4',
            'ollama_timeout_seconds': '8',
        })
        self.assertEqual(resp.status_code, 302)
        cfg = AssistantRuntimeSettings.get_solo()
        self.assertFalse(cfg.ollama_enabled)
        self.assertEqual(cfg.ollama_base_url, 'http://127.0.0.1:11434')

    def test_local_ollama_rag_success_and_zero_downtime_fallback(self):
        cfg = AssistantRuntimeSettings.get_solo()
        cfg.ollama_enabled = True
        cfg.ollama_base_url = 'http://127.0.0.1:11434'
        cfg.ollama_model = 'qwen2.5:7b'
        cfg.save()

        # Case A: Local Ollama running -> returns grounded refined Arabic answer
        mock_payload = json.dumps({
            'message': {
                'content': '### إجابة منسّقة محلياً عبر Ollama\nيصدر القرار الجمهوري رقم (210) لسنة 2009م لإنشاء مجلس الاعتماد الأكاديمي.'
            }
        }).encode('utf-8')
        with patch('urllib.request.urlopen', return_value=_DummyHttpResponse(mock_payload)):
            res_ok = generate_assistant_reply(self.uni_user, 'ما هو مجلس الاعتماد الأكاديمي في اليمن؟')
            self.assertEqual(res_ok['engine_mode'], 'LOCAL_OLLAMA_RAG')
            self.assertIn('210', res_ok['answer'])

        # Case B: Local Ollama unreachable / stopped -> seamless automatic fallback to deterministic local engine!
        with patch('urllib.request.urlopen', side_effect=OSError('Connection refused')):
            res_fb = generate_assistant_reply(self.uni_user, 'ما هو مجلس الاعتماد الأكاديمي في اليمن؟')
            self.assertEqual(res_fb['engine_mode'], 'LOCAL_DETERMINISTIC')
            self.assertGreaterEqual(res_fb['confidence'], 0.85)
            self.assertIn('210', res_fb['answer'])

    def test_rbac_blocks_non_admin_from_phase4_endpoints(self):
        c_uni = Client()
        c_uni.force_login(self.uni_user)
        r_msg = ask_assistant(self.uni_user, 'سؤال اختباري للصلاحيات')
        msg_id = r_msg['message_id']

        for url in (
            f'/assistant/manage/gap/{msg_id}/attach/',
            f'/assistant/manage/gap/{msg_id}/dismiss/',
            '/assistant/manage/ollama-settings/',
            '/assistant/manage/ollama-test/',
        ):
            with self.subTest(url=url):
                resp = c_uni.post(url, {})
                self.assertEqual(resp.status_code, 403)
