import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from analytics.metrics import check_secondary_limit, parse_outcome_value_from_text


class TestMetrics(unittest.TestCase):
    def test_secondary_operators(self):
        self.assertTrue(check_secondary_limit(10.0, "<=", 10.0))
        self.assertFalse(check_secondary_limit(10.01, "<=", 10.0))
        self.assertTrue(check_secondary_limit(94.0, ">=", 94.0))
        self.assertFalse(check_secondary_limit(93.99, ">=", 94.0))
        self.assertIsNone(check_secondary_limit(None, "<=", 10.0))

    def test_parse_outcome_value_from_text(self):
        q = "The signed contribution terms published and effective on 2026-12-15 are $22 per qualifying unit for ad_09 and $25 for ad_11."
        self.assertEqual(parse_outcome_value_from_text(q, "ad_09"), 22.0)
        self.assertEqual(parse_outcome_value_from_text(q, "ad_11"), 25.0)

        reason_ok = "Signed account finance terms for this full $135 booking. Contribution is $9.20 per qualifying order."
        self.assertEqual(parse_outcome_value_from_text(reason_ok, "ad_101"), 9.2)

        reason_bad = "Next-cycle finance revision: contribution $11.45 before incentive. Not approved for the current booking."
        self.assertIsNone(parse_outcome_value_from_text(reason_bad, "ad_101"))


if __name__ == "__main__":
    unittest.main()
