import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from tools.brief_retriever import BriefRetriever
from tools.evidence_retriever import EvidenceRetriever
from agent.groq_client import GroqLLMClient
from agent.multi_provider_client import MultiProviderLLMClient
from agent.llm_reasoner import LLMReasoner
from agent.orchestrator import CampaignOrchestrator
from agent.usage_tracker import UsageTracker
from validation.output_validator import validate_case_output


def _mock_resp(status_code=200, json_body=None, headers=None, text=""):
    m = MagicMock()
    m.status_code = status_code
    m.headers = headers or {}
    m.text = text or json.dumps(json_body or {})
    m.json.return_value = json_body or {}
    return m


class TestGroqAndProviders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.briefs = BriefRetriever()
        cls.ret = EvidenceRetriever()

    def test_01_groq_function_calling_and_structured_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(provider="groq", model="openai/gpt-oss-120b")
            client = GroqLLMClient(api_key="test-key", cache_file=Path(tmp) / "c.jsonl", usage_tracker=tracker)

            tool_resp = _mock_resp(200, {
                "choices": [{"message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": "tc_1", "type": "function", "function": {"name": "get_scope", "arguments": '{"case_id":"case_01"}'}}],
                }}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            })
            final_json = {
                "allocations": [{"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_29"}, "allocation_usd": 110}],
                "unallocated_budget_usd": 70,
                "creative_recommendations": [],
                "comparisons": [],
                "uncertainties": [],
                "evidence_refs": [{"source_id": "scope_29", "detail": "Eligible"}],
                "rationale": "Groq structured decision.",
            }
            json_resp = _mock_resp(200, {
                "choices": [{"message": {"role": "assistant", "content": json.dumps(final_json)}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 50},
            })

            def get_scope(case_id: str) -> str:
                return json.dumps([{"scope_id": "scope_29"}])

            with patch("agent.groq_client.requests.post", side_effect=[tool_resp, json_resp]):
                dec, traj, st, mu = client.run_agent_loop({"case_id": "case_01"}, {"get_scope": get_scope})

            self.assertEqual(st, "llm_ok")
            self.assertEqual(mu, "openai/gpt-oss-120b")
            self.assertEqual(len(traj), 1)
            self.assertEqual(traj[0]["tool"], "get_scope")
            self.assertEqual(dec["allocations"][0]["allocation_usd"], 110.0)
            self.assertEqual(tracker.tool_calls, 1)
            self.assertEqual(tracker.per_provider["groq"]["input_tokens"], 300)
            self.assertEqual(tracker.per_provider["groq"]["output_tokens"], 70)

    def test_02_provider_switching_never_mislabels(self):
        class _FailClient:
            def run_agent_loop(self, *args, **kwargs):
                return None, [], "llm_error:RuntimeError:429", "gemini-3.5-flash"

        class _OkGroq:
            def run_agent_loop(self, *args, **kwargs):
                return {"allocations": [], "unallocated_budget_usd": 180, "rationale": "Groq"}, [{"turn": 1, "tool": "x"}], "llm_ok", "openai/gpt-oss-120b"

        mp = MultiProviderLLMClient(_FailClient(), _OkGroq(), "google-gemini", "groq")
        dec, traj, st, mu, pu = mp.run_agent_loop({"case_id": "case_01"}, {})
        self.assertEqual(st, "llm_ok")
        self.assertEqual(pu, "groq")
        self.assertEqual(mu, "openai/gpt-oss-120b")
        self.assertTrue(any(s.get("turn") == "provider_fallback" and s.get("to_provider") == "groq" for s in traj))

    def test_03_groq_rate_limit_backoff_with_retry_after(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(provider="groq", model="openai/gpt-oss-120b")
            client = GroqLLMClient(api_key="test-key", max_retries=3, cache_file=Path(tmp) / "c.jsonl", usage_tracker=tracker)
            r429 = _mock_resp(429, headers={"retry-after": "1"}, text="rate limit")
            r200 = _mock_resp(200, {
                "choices": [{"message": {"role": "assistant", "content": json.dumps({
                    "allocations": [], "unallocated_budget_usd": 180, "creative_recommendations": [],
                    "comparisons": [], "uncertainties": [], "evidence_refs": [], "rationale": "Recovered after 429."
                })}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 25},
            })
            with patch("agent.groq_client.requests.post", side_effect=[r429, r200]), \
                 patch("agent.groq_client.time.sleep", return_value=None) as slp:
                dec, _, st, _ = client.run_agent_loop({"case_id": "case_01"}, {})
            self.assertEqual(st, "llm_ok")
            self.assertEqual(tracker.retries, 1)
            self.assertEqual(tracker.failed_calls, 1)
            self.assertEqual(tracker.successful_calls, 1)
            self.assertTrue(slp.called)

    def test_04_both_providers_unavailable_explicit_fallback(self):
        class _FailP:
            def run_agent_loop(self, *args, **kwargs):
                return None, [], "llm_error:ClientError:429", "openai/gpt-oss-120b"

        class _FailG:
            def run_agent_loop(self, *args, **kwargs):
                return None, [], "llm_error:ClientError:429", "gemini-3.5-flash"

        tracker = UsageTracker(provider="groq", model="openai/gpt-oss-120b")
        mp = MultiProviderLLMClient(_FailP(), _FailG(), "groq", "google-gemini")
        orch = CampaignOrchestrator(self.briefs, self.ret, tracker, llm_reasoner=LLMReasoner(mp))
        req = {
            "case_id": "case_01", "campaign_id": "campaign_03", "question": "q",
            "as_of": "2026-06-05", "decision_deadline": "2026-06-07", "budget_usd": "180.0",
            "objective": "cost_per_outcome", "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate", "secondary_operator": "<=", "secondary_limit_pct": "10.0",
        }
        row = orch.process_request(req)
        self.assertEqual(tracker.fallback_count, 1)
        self.assertEqual(row["_provider_used"], "deterministic-local")
        self.assertTrue(row["rationale"].startswith("[LLM_FALLBACK:"))

    def test_05_groq_cached_decision_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = GroqLLMClient(api_key="test-key", cache_file=Path(tmp) / "c.jsonl")
            req_sum = {"case_id": "case_01", "campaign_id": "campaign_03", "as_of": "2026-06-05"}
            ck = client._make_cache_key(req_sum)
            client._cache[ck] = {
                "decision": {
                    "allocations": [{"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_29"}, "allocation_usd": 0}],
                    "unallocated_budget_usd": 180, "creative_recommendations": [], "comparisons": [],
                    "evidence_refs": [], "rationale": "Bad cached."
                },
                "trajectory": [],
                "model_used": "openai/gpt-oss-120b",
            }
            dec, _, st, _ = client.run_agent_loop(req_sum, {})
            self.assertEqual(st, "cache_hit")
            errs = validate_case_output(self.ret, {
                "case_id": "case_01", "campaign_id": "campaign_03", "as_of": "2026-06-05", "budget_usd": "180.0"
            }, {
                "case_id": "case_01", "allocations_json": json.dumps(dec["allocations"]),
                "unallocated_budget_usd": dec["unallocated_budget_usd"], "decision_metrics_json": "[]",
                "creative_recommendations_json": "[]", "comparisons_json": "[]", "evidence_refs_json": "[]",
                "rationale": dec["rationale"],
            })
            self.assertTrue(any("non-positive allocation" in e for e in errs))

    def test_06_context_compression_and_evidence_completeness(self):
        from agent.agent_tools import ScopedAgentTools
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
        raw = tools.get_case_evidence_bundle()
        self.assertLess(len(raw), 4500)
        b = json.loads(raw)
        self.assertEqual(len(b["scopes"]), 2)
        self.assertEqual(len(b["summaries"]), 4)
        self.assertTrue(all("deliveries" in s and "reports" in s and "secondary" in s for s in b["summaries"]))
        self.assertTrue("ad_limits" in b and "ab_comparisons" in b and "video_segments" in b)
        self.assertEqual(len(tools.get_focused_callable_map()), 5)

    def test_07_direct_json_extraction_avoids_third_turn_and_rejects_synthetic_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(provider="groq", model="openai/gpt-oss-120b")
            client = GroqLLMClient(api_key="test-key", cache_file=Path(tmp) / "c.jsonl", usage_tracker=tracker)
            tool_resp = _mock_resp(200, {
                "choices": [{"message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{"id": "tc_1", "type": "function", "function": {"name": "get_case_evidence_bundle", "arguments": "{}"}}],
                }}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            })
            fenced_json = "Here is the decision:\n```json\n" + json.dumps({
                "allocations": [], "unallocated_budget_usd": 180,
                "creative_recommendations": [], "comparisons": [], "uncertainties": [],
                "evidence_refs": [{"source_id": "case_01", "detail": "ok"}], "rationale": "Direct JSON."
            }) + "\n```"
            t2_resp = _mock_resp(200, {
                "choices": [{"message": {"role": "assistant", "content": fenced_json}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 40},
            })
            with patch("agent.groq_client.requests.post", side_effect=[tool_resp, t2_resp]):
                dec, traj, st, _ = client.run_agent_loop({"case_id": "case_01"}, {"get_case_evidence_bundle": lambda: "{}"})
            self.assertEqual(st, "llm_ok")
            self.assertEqual(tracker.model_calls, 2)  # No 3rd json_object turn!
            self.assertEqual(dec["rationale"], "Direct JSON.")


if __name__ == "__main__":
    unittest.main()
