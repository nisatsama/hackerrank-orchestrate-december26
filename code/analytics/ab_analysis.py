import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from analytics.metrics import check_secondary_limit


def _ms_to_ts(ms: int) -> str:
    sec = ms / 1000.0
    m = int(sec // 60)
    s = sec - m * 60
    if s == int(s):
        return f"{m:02d}:{int(s):02d}"
    return f"{m:02d}:{s:04.1f}"


def _parse_test_cost_and_timing(question: str, unallocated_usd: float, as_of: str, deadline: str) -> Dict[str, Any]:
    """Extract optional test cost, fees, and timing feasibility from question text."""
    q = question or ""
    info: Dict[str, Any] = {}

    # Check per-arm cost: e.g. "$25 of media for each arm", "$30 per arm"
    per_arm = re.search(r"\$(\d+(?:\.\d+)?)\s*(?:of\s+media\s+)?(?:for\s+each|per)\s+arm", q, re.I)
    total_cost = None
    if per_arm:
        arm_cost = float(per_arm.group(1))
        total_cost = 2.0 * arm_cost
        # Check for one-time / setup / production fee
        fee_m = re.search(r"\$(\d+(?:\.\d+)?)\s*(?:one[- ]time|setup|production|creative)?\s*fee", q, re.I)
        if fee_m:
            total_cost += float(fee_m.group(1))
    else:
        # Check explicit two-arm total or "test costs $X"
        tot_m = re.search(r"(?:test|experiment)\s+(?:costs?|budget\s+of)\s+\$(\d+(?:\.\d+)?)", q, re.I)
        if tot_m:
            total_cost = float(tot_m.group(1))

    if total_cost is not None:
        est = int(total_cost) if total_cost == int(total_cost) else round(total_cost, 2)
        avail = int(unallocated_usd) if unallocated_usd == int(unallocated_usd) else round(unallocated_usd, 2)
        info["estimated_cost_usd"] = est
        info["available_for_test_usd"] = avail
        info["fits_budget"] = avail >= est

    # Check timing if question mentions days to run/settle and deadline exists
    if deadline and ("day" in q.lower() or "window" in q.lower() or "deadline" in q.lower() or "in time" in q.lower()):
        day_nums = [int(x) for x in re.findall(r"(\d+)\s*[- ]?days?", q, re.I)]
        if day_nums:
            needed_days = sum(day_nums) if len(day_nums) <= 2 else max(day_nums)
            try:
                d_as_of = datetime.strptime(as_of, "%Y-%m-%d")
                d_dead = datetime.strptime(deadline, "%Y-%m-%d")
                avail_days = (d_dead - d_as_of).days
                info["fits_deadline"] = needed_days <= avail_days
            except ValueError:
                pass

    return info


def analyze_comparisons(
    retriever: Any,
    request: Dict[str, Any],
    metrics_list: List[Dict[str, Any]],
    unallocated_usd: float,
    creative_recs: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """
    Analyze completed A/B tests up to as_of and propose a follow-up test when warranted.
    Returns (comparisons_json, evidence_refs).
    """
    case_id = request["case_id"]
    as_of = request["as_of"]
    deadline = request.get("decision_deadline", "")
    objective = request["objective"]
    success_event = request["success_event"]
    sec_metric = request["secondary_metric"]
    sec_op = request["secondary_operator"]
    sec_limit = float(request["secondary_limit_pct"])

    raw_comps = retriever.get_case_ab_comparisons(case_id, as_of)
    comparisons: List[Dict[str, Any]] = []
    evidence_refs: List[Dict[str, str]] = []

    for comp in raw_comps:
        cid = comp["comparison_id"]
        rows = comp["rows"]
        arms_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in rows:
            arms_map[r["arm_id"]].append(r)

        arm_ids = sorted(arms_map.keys())
        changed_texts = []
        held_texts = []
        for r in rows:
            if r.get("changed_element") and r["changed_element"] not in changed_texts:
                changed_texts.append(r["changed_element"])
            if r.get("held_fixed") and r["held_fixed"] not in held_texts:
                held_texts.append(r["held_fixed"])

        arm_summaries = []
        for aid in arm_ids:
            dids = [r["delivery_id"] for r in arms_map[aid]]
            spend = 0.0
            outcomes = 0
            out_settled = True
            any_out = False
            sec_num = 0
            sec_den = 0
            sec_pending = False
            any_sec = False

            for did in dids:
                d = retriever.deliveries_by_id.get(did)
                if d and (d.get("delivery_date") or "") <= as_of:
                    spend += float(d.get("spend_usd") or 0.0)
                oc = retriever.get_latest_outcome(did, success_event, "outcome", as_of)
                if oc is not None:
                    any_out = True
                    if oc["is_settled"]:
                        outcomes += int(oc["count"] or 0)
                    else:
                        out_settled = False
                sr = retriever.get_latest_secondary(did, sec_metric, as_of)
                if sr is not None:
                    any_sec = True
                    if sr.get("is_future_report") or sr["is_pending"]:
                        sec_pending = True
                    elif sr["numerator"] is not None and sr["denominator"] is not None:
                        sec_num += int(sr["numerator"])
                        sec_den += int(sr["denominator"])

            prim_str = "pending" if (any_out and not out_settled) else (
                f"${round(spend / outcomes, 2)}/outcome ({outcomes} outcomes, ${round(spend, 2)} spend)"
                if (any_out and outcomes > 0 and objective == "cost_per_outcome")
                else f"{outcomes} outcomes (${round(spend, 2)} spend)"
            )
            if not any_sec:
                sec_str = f"{sec_metric} unavailable"
            elif sec_pending:
                sec_str = f"{sec_metric} pending"
            elif sec_den > 0:
                rate = round((sec_num / sec_den) * 100.0, 2)
                passed = check_secondary_limit(rate, sec_op, sec_limit)
                sec_str = f"{sec_metric} {rate}% ({sec_num}/{sec_den}, {'passes' if passed else 'fails'} {sec_op} {sec_limit}%)"
            else:
                sec_str = f"{sec_metric} unavailable"

            arm_summaries.append(f"{aid} (deliveries: {', '.join(dids)}): {prim_str}; {sec_str}")

        finding = " | ".join(arm_summaries)
        comparisons.append({
            "status": "analyzed",
            "comparison_id": cid,
            "arms": arm_ids,
            "varied": [changed_texts[0]] if changed_texts else ["ad variant"],
            "held_fixed": [held_texts[0]] if held_texts else ["audience and placement"],
            "finding": finding,
        })
        evidence_refs.append({
            "source_id": cid,
            "detail": f"Completed comparison {cid} across arms {', '.join(arm_ids)}: {finding[:160]}",
        })

    # Determine whether to propose a follow-up test
    q_lower = (request.get("question") or "").lower()
    asks_test = any(k in q_lower for k in ["test", "experiment", "a/b", "propose", "split"])
    has_pending = any(
        m["primary"]["status"] == "pending" or m["secondary"]["status"] == "pending"
        for m in metrics_list
    )

    if asks_test or creative_recs or has_pending:
        cost_timing = _parse_test_cost_and_timing(
            request.get("question", ""), float(unallocated_usd), as_of, deadline
        )
        if creative_recs:
            rec = creative_recs[0]
            arms = [
                f"Control ({rec.get('ad_variant_id') or 'current creative'})",
                f"Treatment ({rec['proposed_change'][:70]})",
            ]
            varied = [rec["element"]]
        else:
            arms = ["Control (current top eligible variant)", "Treatment (revised variant)"]
            varied = ["creative or placement variable under review"]

        prop = {
            "status": "proposed",
            "comparison_id": None,
            "arms": arms,
            "varied": varied,
            "held_fixed": ["eligible audience", "placement", "offer", "equal arm spend"],
            **cost_timing,
            "decision_rule": (
                f"Switch to treatment only if it improves {objective} and keeps "
                f"{sec_metric} {sec_op} {sec_limit}% after both arms settle."
            ),
        }
        comparisons.append(prop)

    return comparisons, evidence_refs
