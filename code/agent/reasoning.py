from typing import Any, Dict, List


class UsageTracker:
    """Tracks actual model calls, token counts, and estimated costs across a run."""

    def __init__(self, provider: str = "deterministic-local", model: str = "evidence-engine-v1"):
        self.provider = provider
        self.model = model
        self.requests_processed = 0
        self.model_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.estimated_cost_usd = 0.0
        self.fallback_count = 0

    def record_request(self, used_llm: bool = False, in_tok: int = 0, out_tok: int = 0, cost: float = 0.0) -> None:
        self.requests_processed += 1
        if used_llm:
            self.model_calls += 1
            self.input_tokens += in_tok
            self.output_tokens += out_tok
            self.estimated_cost_usd += cost
        else:
            self.fallback_count += 1


def build_evidence_refs(
    retriever: Any,
    request: Dict[str, Any],
    scopes: List[Dict[str, Any]],
    metrics_list: List[Dict[str, Any]],
    allocations: List[Dict[str, Any]],
    extra_refs: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """Build deduplicated, grounded evidence_refs_json from retrieved records."""
    refs: List[Dict[str, str]] = []
    seen = set()

    def add_ref(sid: str, detail: str) -> None:
        if sid and sid not in seen:
            seen.add(sid)
            refs.append({"source_id": sid, "detail": detail})

    add_ref(
        request["case_id"],
        f"Objective {request['objective']}, budget ${request['budget_usd']}, as_of {request['as_of']}, "
        f"secondary {request['secondary_metric']} {request['secondary_operator']} {request['secondary_limit_pct']}%.",
    )
    add_ref(request["campaign_id"], f"Campaign brief for {request['campaign_id']} ({request['success_event']}).")

    for s in scopes:
        status = "eligible" if s.get("eligible") == 1 else "ineligible"
        cap_str = f", cap ${s['max_spend_usd']}" if s.get("max_spend_usd") is not None else ""
        add_ref(s["scope_id"], f"{s.get('region') or s.get('country')} ({s.get('audience')}) is {status}{cap_str}.")

    as_of = request["as_of"]
    for m in metrics_list:
        aid = m["ad_variant_id"]
        sid = m["scope"]["scope_id"]
        for rid in m.get("outcome_report_ids", [])[:2]:
            add_ref(rid, f"Outcome report for {aid} in {sid}: {m['qualifying_outcomes']} {request['success_event']} (status={m['primary']['status']}).")
        for rid in m.get("secondary_report_ids", [])[:2]:
            sec = m["secondary"]
            add_ref(rid, f"Secondary report for {aid} in {sid}: {sec['name']}={sec['value']}% (status={sec['status']}, meets_limit={sec['meets_limit']}).")
        lim = retriever.get_effective_ad_limit(sid, aid, as_of)
        if lim:
            add_ref(lim["limit_id"], f"Ad limit for {aid} in {sid}: max_spend=${lim['max_spend_usd']}, remaining_capacity={lim['remaining_capacity']}.")

    for r in extra_refs:
        add_ref(r["source_id"], r["detail"])

    return refs


def build_rationale(
    request: Dict[str, Any],
    allocations: List[Dict[str, Any]],
    unallocated_usd: Any,
    metrics_list: List[Dict[str, Any]],
    rejection_notes: List[Dict[str, Any]],
    comparisons: List[Dict[str, Any]],
) -> str:
    """Generate a concise, evidence-grounded rationale."""
    parts: List[str] = []
    if allocations:
        alloc_strs = [
            f"{a['ad_variant_id']} in {a['scope']['scope_id']} (${a['allocation_usd']})"
            for a in allocations
        ]
        parts.append(f"Fund {', '.join(alloc_strs)} based on confirmed {request['objective']} and passing {request['secondary_metric']} ({request['secondary_operator']} {request['secondary_limit_pct']}%).")
    else:
        parts.append(f"Leave the full ${request['budget_usd']} unallocated because no eligible placement has confirmed passing {request['secondary_metric']} and positive qualifying outcomes by {request['as_of']}.")

    # Summarize key exclusions
    inelig = [n for n in rejection_notes if n["reason"] == "ineligible_scope"]
    sec_fail = [n for n in rejection_notes if "secondary_" in n["reason"]]
    if inelig:
        parts.append(f"Excluded {len(inelig)} placement(s) in ineligible scope(s).")
    if sec_fail:
        parts.append(f"Excluded {len(sec_fail)} placement(s) due to failed, pending, or unavailable {request['secondary_metric']}.")

    if float(unallocated_usd) > 0 and allocations:
        parts.append(f"Keep ${unallocated_usd} unallocated due to scope/ad caps or lack of additional qualifying placements.")

    proposed = [c for c in comparisons if c.get("status") == "proposed"]
    if proposed:
        parts.append("Proposed a controlled follow-up A/B test to resolve remaining uncertainty before further scaling.")

    return " ".join(parts)
