from typing import Any, Dict, List, Tuple


def _fmt_usd(val: float) -> Any:
    r = round(val, 2)
    return int(r) if r == int(r) else r


def optimize_budget(
    retriever: Any,
    request: Dict[str, Any],
    scopes: List[Dict[str, Any]],
    metrics_list: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Any, List[Dict[str, Any]]]:
    """
    Deterministically allocate budget_usd across eligible (ad_id, scope_id) pairs
    that pass secondary limits and have confirmed primary metrics.
    Returns (allocations_json, unallocated_budget_usd, rejection_notes).
    """
    as_of = request["as_of"]
    budget = float(request["budget_usd"])
    objective = request["objective"]
    scope_by_id = {s["scope_id"]: s for s in scopes}

    candidates = []
    rejection_notes = []

    for m in metrics_list:
        sid = m["scope"]["scope_id"]
        aid = m["ad_variant_id"]
        scope = scope_by_id.get(sid)
        if not scope or scope.get("eligible") != 1:
            rejection_notes.append({"ad_id": aid, "scope_id": sid, "reason": "ineligible_scope"})
            continue

        ad = retriever.ads_by_id.get(aid)
        if not ad or ad.get("ad_source") != "campaign":
            rejection_notes.append({"ad_id": aid, "scope_id": sid, "reason": "non_campaign_ad"})
            continue

        sec = m["secondary"]
        if sec["meets_limit"] is not True:
            rejection_notes.append({
                "ad_id": aid,
                "scope_id": sid,
                "reason": f"secondary_{sec['status']}_or_failed",
            })
            continue

        prim = m["primary"]
        if prim["status"] != "confirmed" or prim["value"] is None:
            rejection_notes.append({"ad_id": aid, "scope_id": sid, "reason": f"primary_{prim['status']}"})
            continue

        qo = m.get("qualifying_outcomes") or 0
        if qo <= 0:
            rejection_notes.append({"ad_id": aid, "scope_id": sid, "reason": "zero_qualifying_outcomes"})
            continue

        if objective == "net_value" and prim["value"] <= 0:
            rejection_notes.append({"ad_id": aid, "scope_id": sid, "reason": "non_positive_net_value"})
            continue

        # Determine ad-specific and scope-specific caps
        scope_cap = float(scope["max_spend_usd"]) if scope.get("max_spend_usd") is not None else budget
        ad_limit = retriever.get_effective_ad_limit(sid, aid, as_of)
        ad_cap = budget
        if ad_limit is not None:
            if ad_limit.get("remaining_capacity") is not None and int(ad_limit["remaining_capacity"]) <= 0:
                ad_cap = 0.0
            elif ad_limit.get("max_spend_usd") is not None:
                ad_cap = float(ad_limit["max_spend_usd"])

        max_alloc = min(budget, scope_cap, ad_cap)
        if max_alloc <= 0:
            rejection_notes.append({
                "ad_id": aid,
                "scope_id": sid,
                "reason": "zero_spend_cap",
                "limit_id": ad_limit["limit_id"] if ad_limit else None,
            })
            continue

        # Compute ranking score (higher is better)
        spend = float(m["spend_usd"] or 1.0)
        if objective == "cost_per_outcome":
            score = -float(prim["value"])  # lower CPO is better
        elif objective == "max_confirmed_outcomes":
            score = (qo / max(spend, 1.0), qo)
        elif objective == "net_value":
            score = (float(prim["value"]) / max(spend, 1.0), float(prim["value"]))
        else:
            score = 0.0

        candidates.append({
            "ad_id": aid,
            "scope_id": sid,
            "scope_cap": scope_cap,
            "ad_cap": ad_cap,
            "score": score,
            "metrics": m,
        })

    candidates.sort(key=lambda c: c["score"], reverse=True)

    remaining_budget = budget
    scope_used: Dict[str, float] = {}
    allocations: List[Dict[str, Any]] = []

    for c in candidates:
        if remaining_budget <= 0:
            break
        sid = c["scope_id"]
        aid = c["ad_id"]
        scope_rem = c["scope_cap"] - scope_used.get(sid, 0.0)
        alloc = min(remaining_budget, scope_rem, c["ad_cap"])
        if alloc > 0:
            alloc_fmt = _fmt_usd(alloc)
            allocations.append({
                "ad_variant_id": aid,
                "scope": {"scope_id": sid},
                "allocation_usd": alloc_fmt,
            })
            remaining_budget = round(remaining_budget - float(alloc_fmt), 2)
            scope_used[sid] = round(scope_used.get(sid, 0.0) + float(alloc_fmt), 2)

    unallocated = _fmt_usd(max(0.0, remaining_budget))
    return allocations, unallocated, rejection_notes
