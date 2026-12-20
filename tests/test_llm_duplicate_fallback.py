import unittest
from unittest.mock import Mock, patch

from iskra.llm.router import RouterProvider


class TestDuplicateFallback(unittest.TestCase):
    def test_each_allowed_provider_called_once(self):
        with patch.dict("os.environ", {
            "LLM_PROVIDER": "deepseek",
            "LLM_FALLBACK_PROVIDERS": "openai,deepseek,openai,gemini,gemini",
            "LLM_ALLOWED_PROVIDERS": "deepseek,openai,gemini",
        }, clear=True):
            router = RouterProvider()
            calls = []
            for name in router.providers:
                router.providers[name] = Mock(
                    side_effect=lambda prompt, name=name: calls.append(name)
                )
            self.assertIsNone(router.generate("test"))
            self.assertEqual(calls, ["deepseek", "openai", "gemini"])
            calls.clear()
            self.assertIsNone(router.generate("test", allowed_providers=["openai"]))
            self.assertEqual(calls, ["openai"])
