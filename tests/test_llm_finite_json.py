import json
import unittest

from iskra.llm.router import RouterProvider


class TestFiniteLLMJson(unittest.TestCase):
    def test_nonfinite_numbers_are_rejected(self):
        router = RouterProvider()
        for value in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(value=value):
                self.assertIsNone(router.clean_json('{"x":' + value + '}'))

    def test_recovery_and_finite_values(self):
        router = RouterProvider()
        for value in ("1.25", "0", '"NaN"'):
            with self.subTest(value=value):
                raw = '{"x":' + value + '}'
                self.assertEqual(json.loads(router.clean_json(raw)), json.loads(raw))
        self.assertEqual(json.loads(router.clean_json('{"x":NaN} {"ok":true}')), {"ok": True})
