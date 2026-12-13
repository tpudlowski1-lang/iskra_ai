import unittest
from unittest.mock import Mock, patch

from iskra.llm import router


class DuplicateFallbackTests(unittest.TestCase):
    def test_duplicate_fallback_is_called_once(self):
        env = {"LLM_PROVIDER": "openai",
               "LLM_FALLBACK_PROVIDERS": "deepseek, DEEPSEEK, openai, gemini",
               "LLM_ALLOWED_PROVIDERS": "openai,deepseek,gemini"}
        with patch.dict(router.os.environ, env, clear=True):
            instance = router.RouterProvider()
            calls = []
            def provider(name, result):
                def run(prompt):
                    calls.append(name)
                    return result
                return Mock(side_effect=run)
            instance.providers = {
                "openai": provider("openai", None),
                "deepseek": provider("deepseek", None),
                "gemini": provider("gemini", '{"ok": true}'),
            }
            self.assertEqual(instance.generate("test"), '{"ok": true}')
            self.assertEqual(calls, ["openai", "deepseek", "gemini"])
            calls.clear()
            self.assertIsNone(instance.generate("test", allowed_providers=["deepseek"]))
            self.assertEqual(calls, ["deepseek"])
