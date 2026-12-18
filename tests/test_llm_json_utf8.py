import json
import unittest

from iskra.llm.router import RouterProvider


class TestLLMJsonUtf8(unittest.TestCase):
    def test_invalid_unicode(self):
        router = RouterProvider()
        for raw in (r'{"x":"\ud800"}', r'{"\udfff":1}', r'{"x":["\udfff"]}'):
            with self.subTest(raw=raw):
                self.assertIsNone(router.clean_json(raw))

    def test_valid_unicode_and_recovery(self):
        router = RouterProvider()
        for raw in (r'{"x":"\ud83d\ude00"}', '{"x":"ไทย żółć"}'):
            with self.subTest(raw=raw):
                result = router.clean_json(raw)
                result.encode("utf-8")
                self.assertEqual(json.loads(result), json.loads(raw))
        self.assertEqual(json.loads(router.clean_json(r'{"x":"\ud800"} {"ok":true}')), {"ok": True})
