import json
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from analytics.metrics import compute_scope_ad_metrics, check_secondary_limit
from analytics.ab_analysis import _ms_to_ts


class ScopedAgentTools:
    """
    11 controlled Python tools bound to a single (request, as_of, campaign_id, case_id).
    Every tool validates arguments and enforces case/campaign/as_of isolation.
    """

    def __init__(
        self,
        brief_retriever: Any,
        evidence_retriever: Any,
        request: Dict[str, Any],
        multimodal_inspector: Optional[Any] = None,
    ):
        self.brief_ret = brief_retriever
        self.ret = evidence_retriever
        self.req = request
        self.multimodal_inspector = multimodal_inspector
        self.inspected_media: Dict[str, Dict[str, Any]] = {}
        self._tool_result_cache: Dict[str, str] = {}
        self.case_id = request["case_id"]
        self.campaign_id = request["campaign_id"]
        self.as_of = request["as_of"]

        self._scopes = {s["scope_id"]: s for s in self.ret.get_case_scopes(self.case_id)}
        self._campaign_ads = {
            a["ad_id"]: a for a in self.ret.get_campaign_ads(self.campaign_id, include_peer=True)
        }
        self._deliveries: Dict[str, Dict[str, Any]] = {}
        for sid in self._scopes:
            for d in self.ret.get_deliveries_for_scope(sid, self.as_of):
                self._deliveries[d["delivery_id"]] = d

    def get_campaign_brief(self) -> str:
        """Retrieve the campaign brief for the current campaign_id."""
        b = self.brief_ret.get_brief(self.campaign_id)
        if not b:
            return json.dumps({"error": f"No brief found for {self.campaign_id}"})
        return json.dumps({"campaign_id": self.campaign_id, "title": b["title"], "brief": b["raw_text"]})

    def get_case_scopes(self) -> str:
        """Retrieve all scopes (markets, audiences, placements, eligibility, max_spend_usd) for the current case_id."""
        return json.dumps([
            {
                "scope_id": s["scope_id"],
                "country": s.get("country"),
                "region": s.get("region"),
                "audience": s.get("audience"),
                "platform": s.get("platform"),
                "channel": s.get("channel"),
                "eligible": bool(s.get("eligible") == 1),
                "max_spend_usd": s.get("max_spend_usd"),
            }
            for s in self._scopes.values()
        ])

    def get_delivery_performance(self, scope_id: str) -> str:
        """Retrieve delivery records (impressions, clicks, interactions, video_starts, spend_usd) for a scope_id up to as_of."""
        if scope_id not in self._scopes:
            return json.dumps({"error": f"scope_id {scope_id} does not belong to {self.case_id}"})
        ds = self.ret.get_deliveries_for_scope(scope_id, self.as_of)
        return json.dumps([
            {
                "delivery_id": d["delivery_id"],
                "ad_id": d["ad_id"],
                "delivery_date": d["delivery_date"],
                "impressions": d["impressions"],
                "clicks": d["clicks"],
                "interactions": d["interactions"],
                "video_starts": d["video_starts"],
                "spend_usd": d["spend_usd"],
            }
            for d in ds
        ])

    def get_primary_outcomes(self, delivery_id: str) -> str:
        """Retrieve latest outcome_reports for a delivery_id up to as_of, distinguishing settled vs pending."""
        if delivery_id not in self._deliveries:
            return json.dumps({"error": f"delivery_id {delivery_id} not in {self.case_id} up to {self.as_of}"})
        ocs = self.ret.get_all_latest_outcomes(delivery_id, self.as_of)
        return json.dumps([
            {
                "report_id": o["report_id"],
                "event": o["event"],
                "stage": o["stage"],
                "count": o["count"] if o["is_settled"] else None,
                "reported_on": o["reported_on"],
                "settles_on": o["settles_on"],
                "status": "confirmed" if o["is_settled"] else "pending",
                "measurement_definition": o.get("measurement_definition"),
            }
            for o in ocs
        ])

    def get_secondary_metrics(self, delivery_id: str) -> str:
        """Retrieve latest secondary_reports for a delivery_id up to as_of with numerator, denominator, and status."""
        if delivery_id not in self._deliveries:
            return json.dumps({"error": f"delivery_id {delivery_id} not in {self.case_id} up to {self.as_of}"})
        sr = self.ret.get_latest_secondary(delivery_id, self.req["secondary_metric"], self.as_of)
        if not sr:
            return json.dumps({"status": "unavailable", "metric": self.req["secondary_metric"]})
        if sr.get("is_future_report") or sr.get("is_pending"):
            return json.dumps({
                "report_id": None if sr.get("is_future_report") else sr["report_id"],
                "metric": sr["metric"],
                "status": "pending",
                "settles_on": sr.get("settles_on"),
                "reported_on": sr.get("reported_on") if not sr.get("is_future_report") else f"after {self.as_of} ({sr.get('reported_on')})",
                "numerator": None,
                "denominator": None,
                "value_pct": None,
                "meets_limit": None,
            })
        num, den = sr["numerator"], sr["denominator"]
        val = round((num / den) * 100.0, 2) if (num is not None and den and den > 0) else None
        op = self.req["secondary_operator"]
        lim = float(self.req["secondary_limit_pct"])
        return json.dumps({
            "report_id": sr["report_id"],
            "metric": sr["metric"],
            "status": "confirmed" if val is not None else "unavailable",
            "numerator": num,
            "denominator": den,
            "window_days": sr.get("window_days"),
            "value_pct": val,
            "operator": op,
            "limit_pct": lim,
            "meets_limit": check_secondary_limit(val, op, lim),
        })

    def get_ad_limits(self, scope_id: str, ad_id: str) -> str:
        """Retrieve effective ad_limits (max_spend_usd, remaining_capacity, reason) for (scope_id, ad_id) up to as_of."""
        if scope_id not in self._scopes:
            return json.dumps({"error": f"Invalid scope_id {scope_id}"})
        lim = self.ret.get_effective_ad_limit(scope_id, ad_id, self.as_of)
        if not lim:
            return json.dumps({"scope_id": scope_id, "ad_id": ad_id, "limit": None})
        return json.dumps(lim)

    def get_ab_comparisons(self) -> str:
        """Retrieve completed A/B comparisons for this case up to as_of with arm deliveries and metrics."""
        comps = self.ret.get_case_ab_comparisons(self.case_id, self.as_of)
        out = []
        for c in comps:
            out.append({
                "comparison_id": c["comparison_id"],
                "arms": [
                    {
                        "arm_id": r["arm_id"],
                        "delivery_id": r["delivery_id"],
                        "assignment_method": r["assignment_method"],
                        "changed_element": r["changed_element"],
                        "held_fixed": r["held_fixed"],
                        "reported_on": r["reported_on"],
                    }
                    for r in c["rows"]
                ],
            })
        return json.dumps(out)

    def get_ad_creative_metadata(self, ad_id: str) -> str:
        """Retrieve ad copy, CTA, media_path, ad_source, and brand for an ad_id."""
        ad = self._campaign_ads.get(ad_id)
        if not ad:
            return json.dumps({"error": f"ad_id {ad_id} not in campaign {self.campaign_id}"})
        return json.dumps(ad)

    def get_video_segment_metrics(self, delivery_id: str) -> str:
        """Retrieve timestamped video_segment_metrics for a delivery_id up to as_of."""
        if delivery_id not in self._deliveries:
            return json.dumps({"error": f"delivery_id {delivery_id} not in {self.case_id}"})
        segs = self.ret.get_video_segments(delivery_id, self.as_of)
        return json.dumps([
            {
                "segment_report_id": s["segment_report_id"],
                "timestamp": f"{_ms_to_ts(s['segment_start_ms'])}–{_ms_to_ts(s['segment_end_ms'])}",
                "playbacks_at_start": s["playbacks_at_start"],
                "playbacks_at_end": s["playbacks_at_end"],
                "cta_clicks": s["cta_clicks"],
            }
            for s in segs
        ])

    def compute_scope_ad_summary(self, scope_id: str, ad_id: str) -> str:
        """Compute deterministic primary and secondary metrics for (scope_id, ad_id) up to as_of."""
        if scope_id not in self._scopes or ad_id not in self._campaign_ads:
            return json.dumps({"error": f"Invalid scope_id {scope_id} or ad_id {ad_id}"})
        ds = [d for d in self.ret.get_deliveries_for_scope(scope_id, self.as_of) if d["ad_id"] == ad_id]
        m = compute_scope_ad_metrics(self.ret, self.req, self._scopes[scope_id], self._campaign_ads[ad_id], ds)
        if m is None:
            return json.dumps({"scope_id": scope_id, "ad_id": ad_id, "deliveries": 0})
        return json.dumps(m)

    def check_test_feasibility(
        self,
        estimated_arm_cost_usd: float,
        one_time_fee_usd: float,
        delivery_days: int,
        reporting_days: int,
        allocated_rollout_usd: float,
    ) -> str:
        """Deterministically compute two-arm test cost, budget fit, and deadline fit."""
        total_cost = round(2.0 * float(estimated_arm_cost_usd) + float(one_time_fee_usd), 2)
        available = round(float(self.req["budget_usd"]) - float(allocated_rollout_usd), 2)
        fits_budget = available >= total_cost
        fits_deadline = None
        deadline = self.req.get("decision_deadline")
        if deadline:
            try:
                avail_days = (
                    datetime.strptime(deadline, "%Y-%m-%d") - datetime.strptime(self.as_of, "%Y-%m-%d")
                ).days
                fits_deadline = (int(delivery_days) + int(reporting_days)) <= avail_days
            except ValueError:
                pass
        return json.dumps({
            "estimated_cost_usd": total_cost,
            "available_for_test_usd": available,
            "fits_budget": fits_budget,
            "fits_deadline": fits_deadline,
        })

    def inspect_creative_media(self, ad_id: str) -> str:
        """Selectively inspect the actual local image (.jpg) or timestamped video (.mp4) frames for ad_id using Gemini Vision."""
        ad = self._campaign_ads.get(ad_id)
        if not ad:
            return json.dumps({"error": f"ad_id {ad_id} not in campaign {self.campaign_id}"})
        if self.multimodal_inspector is None:
            return json.dumps({"ad_id": ad_id, "status": "unavailable", "limitations": ["Multimodal inspector disabled."]})

        # Gather segment midpoints from video_segment_metrics for this ad's deliveries if available
        seg_midpoints_ms: List[int] = []
        for d in self._deliveries.values():
            if d["ad_id"] == ad_id:
                for seg in self.ret.get_video_segments(d["delivery_id"], self.as_of):
                    mid = (int(seg["segment_start_ms"]) + int(seg["segment_end_ms"])) // 2
                    seg_midpoints_ms.append(mid)

        res = self.multimodal_inspector.inspect_asset(
            ad_id=ad_id,
            media_path=ad.get("media_path") or "",
            segment_timestamps_ms=seg_midpoints_ms or None,
        )
        self.inspected_media[ad_id] = res
        return json.dumps(res, ensure_ascii=False)

    def get_case_evidence_bundle(self) -> str:
        """
        Batched retrieval of campaign brief, case scopes, deliveries, deterministic scope-ad summaries,
        ad_limits, completed A/B comparisons, ad creative metadata, and video segment metrics up to as_of.
        """
        brief = self.brief_ret.get_brief(self.campaign_id)
        scopes_out = json.loads(self.get_case_scopes())
        ab_out = json.loads(self.get_ab_comparisons())
        summaries = []
        limits = []
        creatives = {}
        video_segments = {}

        for sid, scope in self._scopes.items():
            ds = self.ret.get_deliveries_for_scope(sid, self.as_of)
            by_ad: Dict[str, List[Dict[str, Any]]] = {}
            for d in ds:
                aid = d["ad_id"]
                if aid in self._campaign_ads:
                    by_ad.setdefault(aid, []).append(d)
                segs = self.ret.get_video_segments(d["delivery_id"], self.as_of)
                if segs:
                    video_segments[d["delivery_id"]] = [
                        {
                            "segment_report_id": s["segment_report_id"],
                            "timestamp": f"{_ms_to_ts(s['segment_start_ms'])}–{_ms_to_ts(s['segment_end_ms'])}",
                            "playbacks_at_start": s["playbacks_at_start"],
                            "playbacks_at_end": s["playbacks_at_end"],
                            "cta_clicks": s["cta_clicks"],
                        }
                        for s in segs
                    ]
            for aid, ad_ds in sorted(by_ad.items()):
                m = compute_scope_ad_metrics(self.ret, self.req, scope, self._campaign_ads[aid], ad_ds)
                if m is not None:
                    summaries.append({
                        "ad_id": m["ad_variant_id"],
                        "scope_id": m["scope"]["scope_id"],
                        "eligible": m["scope_eligible"],
                        "spend": m["spend_usd"],
                        "outcomes": m["qualifying_outcomes"],
                        "primary": {"val": m["primary"]["value"], "st": m["primary"]["status"]},
                        "secondary": {
                            "val": m["secondary"]["value"],
                            "st": m["secondary"]["status"],
                            "ok": m["secondary"]["meets_limit"],
                            "num": m["secondary_numerator"],
                            "den": m["secondary_denominator"],
                        },
                        "deliveries": m["delivery_ids"],
                        "reports": m["outcome_report_ids"] + m["secondary_report_ids"],
                    })
                lim = self.ret.get_effective_ad_limit(sid, aid, self.as_of)
                if lim:
                    limits.append({
                        "limit_id": lim["limit_id"],
                        "scope_id": lim["scope_id"],
                        "ad_id": lim["ad_id"],
                        "max_spend_usd": lim["max_spend_usd"],
                        "rem_cap": lim["remaining_capacity"],
                        "reason": (lim.get("reason") or "")[:180],
                    })
                if aid not in creatives:
                    ad = self._campaign_ads[aid]
                    creatives[aid] = {
                        "ad_id": aid,
                        "copy": (ad.get("ad_copy") or "")[:160],
                        "cta": ad.get("cta"),
                        "media": ad.get("media_path") or None,
                    }

        bundle: Dict[str, Any] = {
            "campaign_id": self.campaign_id,
            "brief": (brief["raw_text"][:280] if brief else ""),
            "scopes": [
                {
                    "scope_id": s["scope_id"],
                    "region": s["region"] or s["country"],
                    "audience": (s["audience"] or "")[:70],
                    "eligible": s["eligible"],
                    "cap": s["max_spend_usd"],
                }
                for s in scopes_out
            ],
            "summaries": summaries,
            "creatives": list(creatives.values()),
        }
        if limits:
            bundle["ad_limits"] = limits
        if ab_out:
            bundle["ab_comparisons"] = ab_out
        if video_segments:
            bundle["video_segments"] = video_segments

        return json.dumps(bundle, separators=(",", ":"), ensure_ascii=False)

    def get_focused_callable_map(self) -> Dict[str, Callable]:
        """Compact 5-tool set minimizing schema token overhead while preserving drill-down & vision."""
        return {
            "get_case_evidence_bundle": self.get_case_evidence_bundle,
            "get_primary_outcomes": self.get_primary_outcomes,
            "get_secondary_metrics": self.get_secondary_metrics,
            "inspect_creative_media": self.inspect_creative_media,
            "check_test_feasibility": self.check_test_feasibility,
        }

    def get_callable_map(self) -> Dict[str, Callable]:
        return {
            "get_case_evidence_bundle": self.get_case_evidence_bundle,
            "get_campaign_brief": self.get_campaign_brief,
            "get_case_scopes": self.get_case_scopes,
            "get_delivery_performance": self.get_delivery_performance,
            "get_primary_outcomes": self.get_primary_outcomes,
            "get_secondary_metrics": self.get_secondary_metrics,
            "get_ad_limits": self.get_ad_limits,
            "get_ab_comparisons": self.get_ab_comparisons,
            "get_ad_creative_metadata": self.get_ad_creative_metadata,
            "get_video_segment_metrics": self.get_video_segment_metrics,
            "inspect_creative_media": self.inspect_creative_media,
            "compute_scope_ad_summary": self.compute_scope_ad_summary,
            "check_test_feasibility": self.check_test_feasibility,
        }
