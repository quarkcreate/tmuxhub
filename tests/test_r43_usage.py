import json
import unittest

import util


class Usage43Test(unittest.TestCase):
    def setUp(self):
        self.u = util.load_module(util.ROOT / "hubusage.py")
        self.u.CACHE.clear()

    def test_deepseek_missing_total_balance_is_not_zero(self):
        r = self.u.query_balance("deepseek", "sk-x", "https://api.deepseek.com/anthropic",
                                 http_get=lambda *a, **k: {"balance_infos": [{"currency": "CNY"}]})
        self.assertFalse(r["available"])
        self.assertNotIn("remaining", r)
        self.assertIn("total_balance", r["reason"])

    def test_glm_limits_normalized_to_remaining_buckets(self):
        payload = {"code": 200, "data": {"level": "pro", "limits": [
            {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 22,
             "nextResetTime": 1781448954156},
            {"type": "TOKENS_LIMIT", "unit": 6, "number": 1, "percentage": 25,
             "nextResetTime": 1781779923998},
            {"type": "TIME_LIMIT", "usage": 1000, "remaining": 1000, "percentage": 0},
        ]}}
        r = self.u.query_balance("glm", "sk-glm", None, http_get=lambda *a, **k: payload)
        self.assertTrue(r["available"])
        self.assertTrue(r["subscription"])
        self.assertEqual(len(r["buckets"]), 2)
        self.assertEqual([b["remaining"] for b in r["buckets"]], [78.0, 75.0])
        self.assertEqual([b["window"] for b in r["buckets"]], ["5 小时", "7 天"])
        self.assertEqual(r["buckets"][0]["reset"], 1781448954156)
        self.assertNotIn("undefined", json.dumps(r))
        self.assertNotIn("sk-glm", json.dumps(r))

    def test_glm_missing_percentage_is_unknown_not_zero(self):
        payload = {"data": {"limits": [{"type": "TOKENS_LIMIT", "unit": 3, "number": 5}]}}
        r = self.u.query_balance("glm", "k", None, http_get=lambda *a, **k: payload)
        self.assertTrue(r["available"])
        self.assertIsNone(r["buckets"][0]["remaining"])

    def test_balance_cache_distinguishes_changed_key(self):
        calls = []

        def fake(url, headers, timeout=5):
            calls.append(headers)
            return {"balance_infos": [{"total_balance": len(calls), "currency": "CNY"}]}
        a = self.u.query_balance("deepseek", "key-a", None, http_get=fake)
        b = self.u.query_balance("deepseek", "key-b", None, http_get=fake)
        self.assertEqual((a["remaining"], b["remaining"]), (1.0, 2.0))
        self.assertEqual(len(calls), 2)
        self.u.query_balance("deepseek", "key-a", None, http_get=fake)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("key-a", repr(self.u.CACHE))


if __name__ == "__main__":
    unittest.main()
