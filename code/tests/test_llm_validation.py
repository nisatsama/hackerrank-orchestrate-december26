import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from tools.brief_retriever import BriefRetriever
from tools.evidence_retriever import EvidenceRetriever
from agent.agent_tools import ScopedAgentTools
from agent.llm_client import GeminiLLMClient
from agent.llm_reasoner import LLMReasoner
from agent.orchestrator import CampaignOrchestrator
from agent.usage_tracker import UsageTracker
from validation.output_validator import validate_case_output


class _RejectingDummyClient:
    def __init__(self, bad_decision):
        self.bad_decision = bad_decision

    def run_agent_loop(self, request_summary, callable_map, validator_fn=None, max_tool_turns=8):
        errs = validator_fn(self.bad_decision) if validator_fn else []
        if errs:
            return None, [{"turn": "validation_reject", "errors": errs}], "constraint_fallback", "dummy"
        return self.bad_decision, [], "llm_ok", "dummy"


class TestLLMValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.briefs = BriefRetriever()
        cls.ret = EvidenceRetriever()

    def test_rejects_invented_source_id_and_falls_back(self):
        bad = {
            "allocations": [{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}],
            "unallocated_budget_usd": 125,
            "creative_recommendations": [],
            "comparisons": [],
            "evidence_refs": [{"source_id": "fake_report_999", "detail": "hallucinated"}],
            "rationale": "Test rationale",
        }
        reasoner = LLMReasoner(_RejectingDummyClient(bad))
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "q",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": "180.0",
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
        res = reasoner.run_agent(self.briefs, self.ret, req, "[]")
        self.assertIsNone(res["decision"])
        self.assertEqual(res["status_tag"], "constraint_fallback")
        self.assertTrue(any("fake_report_999" in e for e in res["trajectory"][0]["errors"]))

    def test_rejects_invented_ad_and_comparison_id(self):
        bad = {
            "allocations": [],
            "unallocated_budget_usd": 180,
            "creative_recommendations": [{"ad_variant_id": "ad_999", "element": "copy", "proposed_change": "x"}],
            "comparisons": [{"status": "analyzed", "comparison_id": "ab-test_999", "arms": [], "varied": [], "held_fixed": []}],
            "evidence_refs": [],
            "rationale": "Test rationale",
        }
        reasoner = LLMReasoner(_RejectingDummyClient(bad))
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "q",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": "180.0",
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
        res = reasoner.run_agent(self.briefs, self.ret, req, "[]")
        self.assertIsNone(res["decision"])
        errs = res["trajectory"][0]["errors"]
        self.assertTrue(any("ad_999" in e for e in errs))
        self.assertTrue(any("ab-test_999" in e for e in errs))

    def test_rejects_fabricated_media_path_and_timestamp(self):
        bad = {
            "allocations": [],
            "unallocated_budget_usd": 180,
            "creative_recommendations": [
                {
                    "ad_variant_id": "ad_13",
                    "element": "image",
                    "proposed_change": "x",
                    "reference": "media/fake/nonexistent.jpg at 00:45",
                }
            ],
            "comparisons": [],
            "evidence_refs": [],
            "rationale": "Test rationale",
        }
        reasoner = LLMReasoner(_RejectingDummyClient(bad))
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "q",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": "180.0",
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
        res = reasoner.run_agent(self.briefs, self.ret, req, "[]")
        self.assertIsNone(res["decision"])
        errs = res["trajectory"][0]["errors"]
        self.assertTrue(any("Fabricated media reference" in e for e in errs))
        self.assertTrue(any("Fabricated or unverified video timestamp" in e for e in errs))

    def test_cache_isolation_across_case_campaign_and_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = GeminiLLMClient(api_key="test-key", cache_file=Path(tmp) / "cache.jsonl")
            base = {"case_id": "case_01", "campaign_id": "campaign_03", "as_of": "2026-06-05"}
            k_base = client._make_cache_key(base)
            k_case = client._make_cache_key({**base, "case_id": "case_02"})
            k_camp = client._make_cache_key({**base, "campaign_id": "campaign_04"})
            k_asof = client._make_cache_key({**base, "as_of": "2026-06-06"})
            self.assertEqual(len({k_base, k_case, k_camp, k_asof}), 4)

    def test_cached_decisions_pass_through_same_output_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.jsonl"
            client = GeminiLLMClient(api_key="test-key", cache_file=cache_path)
            req_sum = {"case_id": "case_01", "campaign_id": "campaign_03", "as_of": "2026-06-05"}
            bad_cached = {
                "allocations": [{"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_29"}, "allocation_usd": 0}],
                "unallocated_budget_usd": 180,
                "creative_recommendations": [],
                "comparisons": [],
                "evidence_refs": [],
                "rationale": "Cached bad allocation.",
            }
            ck = client._make_cache_key(req_sum)
            client._cache[ck] = {"decision": bad_cached, "trajectory": [], "model_used": "gemini-3.5-flash"}
            dec, _, st, _ = client.run_agent_loop(req_sum, {})
            self.assertEqual(st, "cache_hit")
            errs = validate_case_output(self.ret, {
                "case_id": "case_01", "campaign_id": "campaign_03", "as_of": "2026-06-05", "budget_usd": "180.0"
            }, {
                "case_id": "case_01",
                "allocations_json": json.dumps(dec["allocations"]),
                "unallocated_budget_usd": dec["unallocated_budget_usd"],
                "decision_metrics_json": "[]",
                "creative_recommendations_json": "[]",
                "comparisons_json": "[]",
                "evidence_refs_json": "[]",
                "rationale": dec["rationale"],
            })
            self.assertTrue(any("non-positive allocation" in e for e in errs))

    def test_both_models_unavailable_retries_fallback_and_no_silent_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(model="gemini-3.5-flash")
            client = GeminiLLMClient(
                api_key="test-key",
                model="gemini-3.5-flash",
                fallback_model="gemini-3.5-flash-lite",
                max_retries=3,
                cache_file=Path(tmp) / "cache.jsonl",
                usage_tracker=tracker,
            )

            class _FakeModels:
                def generate_content(self, **kwargs):
                    raise RuntimeError("503 UNAVAILABLE")

            class _FakeClient:
                models = _FakeModels()

            client._client = _FakeClient()
            reasoner = LLMReasoner(client)
            orch = CampaignOrchestrator(self.briefs, self.ret, tracker, llm_reasoner=reasoner)
            req = {
                "case_id": "case_01",
                "campaign_id": "campaign_03",
                "question": "q",
                "as_of": "2026-06-05",
                "decision_deadline": "2026-06-07",
                "budget_usd": "180.0",
                "objective": "cost_per_outcome",
                "success_event": "first_fulfilled_attributed_app_order",
                "secondary_metric": "seven_day_uninstall_rate",
                "secondary_operator": "<=",
                "secondary_limit_pct": "10.0",
            }
            with patch("agent.llm_client.time.sleep", return_value=None):
                row = orch.process_request(req)

            self.assertEqual(tracker.fallback_count, 1)
            self.assertEqual(tracker.successful_calls, 0)
            self.assertEqual(tracker.failed_calls, 6)  # 1 primary + 5 fallback attempts
            self.assertTrue(row["_llm_status"].startswith("llm_error:RuntimeError:503"))
            self.assertTrue(row["rationale"].startswith("[LLM_FALLBACK:"))
            self.assertTrue(any(s.get("turn") == "model_fallback" for s in row["_trajectory"]))

    def test_batched_bundle_and_drilldown_tools_respect_as_of(self):
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "q",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": "180.0",
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
        tools = ScopedAgentTools(self.briefs, self.ret, req)
        bundle = json.loads(tools.get_case_evidence_bundle())
        self.assertEqual(bundle["campaign_id"], "campaign_03")
        self.assertEqual(len(bundle["scopes"]), 2)
        self.assertEqual(len(bundle["summaries"]), 4)
        self.assertTrue(len(bundle["ab_comparisons"]) >= 1)
        # Missing/pending evidence drill-down works independently
        sec_pend = json.loads(tools.get_secondary_metrics("delivery_04"))
        self.assertEqual(sec_pend["status"], "pending")
        self.assertIsNone(sec_pend["value_pct"])

    def test_media_claim_without_inspection_still_rejected(self):
        bad = {
            "allocations": [],
            "unallocated_budget_usd": 180,
            "creative_recommendations": [
                {
                    "ad_variant_id": "ad_13",
                    "element": "image scene",
                    "proposed_change": "Change background",
                    "reference": "media/starbucks/scheduled-pickup-1094349916323568.mp4",
                }
            ],
            "comparisons": [],
            "evidence_refs": [],
            "rationale": "Test rationale",
        }
        reasoner = LLMReasoner(_RejectingDummyClient(bad))
        req = {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "q",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": "180.0",
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
        res = reasoner.run_agent(self.briefs, self.ret, req, "[]")
        self.assertIsNone(res["decision"])
        self.assertTrue(any("requires calling inspect_creative_media" in e for e in res["trajectory"][0]["errors"]))


if __name__ == "__main__":
    unittest.main()
