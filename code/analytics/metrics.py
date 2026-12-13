import re
from typing import Any, Dict, List, Optional, Tuple


def parse_outcome_value_from_text(
    text: str, ad_id: str, default_val: Optional[float] = None
) -> Optional[float]:
    """Extract per-ad or general contribution/outcome value from ad_limits.reason or question."""
    if not text:
        return default_val
    # Pattern 1: "$22 per qualifying unit for ad_09 and $25 for ad_11"
    m_pair = re.findall(r"\$(\d+(?:\.\d+)?)\s*(?:per\s+[\w\s]+?)?\s+for\s+(ad_\d+)", text, re.I)
    for val_str, aid in m_pair:
        if aid == ad_id:
            return float(val_str)
    # Pattern 2: "ad_09 ... $22"
    m_rev = re.search(rf"{re.escape(ad_id)}[^.\n]*?\$(\d+(?:\.\d+)?)", text, re.I)
    if m_rev:
        return float(m_rev.group(1))
    # Pattern 3: "Contribution is $9.20 per qualifying order" (skip "Not approved" lines)
    if "not approved" not in text.lower():
        m_contrib = re.search(
            r"contribution\s+(?:is\s+)?\$(\d+(?:\.\d+)?)", text, re.I
        )
        if m_contrib:
            return float(m_contrib.group(1))
    return default_val


def check_secondary_limit(value: Optional[float], operator: str, limit: float) -> Optional[bool]:
    if value is None:
        return None
    if operator == "<=":
        return value <= limit
    if operator == ">=":
        return value >= limit
    return None


def compute_scope_ad_metrics(
    retriever: Any,
    request: Dict[str, Any],
    scope: Dict[str, Any],
    ad: Dict[str, Any],
    deliveries: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Compute deterministic primary and secondary metrics for (ad_id, scope_id) up to as_of."""
    if not deliveries:
        return None

    as_of = request["as_of"]
    success_event = request["success_event"]
    objective = request["objective"]
    sec_metric_name = request["secondary_metric"]
    sec_operator = request["secondary_operator"]
    sec_limit = float(request["secondary_limit_pct"])

    total_spend = round(sum(float(d.get("spend_usd") or 0.0) for d in deliveries), 2)
    total_impressions = sum(int(d.get("impressions") or 0) for d in deliveries)
    total_clicks = sum(int(d.get("clicks") or 0) for d in deliveries)
    total_interactions = sum(int(d.get("interactions") or 0) for d in deliveries)
    total_video_starts = sum(int(d.get("video_starts") or 0) for d in deliveries)

    # Outcomes
    total_outcomes = 0
    any_outcome_report = False
    any_outcome_pending = False
    outcome_report_ids: List[str] = []
    delivery_ids = [d["delivery_id"] for d in deliveries]

    for d in deliveries:
        oc = retriever.get_latest_outcome(d["delivery_id"], success_event, "outcome", as_of)
        if oc is not None:
            any_outcome_report = True
            outcome_report_ids.append(oc["report_id"])
            if not oc["is_settled"]:
                any_outcome_pending = True
            else:
                total_outcomes += int(oc["count"] or 0)

    # Primary metric calculation
    if not any_outcome_report:
        primary_status = "unavailable"
        primary_val = None
        qualifying_outcomes = None
    elif any_outcome_pending:
        primary_status = "pending"
        primary_val = None
        qualifying_outcomes = None
    else:
        primary_status = "confirmed"
        qualifying_outcomes = total_outcomes

    if objective == "cost_per_outcome":
        unit = "USD"
        if primary_status == "confirmed":
            if qualifying_outcomes and qualifying_outcomes > 0:
                primary_val = round(total_spend / qualifying_outcomes, 2)
            else:
                primary_val = None
                primary_status = "unavailable"
    elif objective == "max_confirmed_outcomes":
        unit = "count"
        if primary_status == "confirmed":
            primary_val = qualifying_outcomes
    elif objective == "net_value":
        unit = "USD"
        raw_ov = request.get("outcome_value_usd")
        ov = float(raw_ov) if raw_ov not in (None, "") else None
        if ov is None:
            ad_lim = retriever.get_effective_ad_limit(scope["scope_id"], ad["ad_id"], as_of)
            if ad_lim:
                ov = parse_outcome_value_from_text(ad_lim.get("reason", ""), ad["ad_id"])
        if ov is None:
            ov = parse_outcome_value_from_text(request.get("question", ""), ad["ad_id"])
        raw_inc = request.get("incentive_cost_usd")
        inc = float(raw_inc) if raw_inc not in (None, "") else 0.0
        if primary_status == "confirmed" and ov is not None:
            primary_val = round(qualifying_outcomes * (ov - inc) - total_spend, 2)
        elif primary_status == "confirmed":
            primary_val = None
            primary_status = "unavailable"
    else:
        unit = "USD"

    # Secondary metric calculation
    sec_num = 0
    sec_den = 0
    any_sec_report = False
    any_sec_pending = False
    sec_report_ids: List[str] = []

    for d in deliveries:
        sr = retriever.get_latest_secondary(d["delivery_id"], sec_metric_name, as_of)
        if sr is not None:
            any_sec_report = True
            if sr.get("is_future_report"):
                any_sec_pending = True
            else:
                sec_report_ids.append(sr["report_id"])
                if sr["is_pending"]:
                    any_sec_pending = True
                elif sr["numerator"] is not None and sr["denominator"] is not None:
                    sec_num += int(sr["numerator"])
                    sec_den += int(sr["denominator"])

    if not any_sec_report:
        sec_status = "unavailable"
        sec_val = None
    elif any_sec_pending:
        sec_status = "pending"
        sec_val = None
    elif sec_den <= 0:
        sec_status = "unavailable"
        sec_val = None
    else:
        sec_status = "confirmed"
        sec_val = round((sec_num / sec_den) * 100.0, 2)

    meets_limit = check_secondary_limit(sec_val, sec_operator, sec_limit) if sec_status == "confirmed" else None

    return {
        "ad_variant_id": ad["ad_id"],
        "scope": {"scope_id": scope["scope_id"]},
        "scope_eligible": bool(scope.get("eligible") == 1),
        "spend_usd": total_spend,
        "impressions": total_impressions,
        "clicks": total_clicks,
        "interactions": total_interactions,
        "video_starts": total_video_starts,
        "qualifying_outcomes": qualifying_outcomes,
        "delivery_ids": delivery_ids,
        "outcome_report_ids": outcome_report_ids,
        "secondary_report_ids": sec_report_ids,
        "secondary_numerator": sec_num if sec_status == "confirmed" else None,
        "secondary_denominator": sec_den if sec_status == "confirmed" else None,
        "primary": {
            "name": objective,
            "value": primary_val,
            "unit": unit,
            "status": primary_status,
        },
        "secondary": {
            "name": sec_metric_name,
            "value": sec_val,
            "unit": "percent",
            "status": sec_status,
            "operator": sec_operator,
            "limit": sec_limit,
            "meets_limit": meets_limit,
        },
    }
