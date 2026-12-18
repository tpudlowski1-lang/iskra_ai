import unittest
from unittest.mock import Mock, patch

from iskra.llm.router import RouterProvider


class TestMalformedProviderEnvelope(unittest.TestCase):
    def test_retry_after_null_envelope(self):
        self._assert_retry(None)

    def test_retry_after_invalid_content(self):
        for content in (None, '', '  \t', 42, [], {}):
            with self.subTest(content=content):
                self._assert_retry(content, envelope=False)

    def _assert_retry(self, content, envelope=True):
        for provider in ("openai", "deepseek", "gemini"):
            with self.subTest(provider=provider):
                bad = Mock(ok=True)
                bad.json.return_value = None if envelope else (
                    {"candidates": [{"content": {"parts": [{"text": content}]}}]}
                    if provider == "gemini"
                    else {"choices": [{"message": {"content": content}}]}
                )
                good = Mock(ok=True)
                good.json.return_value = (
                    {"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]}
                    if provider == "gemini"
                    else {"choices": [{"message": {"content": '{"ok":true}'}}]}
                )
                with patch.dict("os.environ", {
                    "OPENAI_API_KEY": "test", "DEEPSEEK_API_KEY": "test",
                    "GEMINI_API_KEY": "test", "GEMINI_MODEL": "test",
                }, clear=True), patch("iskra.llm.router.requests.post",
                    side_effect=[bad, good]) as post, patch("iskra.llm.router.time.sleep"):
                    router = RouterProvider()
                    self.assertEqual(router.providers[provider]("test"), '{"ok":true}')
                    self.assertEqual(post.call_count, 2)
