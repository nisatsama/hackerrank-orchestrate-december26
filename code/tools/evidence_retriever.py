import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config


def _load_table(db_path: Path, table_name: str) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table_name}").fetchall()]
    finally:
        conn.close()
    return rows


class EvidenceRetriever:
    """In-memory indexed retriever over all SQLite tables with strict as_of cutoff."""

    def __init__(self, dataset_dir: Path = config.DATASET_DIR):
        self.dataset_dir = dataset_dir

        self.ads_by_id: Dict[str, Dict[str, Any]] = {}
        self.ads_by_campaign: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "ads.sqlite", "ads"):
            self.ads_by_id[r["ad_id"]] = r
            self.ads_by_campaign[r["campaign_id"]].append(r)

        self.scopes_by_id: Dict[str, Dict[str, Any]] = {}
        self.scopes_by_case: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.peer_scopes: List[Dict[str, Any]] = []
        for r in _load_table(dataset_dir / "case_scopes.sqlite", "case_scopes"):
            self.scopes_by_id[r["scope_id"]] = r
            if r["case_id"]:
                self.scopes_by_case[r["case_id"]].append(r)
            else:
                self.peer_scopes.append(r)

        self.deliveries_by_id: Dict[str, Dict[str, Any]] = {}
        self.deliveries_by_scope: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "delivery_report.sqlite", "delivery_report"):
            self.deliveries_by_id[r["delivery_id"]] = r
            self.deliveries_by_scope[r["scope_id"]].append(r)

        self.outcomes_by_delivery: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "outcome_reports.sqlite", "outcome_reports"):
            self.outcomes_by_delivery[r["delivery_id"]].append(r)

        self.secondary_by_delivery: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "secondary_reports.sqlite", "secondary_reports"):
            self.secondary_by_delivery[r["delivery_id"]].append(r)

        self.ad_limits_by_scope_ad: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "ad_limits.sqlite", "ad_limits"):
            self.ad_limits_by_scope_ad[(r["scope_id"], r["ad_id"])].append(r)

        self.ab_rows_by_delivery: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.ab_rows_by_comp: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "ab_tests.sqlite", "ab_tests"):
            self.ab_rows_by_delivery[r["delivery_id"]].append(r)
            self.ab_rows_by_comp[r["comparison_id"]].append(r)

        self.video_segments_by_delivery: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in _load_table(dataset_dir / "video_segment_metrics.sqlite", "video_segment_metrics"):
            self.video_segments_by_delivery[r["delivery_id"]].append(r)

    def get_case_scopes(self, case_id: str) -> List[Dict[str, Any]]:
        return list(self.scopes_by_case.get(case_id, []))

    def get_campaign_ads(self, campaign_id: str, include_peer: bool = False) -> List[Dict[str, Any]]:
        ads = self.ads_by_campaign.get(campaign_id, [])
        if include_peer:
            return list(ads)
        return [a for a in ads if a.get("ad_source") == "campaign"]

    def get_peer_ads(self, campaign_id: str) -> List[Dict[str, Any]]:
        return [a for a in self.ads_by_campaign.get(campaign_id, []) if a.get("ad_source") == "peer"]

    def get_deliveries_for_scope(self, scope_id: str, as_of: str) -> List[Dict[str, Any]]:
        return [
            d for d in self.deliveries_by_scope.get(scope_id, [])
            if (d.get("delivery_date") or "") <= as_of
        ]

    def get_latest_outcome(
        self, delivery_id: str, event: str, stage: str, as_of: str
    ) -> Optional[Dict[str, Any]]:
        candidates = [
            r for r in self.outcomes_by_delivery.get(delivery_id, [])
            if r["event"] == event
            and r["stage"] == stage
            and (r.get("reported_on") or "") <= as_of
        ]
        if not candidates:
            return None
        # Pick latest snapshot by (reported_on, report_id)
        latest = max(candidates, key=lambda r: (r.get("reported_on") or "", r["report_id"]))
        settles_on = latest.get("settles_on")
        is_settled = not (settles_on and settles_on > as_of)
        return {**latest, "is_settled": is_settled}

    def get_all_latest_outcomes(self, delivery_id: str, as_of: str) -> List[Dict[str, Any]]:
        by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in self.outcomes_by_delivery.get(delivery_id, []):
            if (r.get("reported_on") or "") > as_of:
                continue
            key = (r["event"], r["stage"])
            prev = by_key.get(key)
            if prev is None or (r.get("reported_on") or "", r["report_id"]) > (
                prev.get("reported_on") or "", prev["report_id"]
            ):
                by_key[key] = r
        result = []
        for r in by_key.values():
            settles_on = r.get("settles_on")
            is_settled = not (settles_on and settles_on > as_of)
            result.append({**r, "is_settled": is_settled})
        return result

    def get_latest_secondary(
        self, delivery_id: str, metric: str, as_of: str
    ) -> Optional[Dict[str, Any]]:
        candidates = [
            r for r in self.secondary_by_delivery.get(delivery_id, [])
            if r["metric"] == metric and (r.get("reported_on") or "") <= as_of
        ]
        if not candidates:
            # Check if a report exists after as_of (so we know it's pending vs unavailable)
            future = [
                r for r in self.secondary_by_delivery.get(delivery_id, [])
                if r["metric"] == metric and (r.get("reported_on") or "") > as_of
            ]
            if future:
                earliest_future = min(future, key=lambda r: (r.get("reported_on") or "", r["report_id"]))
                return {
                    "report_id": earliest_future["report_id"],
                    "delivery_id": delivery_id,
                    "metric": metric,
                    "numerator": None,
                    "denominator": None,
                    "window_days": earliest_future.get("window_days"),
                    "reported_on": earliest_future.get("reported_on"),
                    "settles_on": earliest_future.get("settles_on"),
                    "is_pending": True,
                    "is_future_report": True,
                }
            return None
        latest = max(candidates, key=lambda r: (r.get("reported_on") or "", r["report_id"]))
        settles_on = latest.get("settles_on")
        is_pending = bool(settles_on and settles_on > as_of)
        return {**latest, "is_pending": is_pending, "is_future_report": False}

    def get_ad_limits(self, scope_id: str, ad_id: str, as_of: str) -> List[Dict[str, Any]]:
        rows = [
            r for r in self.ad_limits_by_scope_ad.get((scope_id, ad_id), [])
            if (r.get("reported_on") or "") <= as_of
            and (not r.get("effective_on") or r["effective_on"] <= as_of)
        ]
        rows.sort(key=lambda r: (r.get("effective_on") or "", r.get("reported_on") or "", r["limit_id"]))
        return rows

    def get_effective_ad_limit(self, scope_id: str, ad_id: str, as_of: str) -> Optional[Dict[str, Any]]:
        rows = self.get_ad_limits(scope_id, ad_id, as_of)
        if not rows:
            return None
        return rows[-1]

    def get_case_ab_comparisons(self, case_id: str, as_of: str) -> List[Dict[str, Any]]:
        scope_ids = {s["scope_id"] for s in self.get_case_scopes(case_id)}
        delivery_ids = {
            d["delivery_id"]
            for sid in scope_ids
            for d in self.get_deliveries_for_scope(sid, as_of)
        }
        comp_ids = set()
        for did in delivery_ids:
            for row in self.ab_rows_by_delivery.get(did, []):
                if (row.get("reported_on") or "") <= as_of:
                    comp_ids.add(row["comparison_id"])

        comparisons = []
        for cid in sorted(comp_ids):
            rows = [
                r for r in self.ab_rows_by_comp[cid]
                if (r.get("reported_on") or "") <= as_of
            ]
            if rows:
                comparisons.append({"comparison_id": cid, "rows": rows})
        return comparisons

    def get_video_segments(self, delivery_id: str, as_of: str) -> List[Dict[str, Any]]:
        segs = [
            s for s in self.video_segments_by_delivery.get(delivery_id, [])
            if (s.get("reported_on") or "") <= as_of
        ]
        segs.sort(key=lambda s: (s["segment_start_ms"], s["segment_end_ms"]))
        return segs
