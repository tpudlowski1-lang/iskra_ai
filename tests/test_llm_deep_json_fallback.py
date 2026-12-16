import json
import sys
import unittest

from iskra.llm.router import RouterProvider


class DeepJSONFallbackTest(unittest.TestCase):
    def test_deep_json(self):
        depth = sys.getrecursionlimit() * 20
        bad = '{"a":' + '[' * depth + '0' + ']' * depth + '}'
        router = RouterProvider()
        self.assertIsNone(router.clean_json(bad))
        self.assertEqual(json.loads(router.clean_json(bad + ' {"ok":true}')), {"ok": True})

    @unittest.skipUnless(getattr(sys, "get_int_max_str_digits", lambda: 0)(), "integer conversion limit disabled")
    def test_oversized_integer(self):
        bad = '{"a":' + '9' * (sys.get_int_max_str_digits() + 1) + '}'
        router = RouterProvider()
        self.assertIsNone(router.clean_json(bad))
        self.assertEqual(json.loads(router.clean_json(bad + ' {"ok":true}')), {"ok": True})
