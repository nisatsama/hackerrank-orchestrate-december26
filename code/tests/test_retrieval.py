import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from tools.brief_retriever import BriefRetriever
from tools.evidence_retriever import EvidenceRetriever


class TestRetrieval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.briefs = BriefRetriever()
        cls.ret = EvidenceRetriever()

    def test_all_30_briefs_loaded(self):
        for i in range(1, 31):
            cid = f"campaign_{i:02d}"
            self.assertIsNotNone(self.briefs.get_brief(cid), f"Missing brief {cid}")

    def test_as_of_cutoff_excludes_future_secondary_values(self):
        # case_01 has Seattle text ad whose secondary report arrives 2026-06-08 (> as_of 2026-06-05)
        scopes = self.ret.get_case_scopes("case_01")
        self.assertTrue(len(scopes) >= 1)
        # Verify no outcome report returned has reported_on > as_of
        for s in scopes:
            for d in self.ret.get_deliveries_for_scope(s["scope_id"], "2026-06-05"):
                for oc in self.ret.get_all_latest_outcomes(d["delivery_id"], "2026-06-05"):
                    self.assertLessEqual(oc["reported_on"], "2026-06-05")

    def test_multi_snapshot_picks_latest_not_sum(self):
        # delivery_1000 has two snapshots: 2026-08-20 (140) and 2026-08-28 (70)
        oc_early = self.ret.get_latest_outcome(
            "delivery_1000", "verified_first_sandbox_campaign_published", "outcome", "2026-08-25"
        )
        self.assertEqual(oc_early["count"], 140)
        oc_late = self.ret.get_latest_outcome(
            "delivery_1000", "verified_first_sandbox_campaign_published", "outcome", "2026-08-30"
        )
        self.assertEqual(oc_late["count"], 70)


if __name__ == "__main__":
    unittest.main()
