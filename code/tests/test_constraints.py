import json
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from tools.evidence_retriever import EvidenceRetriever
from validation.output_validator import validate_case_output


class TestConstraints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ret = EvidenceRetriever()

    def test_validator_catches_bad_budget_and_ineligible_scope(self):
        req = {
            "case_id": "case_02",
            "campaign_id": "campaign_01",
            "as_of": "2026-01-17",
            "budget_usd": "171.0",
        }
        # scope_02 does not belong to case_02 and budget doesn't reconcile
        bad_row = {
            "case_id": "case_02",
            "allocations_json": json.dumps([
                {"ad_variant_id": "ad_04", "scope": {"scope_id": "scope_02"}, "allocation_usd": 200}
            ]),
            "unallocated_budget_usd": 0,
            "decision_metrics_json": "[]",
            "creative_recommendations_json": "[]",
            "comparisons_json": "[]",
            "evidence_refs_json": "[]",
            "rationale": "Test bad row.",
        }
        errs = validate_case_output(self.ret, req, bad_row)
        self.assertTrue(len(errs) >= 2)

    def test_validator_catches_zero_allocation_and_inconsistent_test_budget(self):
        req = {
            "case_id": "case_07",
            "campaign_id": "campaign_06",
            "as_of": "2026-03-11",
            "budget_usd": "200.0",
        }
        bad_row = {
            "case_id": "case_07",
            "allocations_json": json.dumps([
                {"ad_variant_id": "ad_30", "scope": {"scope_id": "scope_92"}, "allocation_usd": 0}
            ]),
            "unallocated_budget_usd": 200,
            "decision_metrics_json": "[]",
            "creative_recommendations_json": "[]",
            "comparisons_json": json.dumps([
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "arms": ["A", "B"],
                    "varied": ["copy"],
                    "held_fixed": ["audience"],
                    "estimated_cost_usd": 300,
                    "available_for_test_usd": 150,
                    "fits_budget": True,
                }
            ]),
            "evidence_refs_json": "[]",
            "rationale": "Test bad zero alloc and test budget.",
        }
        errs = validate_case_output(self.ret, req, bad_row)
        self.assertTrue(any("non-positive allocation" in e for e in errs))
        self.assertTrue(any("available_for_test_usd" in e for e in errs))
        self.assertTrue(any("exceeds unallocated_budget_usd" in e for e in errs))

    def test_validator_accepts_valid_decision_with_affordable_proposed_test(self):
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "as_of": "2026-06-05",
            "budget_usd": "180.0",
        }
        good_row = {
            "case_id": "case_01",
            "allocations_json": json.dumps([
                {"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_29"}, "allocation_usd": 110},
                {"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55},
            ]),
            "unallocated_budget_usd": 15,
            "decision_metrics_json": "[]",
            "creative_recommendations_json": "[]",
            "comparisons_json": json.dumps([
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "arms": ["A", "B"],
                    "varied": ["opening"],
                    "held_fixed": ["audience"],
                    "estimated_cost_usd": 15.0,
                    "available_for_test_usd": 15.0,
                    "fits_budget": True,
                }
            ]),
            "evidence_refs_json": "[]",
            "rationale": "Valid allocation respecting scope and ad caps with affordable proposed test.",
        }
        errs = validate_case_output(self.ret, req, good_row)
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
