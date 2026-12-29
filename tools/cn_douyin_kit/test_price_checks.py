"""Run with python -m unittest tools/cn_douyin_kit/test_price_checks.py."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from qc_gate import check_spec  # noqa: E402


def sample():
    return {
        "static_price_screens": [{"seg": "A", "screens": [
            {"dur": 1, "big_text": "0元"},
            {"ratio": 0.5, "big_text": "8,600", "unit": "元起"},
            {"big_text": "2000", "unit": "单位"},
        ]}],
        "captions": [
            {"start": 0, "end": 1.05, "segments": [{"text": "0元"}]},
            {"start": 1.1, "end": 2.8, "segments": [{"text": "1000单位"}, {"text": "￥８６００"}]},
            {"start": 3, "end": 4, "segments": [{"text": "2000单位"}]},
        ],
        "caption_suppress_ranges": [{"seg": "A"}],
    }


class PriceChecks(unittest.TestCase):
    def setUp(self):
        self.spec = sample()
        self.timeline = {"A": (0, 4)}

    def check(self):
        return check_spec(self.spec, self.timeline)

    def test_legacy_and_boundaries(self):
        self.assertTrue(check_spec({}, {})["passed"])
        self.assertTrue(self.check()["passed"])
        self.assertEqual(len(self.check()["price_matches"]), 2)
        self.assertEqual(self.check()["price_warnings"], [])

    def test_hidden_conflict(self):
        self.spec["static_price_screens"][0]["screens"][1]["big_text"] = "6800"
        self.assertFalse(self.check()["passed"])
        self.assertIn("8600", self.check()["price_errors"][0])

    def test_fact(self):
        self.spec["business_facts"] = [{"card": 0, "screen": 1, "amount_yuan": 8600}]
        self.assertTrue(self.check()["passed"])
        self.spec["business_facts"][0]["amount_yuan"] = 6800
        self.assertFalse(self.check()["passed"])
        self.spec["static_price_screens"] = []
        self.assertFalse(self.check()["passed"])

    def test_missing(self):
        self.spec["captions"] = []
        self.assertTrue(self.check()["passed"])
        self.assertTrue(self.check()["price_warnings"])
        self.spec["business_facts"] = [{"card": 0, "screen": 1, "amount_yuan": 8600}]
        self.assertFalse(self.check()["passed"])

    def test_no_map(self):
        self.timeline.clear()
        self.assertTrue(self.check()["price_warnings"])
        self.assertFalse(self.check()["price_matches"])

    def test_card_policy(self):
        self.spec["max_core_cards"] = 0
        self.assertTrue(self.check()["passed"])
        self.spec["strict_cards"] = True
        self.assertFalse(self.check()["passed"])
        self.spec["max_core_cards"] = 1
        self.assertTrue(self.check()["passed"])
        self.spec["caption_suppress_ranges"] = []
        self.assertFalse(self.check()["passed"])

    def test_compliance_profiles_and_relaxed_sample(self):
        spec = {
            "captions": [{"start": 0, "end": 2, "segments": [{"text": "这是国家级推荐方案"}]}],
        }
        # Default profile is "none" -> passes
        self.assertTrue(check_spec(spec, {})["passed"])
        # general_ad catches "国家级"
        spec["compliance_profile"] = "general_ad"
        res_strict = check_spec(spec, {})
        self.assertFalse(res_strict["passed"])
        self.assertTrue(res_strict["banned_hits"])
        # allow_words exempts specific phrases
        spec["allow_words"] = ["国家级"]
        self.assertTrue(check_spec(spec, {})["passed"])
        # relaxed_sample downgrades banned hits to warnings
        spec["allow_words"] = []
        spec["relaxed_sample"] = True
        res_relaxed = check_spec(spec, {})
        self.assertTrue(res_relaxed["passed"])
        self.assertTrue(res_relaxed["compliance_warnings"])


if __name__ == "__main__":
    unittest.main()
