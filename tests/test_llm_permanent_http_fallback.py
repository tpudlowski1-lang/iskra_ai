"""Offline regression coverage for provider HTTP retry policy."""
import json
import unittest
from unittest.mock import Mock, patch

from iskra.llm import router


class PermanentHTTPFallbackTests(unittest.TestCase):
    def test_http_retry_policy(self):
        for provider in ("openai", "deepseek", "gemini"):
            for status, expected in ((400, 1), (401, 1), (403, 1),
                                     (404, 1), (408, 2), (429, 2), (503, 2)):
                with self.subTest(provider=provider, status=status):
                    env = {"LLM_PROVIDER": provider,
                           "LLM_FALLBACK_PROVIDERS": "",
                           "LLM_ALLOWED_PROVIDERS": provider,
                           "OPENAI_API_KEY": "synthetic",
                           "DEEPSEEK_API_KEY": "synthetic",
                           "GEMINI_API_KEY": "synthetic",
                           "GEMINI_MODEL": "synthetic"}
                    response = Mock(ok=False, status_code=status)
                    with patch.dict(router.os.environ, env, clear=True), \
                         patch.object(router.requests, "post", return_value=response) as post, \
                         patch.object(router.time, "sleep") as sleep:
                        self.assertIsNone(router.RouterProvider().generate("test"))
                        self.assertEqual(post.call_count, expected)
                        self.assertEqual(sleep.call_count, expected - 1)

    def test_permanent_error_falls_back_without_sleep(self):
        env = {"LLM_PROVIDER": "openai", "LLM_FALLBACK_PROVIDERS": "deepseek",
               "LLM_ALLOWED_PROVIDERS": "openai,deepseek",
               "OPENAI_API_KEY": "synthetic", "DEEPSEEK_API_KEY": "synthetic"}
        failed = Mock(ok=False, status_code=401)
        success = Mock(ok=True)
        success.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}]}
        with patch.dict(router.os.environ, env, clear=True), \
             patch.object(router.requests, "post", side_effect=[failed, success]) as post, \
             patch.object(router.time, "sleep") as sleep:
            self.assertEqual(json.loads(router.RouterProvider().generate("test")), {"ok": True})
            self.assertEqual(post.call_count, 2)
            sleep.assert_not_called()
