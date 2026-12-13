import json
from typing import Any, Dict, List


def validate_case_output(
    retriever: Any, request: Dict[str, Any], row: Dict[str, Any]
) -> List[str]:
    """Validate a single output row against schema, budget, eligibility, secondary limits, and evidence."""
    errors: List[str] = []
    case_id = request["case_id"]
    campaign_id = request["campaign_id"]
    as_of = request["as_of"]
    budget = float(request["budget_usd"])

    if row.get("case_id") != case_id:
        errors.append(f"case_id mismatch: {row.get('case_id')} != {case_id}")

    json_cols = [
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ]
    parsed: Dict[str, Any] = {}
    for col in json_cols:
        raw = row.get(col, "")
        try:
            val = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(val, list):
                errors.append(f"{col} is not a JSON array")
                val = []
            parsed[col] = val
        except Exception as exc:
            errors.append(f"{col} invalid JSON: {exc}")
            parsed[col] = []

    allocs = parsed["allocations_json"]
    try:
        unalloc = float(row["unallocated_budget_usd"])
    except Exception:
        errors.append("unallocated_budget_usd is not numeric")
        unalloc = 0.0

    if unalloc < -0.01:
        errors.append(f"negative unallocated_budget_usd: {unalloc}")

    scopes_by_id = {s["scope_id"]: s for s in retriever.get_case_scopes(case_id)}
    campaign_ad_ids = {
        a["ad_id"] for a in retriever.get_campaign_ads(campaign_id, include_peer=False)
    }

    metrics_by_key = {
        (m["ad_variant_id"], m["scope"]["scope_id"]): m
        for m in parsed["decision_metrics_json"]
        if isinstance(m, dict) and "scope" in m
    }

    total_alloc = 0.0
    scope_alloc: Dict[str, float] = {}
    for a in allocs:
        aid = a.get("ad_variant_id")
        sid = (a.get("scope") or {}).get("scope_id")
        amt = float(a.get("allocation_usd") or 0.0)
        total_alloc += amt

        if amt <= 0:
            errors.append(f"non-positive allocation for {aid} in {sid}: {amt}")
        if aid not in campaign_ad_ids:
            errors.append(f"allocated ad {aid} not in campaign {campaign_id} or is peer")
        scope = scopes_by_id.get(sid)
        if not scope:
            errors.append(f"allocated scope {sid} does not belong to {case_id}")
        elif scope.get("eligible") != 1:
            errors.append(f"allocated scope {sid} is not eligible (eligible={scope.get('eligible')})")
        else:
            scope_alloc[sid] = scope_alloc.get(sid, 0.0) + amt
            if scope.get("max_spend_usd") is not None and scope_alloc[sid] > float(scope["max_spend_usd"]) + 0.01:
                errors.append(f"scope {sid} allocation {scope_alloc[sid]} exceeds cap {scope['max_spend_usd']}")

        lim = retriever.get_effective_ad_limit(sid, aid, as_of)
        if lim and lim.get("max_spend_usd") is not None and amt > float(lim["max_spend_usd"]) + 0.01:
            errors.append(f"ad {aid} in {sid} allocation {amt} exceeds ad_limit {lim['max_spend_usd']}")

        m = metrics_by_key.get((aid, sid))
        if m:
            sec = m.get("secondary") or {}
            if sec.get("meets_limit") is not True:
                errors.append(f"allocated {aid} in {sid} did not pass secondary limit (meets_limit={sec.get('meets_limit')})")

    if abs((total_alloc + unalloc) - budget) > 0.01:
        errors.append(f"budget mismatch: alloc={total_alloc} + unalloc={unalloc} != budget={budget}")

    for comp in parsed["comparisons_json"]:
        if comp.get("status") == "proposed":
            est_cost = comp.get("estimated_cost_usd")
            avail_test = comp.get("available_for_test_usd")
            if avail_test is not None and abs(float(avail_test) - unalloc) > 0.01:
                errors.append(f"available_for_test_usd ({avail_test}) does not match unallocated_budget_usd ({unalloc})")
            if est_cost is not None and float(est_cost) > unalloc + 0.01 and comp.get("fits_budget") is True:
                errors.append(f"proposed test cost ({est_cost}) exceeds unallocated_budget_usd ({unalloc}) while claiming fits_budget=true")

    if not str(row.get("rationale") or "").strip():
        errors.append("empty rationale")

    return errors
