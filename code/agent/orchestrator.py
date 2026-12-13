import json
from typing import Any, Dict, List, Optional
from analytics.metrics import compute_scope_ad_metrics
from analytics.budget_optimizer import optimize_budget, _fmt_usd
from analytics.creative_inspector import inspect_creatives
from analytics.ab_analysis import analyze_comparisons
from agent.reasoning import build_evidence_refs, build_rationale
from agent.usage_tracker import UsageTracker


class CampaignOrchestrator:
    """End-to-end orchestrator: Gemini multi-turn tool-calling agent + Python deterministic guardrails."""

    def __init__(
        self,
        brief_retriever: Any,
        evidence_retriever: Any,
        usage_tracker: UsageTracker,
        llm_reasoner: Optional[Any] = None,
    ):
        self.brief_retriever = brief_retriever
        self.retriever = evidence_retriever
        self.usage_tracker = usage_tracker
        self.llm_reasoner = llm_reasoner

    def process_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        case_id = request["case_id"]
        campaign_id = request["campaign_id"]
        as_of = request["as_of"]

        brief = self.brief_retriever.get_brief(campaign_id)
        scopes = self.retriever.get_case_scopes(case_id)
        campaign_ads = self.retriever.get_campaign_ads(campaign_id, include_peer=False)
        ads_by_id = {a["ad_id"]: a for a in campaign_ads}

        # Deterministic metrics (authoritative ground truth for validation & decision_metrics_json)
        metrics_list: List[Dict[str, Any]] = []
        for scope in scopes:
            sid = scope["scope_id"]
            deliveries = self.retriever.get_deliveries_for_scope(sid, as_of)
            by_ad: Dict[str, List[Dict[str, Any]]] = {}
            for d in deliveries:
                aid = d["ad_id"]
                if aid in ads_by_id:
                    by_ad.setdefault(aid, []).append(d)
            for aid, ad_deliveries in sorted(by_ad.items()):
                m = compute_scope_ad_metrics(
                    self.retriever, request, scope, ads_by_id[aid], ad_deliveries
                )
                if m is not None:
                    metrics_list.append(m)

        clean_metrics = [
            {
                "ad_variant_id": m["ad_variant_id"],
                "scope": m["scope"],
                "spend_usd": m["spend_usd"],
                "qualifying_outcomes": m["qualifying_outcomes"],
                "primary": m["primary"],
                "secondary": m["secondary"],
            }
            for m in metrics_list
        ]
        clean_metrics_json = json.dumps(clean_metrics, separators=(",", ":"), ensure_ascii=False)

        trajectory: List[Dict[str, Any]] = []
        used_llm = False
        llm_status = "deterministic_only"
        model_used = "evidence-engine-v1"
        provider_used = "deterministic-local"

        if self.llm_reasoner is not None:
            agent_res = self.llm_reasoner.run_agent(
                self.brief_retriever, self.retriever, request, clean_metrics_json
            )
            trajectory = agent_res["trajectory"]
            llm_status = agent_res["status_tag"]
            model_used = agent_res["model_used"]
            provider_used = agent_res.get("provider_used", "google-gemini")
            dec = agent_res["decision"]
            if dec is not None:
                used_llm = True
                allocations = [
                    {
                        "ad_variant_id": a["ad_variant_id"],
                        "scope": {"scope_id": a["scope"]["scope_id"]},
                        "allocation_usd": _fmt_usd(float(a["allocation_usd"])),
                    }
                    for a in dec.get("allocations", [])
                ]
                unallocated_usd = _fmt_usd(float(dec["unallocated_budget_usd"]))
                final_crecs = dec.get("creative_recommendations", [])
                final_comps = dec.get("comparisons", [])
                final_refs = dec.get("evidence_refs", [])
                final_rationale = str(dec.get("rationale", "")).strip()

        if not used_llm:
            allocations, unallocated_usd, rejection_notes = optimize_budget(
                self.retriever, request, scopes, metrics_list
            )
            final_crecs, creative_refs = inspect_creatives(
                self.retriever, request, metrics_list
            )
            final_comps, comp_refs = analyze_comparisons(
                self.retriever, request, metrics_list, float(unallocated_usd), final_crecs
            )
            final_refs = build_evidence_refs(
                self.retriever, request, scopes, metrics_list, allocations, creative_refs + comp_refs
            )
            final_rationale = "[LLM_FALLBACK:" + llm_status + "] " + build_rationale(
                request, allocations, unallocated_usd, metrics_list, rejection_notes, final_comps
            ) if self.llm_reasoner is not None else build_rationale(
                request, allocations, unallocated_usd, metrics_list, rejection_notes, final_comps
            )

        self.usage_tracker.record_request_outcome(used_llm=used_llm)

        return {
            "case_id": case_id,
            "allocations_json": json.dumps(allocations, separators=(",", ":"), ensure_ascii=False),
            "unallocated_budget_usd": unallocated_usd,
            "decision_metrics_json": clean_metrics_json,
            "creative_recommendations_json": json.dumps(final_crecs, separators=(",", ":"), ensure_ascii=False),
            "comparisons_json": json.dumps(final_comps, separators=(",", ":"), ensure_ascii=False),
            "evidence_refs_json": json.dumps(final_refs, separators=(",", ":"), ensure_ascii=False),
            "rationale": final_rationale,
            "_llm_status": llm_status,
            "_model_used": model_used,
            "_provider_used": provider_used if used_llm else "deterministic-local",
            "_trajectory": trajectory,
        }
