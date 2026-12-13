import re
from typing import Any, Dict, List, Optional, Set, Tuple
from agent.agent_tools import ScopedAgentTools
from analytics.creative_inspector import _ms_to_ts
from validation.output_validator import validate_case_output


class LLMReasoner:
    """Runs the multi-turn Gemini tool-calling agent and validates hard Python constraints."""

    def __init__(self, llm_client: Any, multimodal_inspector: Optional[Any] = None):
        self.llm_client = llm_client
        self.multimodal_inspector = multimodal_inspector

    def _collect_allowed_grounding(
        self, retriever: Any, request: Dict[str, Any]
    ) -> Tuple[Set[str], Set[str], Set[str]]:
        case_id = request["case_id"]
        campaign_id = request["campaign_id"]
        as_of = request["as_of"]

        allowed_sources: Set[str] = {case_id, campaign_id}
        allowed_ads: Set[str] = set()
        allowed_timestamps: Set[str] = set()

        for a in retriever.get_campaign_ads(campaign_id, include_peer=True):
            allowed_ads.add(a["ad_id"])
            allowed_sources.add(a["ad_id"])

        for s in retriever.get_case_scopes(case_id):
            allowed_sources.add(s["scope_id"])
            for d in retriever.get_deliveries_for_scope(s["scope_id"], as_of):
                allowed_sources.add(d["delivery_id"])
                for oc in retriever.get_all_latest_outcomes(d["delivery_id"], as_of):
                    allowed_sources.add(oc["report_id"])
                sr = retriever.get_latest_secondary(d["delivery_id"], request["secondary_metric"], as_of)
                if sr and not sr.get("is_future_report") and sr.get("report_id"):
                    allowed_sources.add(sr["report_id"])
                lim = retriever.get_effective_ad_limit(s["scope_id"], d["ad_id"], as_of)
                if lim:
                    allowed_sources.add(lim["limit_id"])
                for seg in retriever.get_video_segments(d["delivery_id"], as_of):
                    allowed_sources.add(seg["segment_report_id"])
                    allowed_timestamps.add(
                        f"{_ms_to_ts(seg['segment_start_ms'])}–{_ms_to_ts(seg['segment_end_ms'])}"
                    )

        for c in retriever.get_case_ab_comparisons(case_id, as_of):
            allowed_sources.add(c["comparison_id"])

        return allowed_sources, allowed_ads, allowed_timestamps

    def run_agent(
        self,
        brief_retriever: Any,
        retriever: Any,
        request: Dict[str, Any],
        clean_metrics_json: str,
    ) -> Dict[str, Any]:
        tools = ScopedAgentTools(
            brief_retriever, retriever, request, multimodal_inspector=self.multimodal_inspector
        )
        allowed_sources, allowed_ads, allowed_timestamps = self._collect_allowed_grounding(retriever, request)
        allowed_media_paths = {
            a.get("media_path") for a in retriever.get_campaign_ads(request["campaign_id"], include_peer=True) if a.get("media_path")
        }

        request_summary = {
            "case_id": request["case_id"],
            "campaign_id": request["campaign_id"],
            "question": request["question"],
            "as_of": request["as_of"],
            "decision_deadline": request.get("decision_deadline"),
            "budget_usd": float(request["budget_usd"]),
            "objective": request["objective"],
            "success_event": request["success_event"],
            "outcome_value_usd": request.get("outcome_value_usd") or None,
            "incentive_cost_usd": request.get("incentive_cost_usd") or None,
            "secondary_metric": request["secondary_metric"],
            "secondary_operator": request["secondary_operator"],
            "secondary_limit_pct": float(request["secondary_limit_pct"]),
        }

        def validator_fn(decision: Dict[str, Any]) -> List[str]:
            import json
            errs: List[str] = []
            # 1. Validate allocations & budget via authoritative Python validator
            row_candidate = {
                "case_id": request["case_id"],
                "allocations_json": json.dumps(decision.get("allocations", [])),
                "unallocated_budget_usd": decision.get("unallocated_budget_usd", 0),
                "decision_metrics_json": clean_metrics_json,
                "creative_recommendations_json": json.dumps(decision.get("creative_recommendations", [])),
                "comparisons_json": json.dumps(decision.get("comparisons", [])),
                "evidence_refs_json": json.dumps(decision.get("evidence_refs", [])),
                "rationale": decision.get("rationale", ""),
            }
            errs.extend(validate_case_output(retriever, request, row_candidate))

            # 2. Grounding checks
            for ref in decision.get("evidence_refs", []):
                if ref.get("source_id") not in allowed_sources:
                    errs.append(f"Invented evidence source_id: {ref.get('source_id')}")
            for cr in decision.get("creative_recommendations", []):
                aid = cr.get("ad_variant_id")
                if aid is not None and aid not in allowed_ads:
                    errs.append(f"Invented ad_variant_id in creative_recommendations: {aid}")
                sid = cr.get("source_id")
                if sid and sid not in allowed_sources and sid not in allowed_media_paths:
                    errs.append(f"Invented source_id in creative_recommendations: {sid}")
                ref_txt = str(cr.get("reference") or "")
                # Reject fabricated media paths in reference
                if ("media/" in ref_txt or ".jpg" in ref_txt or ".mp4" in ref_txt) and not any(
                    mp in ref_txt for mp in allowed_media_paths
                ):
                    errs.append(f"Fabricated media reference: {ref_txt}")
                # Require inspect_creative_media before citing a media/ path or making visual element claims
                elem_low = str(cr.get("element") or "").lower()
                if aid and aid not in tools.inspected_media:
                    if "media/" in ref_txt or any(w in elem_low for w in ("image", "visual", "photo", "still", "scene", "cup")):
                        errs.append(f"Media/visual reference for {aid} requires calling inspect_creative_media('{aid}') first")
                # Reject fabricated timestamps when video timestamps exist or media wasn't inspected
                inspected_ts = set(allowed_timestamps)
                if aid and aid in tools.inspected_media:
                    inspected_ts.update(tools.inspected_media[aid].get("inspected_timestamps", []))
                if re.search(r"\d{2}:\d{2}", ref_txt):
                    if not inspected_ts or not any(ts in ref_txt or ref_txt in ts for ts in inspected_ts):
                        errs.append(f"Fabricated or unverified video timestamp: {ref_txt}")
            for comp in decision.get("comparisons", []):
                if comp.get("status") == "analyzed" and comp.get("comparison_id") not in allowed_sources:
                    errs.append(f"Invented comparison_id: {comp.get('comparison_id')}")
                if comp.get("status") == "proposed" and comp.get("comparison_id") is not None:
                    errs.append("Proposed comparison must have comparison_id=null")
            return errs

        tool_map = (
            tools.get_focused_callable_map()
            if hasattr(tools, "get_focused_callable_map")
            else tools.get_callable_map()
        )
        res = self.llm_client.run_agent_loop(
            request_summary,
            tool_map,
            validator_fn=validator_fn,
        )
        if len(res) == 5:
            decision, trajectory, status_tag, model_used, provider_used = res
        else:
            decision, trajectory, status_tag, model_used = res
            provider_used = getattr(self.llm_client, "PROVIDER_NAME", "google-gemini")
        return {
            "decision": decision,
            "trajectory": trajectory,
            "status_tag": status_tag,
            "model_used": model_used,
            "provider_used": provider_used,
        }
