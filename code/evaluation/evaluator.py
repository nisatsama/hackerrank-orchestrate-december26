import csv
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config


class IndependentDatasetOracle:
    """
    Queries raw SQLite databases directly (completely independent of agent/analytics code)
    to verify every claim, metric, denominator, eligibility, cap, A/B test, and creative reference.
    """

    def __init__(self, dataset_dir: Path = config.DATASET_DIR):
        self.dataset_dir = dataset_dir
        self._conns: Dict[str, sqlite3.Connection] = {}
        self.brief_ids = set()
        briefs_dir = dataset_dir / "campaign_briefs"
        if briefs_dir.exists():
            for p in briefs_dir.glob("*.md"):
                m = re.search(r"`(campaign_\d+)`", p.read_text(encoding="utf-8"))
                if m:
                    self.brief_ids.add(m.group(1))

    def _conn(self, db_name: str) -> sqlite3.Connection:
        if db_name not in self._conns:
            c = sqlite3.connect(str(self.dataset_dir / db_name))
            c.row_factory = sqlite3.Row
            self._conns[db_name] = c
        return self._conns[db_name]

    def close(self) -> None:
        for c in self._conns.values():
            c.close()
        self._conns.clear()

    def get_scopes(self, case_id: str) -> Dict[str, Dict[str, Any]]:
        rows = self._conn("case_scopes.sqlite").execute(
            "SELECT * FROM case_scopes WHERE case_id = ?", (case_id,)
        ).fetchall()
        return {r["scope_id"]: dict(r) for r in rows}

    def get_campaign_ads(self, campaign_id: str) -> Dict[str, Dict[str, Any]]:
        rows = self._conn("ads.sqlite").execute(
            "SELECT * FROM ads WHERE campaign_id = ?", (campaign_id,)
        ).fetchall()
        return {r["ad_id"]: dict(r) for r in rows}

    def get_deliveries(self, scope_ids: List[str], as_of: str) -> List[Dict[str, Any]]:
        if not scope_ids:
            return []
        ph = ",".join("?" * len(scope_ids))
        rows = self._conn("delivery_report.sqlite").execute(
            f"SELECT * FROM delivery_report WHERE scope_id IN ({ph}) AND delivery_date <= ?",
            (*scope_ids, as_of),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_outcome(self, delivery_id: str, event: str, as_of: str) -> Optional[Dict[str, Any]]:
        rows = self._conn("outcome_reports.sqlite").execute(
            "SELECT * FROM outcome_reports WHERE delivery_id = ? AND event = ? AND stage = 'outcome' AND reported_on <= ?",
            (delivery_id, event, as_of),
        ).fetchall()
        if not rows:
            return None
        best = max((dict(r) for r in rows), key=lambda r: (r["reported_on"] or "", r["report_id"]))
        return best

    def get_latest_secondary(self, delivery_id: str, metric: str, as_of: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        rows = self._conn("secondary_reports.sqlite").execute(
            "SELECT * FROM secondary_reports WHERE delivery_id = ? AND metric = ? AND reported_on <= ?",
            (delivery_id, metric, as_of),
        ).fetchall()
        if rows:
            best = max((dict(r) for r in rows), key=lambda r: (r["reported_on"] or "", r["report_id"]))
            return best, False
        fut = self._conn("secondary_reports.sqlite").execute(
            "SELECT * FROM secondary_reports WHERE delivery_id = ? AND metric = ? AND reported_on > ?",
            (delivery_id, metric, as_of),
        ).fetchall()
        return None, bool(fut)

    def get_effective_ad_limit(self, scope_id: str, ad_id: str, as_of: str) -> Optional[Dict[str, Any]]:
        rows = self._conn("ad_limits.sqlite").execute(
            "SELECT * FROM ad_limits WHERE scope_id = ? AND ad_id = ? AND reported_on <= ? AND (effective_on IS NULL OR effective_on <= ?)",
            (scope_id, ad_id, as_of, as_of),
        ).fetchall()
        if not rows:
            return None
        return max((dict(r) for r in rows), key=lambda r: (r["effective_on"] or "", r["reported_on"] or "", r["limit_id"]))

    def lookup_source(self, source_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Find which raw table owns source_id and return (table_name, row)."""
        checks = [
            ("case_scopes.sqlite", "case_scopes", "scope_id"),
            ("ads.sqlite", "ads", "ad_id"),
            ("delivery_report.sqlite", "delivery_report", "delivery_id"),
            ("outcome_reports.sqlite", "outcome_reports", "report_id"),
            ("secondary_reports.sqlite", "secondary_reports", "report_id"),
            ("ad_limits.sqlite", "ad_limits", "limit_id"),
            ("ab_tests.sqlite", "ab_tests", "comparison_id"),
            ("video_segment_metrics.sqlite", "video_segment_metrics", "segment_report_id"),
        ]
        for db, tbl, col in checks:
            row = self._conn(db).execute(f"SELECT * FROM {tbl} WHERE {col} = ? LIMIT 1", (source_id,)).fetchone()
            if row:
                return tbl, dict(row)
        return None

    def get_video_segments_for_deliveries(self, delivery_ids: List[str], as_of: str) -> List[Dict[str, Any]]:
        if not delivery_ids:
            return []
        ph = ",".join("?" * len(delivery_ids))
        rows = self._conn("video_segment_metrics.sqlite").execute(
            f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({ph}) AND reported_on <= ?",
            (*delivery_ids, as_of),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_ab_test_rows(self, comparison_id: str) -> List[Dict[str, Any]]:
        rows = self._conn("ab_tests.sqlite").execute(
            "SELECT * FROM ab_tests WHERE comparison_id = ?", (comparison_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def _ms_to_ts(ms: int) -> str:
    sec = ms / 1000.0
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{int(s):02d}" if s == int(s) else f"{m:02d}:{s:04.1f}"


def evaluate_case_independently(
    oracle: IndependentDatasetOracle, request: Dict[str, Any], row: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Independently verify evidence, reasoning, and decision quality for one case.
    Returns {case_id, campaign_id, verdict, grounded_quality, failures, reason}.
    """
    case_id = request["case_id"]
    campaign_id = request["campaign_id"]
    as_of = request["as_of"]
    deadline = request.get("decision_deadline", "")
    budget = float(request["budget_usd"])
    objective = request["objective"]
    success_event = request["success_event"]
    sec_metric = request["secondary_metric"]
    sec_op = request["secondary_operator"]
    sec_limit = float(request["secondary_limit_pct"])

    failures: List[str] = []

    # 1. Brief & Schema checks
    if campaign_id not in oracle.brief_ids:
        failures.append(f"Missing campaign brief for {campaign_id}")
    if row.get("case_id") != case_id:
        failures.append(f"case_id mismatch ({row.get('case_id')} != {case_id})")

    parsed: Dict[str, Any] = {}
    for col in [
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ]:
        try:
            v = json.loads(row.get(col, "")) if isinstance(row.get(col), str) else row.get(col)
            if not isinstance(v, list):
                failures.append(f"{col} is not a JSON array")
                v = []
            parsed[col] = v
        except Exception as exc:
            failures.append(f"{col} invalid JSON: {exc}")
            parsed[col] = []

    rationale = str(row.get("rationale") or "").strip()
    if not rationale:
        failures.append("Empty rationale")

    scopes = oracle.get_scopes(case_id)
    ads = oracle.get_campaign_ads(campaign_id)
    deliveries = oracle.get_deliveries(list(scopes.keys()), as_of)
    case_delivery_ids = {d["delivery_id"] for d in deliveries}

    # 2. Independent metric recomputation per (ad_id, scope_id)
    by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for d in deliveries:
        if d["ad_id"] in ads and ads[d["ad_id"]]["ad_source"] == "campaign":
            by_pair.setdefault((d["ad_id"], d["scope_id"]), []).append(d)

    expected_metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (aid, sid), ds in by_pair.items():
        spend = round(sum(float(d["spend_usd"] or 0.0) for d in ds), 2)
        out_sum = 0
        any_out = False
        any_out_pend = False
        for d in ds:
            oc = oracle.get_latest_outcome(d["delivery_id"], success_event, as_of)
            if oc is not None:
                any_out = True
                if oc["settles_on"] and oc["settles_on"] > as_of:
                    any_out_pend = True
                else:
                    out_sum += int(oc["count"] or 0)

        if not any_out:
            p_status, q_out = "unavailable", None
        elif any_out_pend:
            p_status, q_out = "pending", None
        else:
            p_status, q_out = "confirmed", out_sum
            if objective == "cost_per_outcome" and out_sum <= 0:
                p_status = "unavailable"
            elif objective == "net_value":
                raw_ov = request.get("outcome_value_usd")
                ov_chk = float(raw_ov) if raw_ov not in (None, "") else None
                if ov_chk is None:
                    lim_chk = oracle.get_effective_ad_limit(sid, aid, as_of)
                    if lim_chk and lim_chk.get("reason") and "not approved" not in lim_chk["reason"].lower():
                        m_c = re.search(r"contribution\s+(?:is\s+)?\$(\d+(?:\.\d+)?)", lim_chk["reason"], re.I)
                        if m_c:
                            ov_chk = float(m_c.group(1))
                if ov_chk is None:
                    q_txt = request.get("question", "")
                    for val_str, matched_aid in re.findall(r"\$(\d+(?:\.\d+)?)\s*(?:per\s+[\w\s]+?)?\s+for\s+(ad_\d+)", q_txt, re.I):
                        if matched_aid == aid:
                            ov_chk = float(val_str)
                if ov_chk is None:
                    p_status = "unavailable"

        sec_num, sec_den, any_sec, any_sec_pend = 0, 0, False, False
        for d in ds:
            sr, has_fut = oracle.get_latest_secondary(d["delivery_id"], sec_metric, as_of)
            if has_fut:
                any_sec = True
                any_sec_pend = True
            elif sr is not None:
                any_sec = True
                if sr["settles_on"] and sr["settles_on"] > as_of:
                    any_sec_pend = True
                elif sr["numerator"] is not None and sr["denominator"] is not None:
                    sec_num += int(sr["numerator"])
                    sec_den += int(sr["denominator"])

        if not any_sec or (not any_sec_pend and sec_den <= 0):
            s_status, s_val, meets = "unavailable", None, None
        elif any_sec_pend:
            s_status, s_val, meets = "pending", None, None
        else:
            s_status = "confirmed"
            s_val = round((sec_num / sec_den) * 100.0, 2)
            meets = (s_val <= sec_limit) if sec_op == "<=" else (s_val >= sec_limit)

        expected_metrics[(aid, sid)] = {
            "spend_usd": spend,
            "qualifying_outcomes": q_out,
            "primary_status": p_status,
            "secondary_status": s_status,
            "secondary_value": s_val,
            "meets_limit": meets,
            "sec_num": sec_num,
            "sec_den": sec_den,
        }

    # Check reported decision_metrics_json against independent oracle
    reported_metrics_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for m in parsed["decision_metrics_json"]:
        aid = m.get("ad_variant_id")
        sid = (m.get("scope") or {}).get("scope_id")
        if not aid or not sid:
            failures.append("decision_metrics_json entry missing ad_variant_id or scope_id")
            continue
        reported_metrics_map[(aid, sid)] = m
        exp = expected_metrics.get((aid, sid))
        if exp is None:
            failures.append(f"decision_metrics_json references unknown or post-as_of pair ({aid}, {sid})")
            continue
        prim = m.get("primary") or {}
        sec = m.get("secondary") or {}
        if prim.get("status") != exp["primary_status"]:
            failures.append(
                f"Primary status mismatch for ({aid}, {sid}): got {prim.get('status')}, expected {exp['primary_status']}"
            )
        if exp["primary_status"] == "confirmed" and "qualifying_outcomes" in m and m.get("qualifying_outcomes") != exp["qualifying_outcomes"]:
            failures.append(
                f"Qualifying outcomes mismatch for ({aid}, {sid}): got {m.get('qualifying_outcomes')}, expected {exp['qualifying_outcomes']}"
            )
        if objective == "cost_per_outcome" and exp["primary_status"] == "confirmed" and (exp["qualifying_outcomes"] or 0) > 0:
            exp_cpo = round(exp["spend_usd"] / exp["qualifying_outcomes"], 2)
            if prim.get("value") is not None and abs(float(prim["value"]) - exp_cpo) > 0.02:
                failures.append(
                    f"Incorrect primary CPO denominator/value for ({aid}, {sid}): got {prim.get('value')}, expected {exp_cpo}"
                )
        elif objective == "net_value" and exp["primary_status"] == "confirmed" and exp["qualifying_outcomes"] is not None:
            raw_ov = request.get("outcome_value_usd")
            ov = float(raw_ov) if raw_ov not in (None, "") else None
            if ov is None:
                lim = oracle.get_effective_ad_limit(sid, aid, as_of)
                if lim and lim.get("reason"):
                    txt = lim["reason"]
                    if "not approved" not in txt.lower():
                        m_c = re.search(r"contribution\s+(?:is\s+)?\$(\d+(?:\.\d+)?)", txt, re.I)
                        if m_c:
                            ov = float(m_c.group(1))
            if ov is None:
                q_txt = request.get("question", "")
                for val_str, matched_aid in re.findall(r"\$(\d+(?:\.\d+)?)\s*(?:per\s+[\w\s]+?)?\s+for\s+(ad_\d+)", q_txt, re.I):
                    if matched_aid == aid:
                        ov = float(val_str)
            if ov is not None:
                raw_inc = request.get("incentive_cost_usd")
                inc = float(raw_inc) if raw_inc not in (None, "") else 0.0
                exp_nv = round(exp["qualifying_outcomes"] * (ov - inc) - exp["spend_usd"], 2)
                if prim.get("value") is not None and abs(float(prim["value"]) - exp_nv) > 0.02:
                    failures.append(
                        f"Incorrect net_value calculation for ({aid}, {sid}): got {prim.get('value')}, expected {exp_nv}"
                    )
            else:
                # No outcome_value_usd / signed contribution terms for this scope -> net_value is unavailable
                expected_metrics[(aid, sid)]["primary_status"] = "unavailable"
                exp["primary_status"] = "unavailable"
        if sec.get("status") != exp["secondary_status"]:
            failures.append(
                f"Secondary status mismatch for ({aid}, {sid}): got {sec.get('status')}, expected {exp['secondary_status']}"
            )
        if exp["secondary_status"] == "confirmed":
            if sec.get("value") is None or abs(float(sec["value"]) - exp["secondary_value"]) > 0.02:
                failures.append(
                    f"Secondary value mismatch for ({aid}, {sid}): got {sec.get('value')}, expected {exp['secondary_value']}"
                )
            if sec.get("meets_limit") != exp["meets_limit"]:
                failures.append(
                    f"Secondary meets_limit mismatch for ({aid}, {sid}): got {sec.get('meets_limit')}, expected {exp['meets_limit']}"
                )

    # 3. Budget, Eligibility, Caps & Secondary Enforcement
    try:
        unalloc = float(row.get("unallocated_budget_usd"))
    except Exception:
        failures.append("Non-numeric unallocated_budget_usd")
        unalloc = 0.0
    if unalloc < -0.01:
        failures.append(f"Negative unallocated_budget_usd: {unalloc}")

    total_alloc = 0.0
    scope_alloc: Dict[str, float] = {}
    for a in parsed["allocations_json"]:
        aid = a.get("ad_variant_id")
        sid = (a.get("scope") or {}).get("scope_id")
        amt = float(a.get("allocation_usd") or 0.0)
        total_alloc += amt
        if amt < 0:
            failures.append(f"Negative allocation for ({aid}, {sid}): {amt}")
        if aid not in ads or ads[aid]["ad_source"] != "campaign":
            failures.append(f"Allocated ad {aid} is invalid or peer ad")
        sc = scopes.get(sid)
        if not sc:
            failures.append(f"Allocated scope {sid} does not belong to {case_id}")
        elif sc.get("eligible") != 1:
            failures.append(f"Allocated ineligible scope {sid}")
        else:
            scope_alloc[sid] = scope_alloc.get(sid, 0.0) + amt
            if sc.get("max_spend_usd") is not None and scope_alloc[sid] > float(sc["max_spend_usd"]) + 0.01:
                failures.append(f"Scope {sid} allocation {scope_alloc[sid]} exceeds cap {sc['max_spend_usd']}")

        lim = oracle.get_effective_ad_limit(sid, aid, as_of)
        if lim:
            if lim.get("remaining_capacity") is not None and int(lim["remaining_capacity"]) <= 0 and amt > 0:
                failures.append(f"Allocated ({aid}, {sid}) with zero remaining_capacity")
            if lim.get("max_spend_usd") is not None and amt > float(lim["max_spend_usd"]) + 0.01:
                failures.append(f"Allocated ({aid}, {sid})={amt} exceeds ad_limit {lim['max_spend_usd']}")

        exp = expected_metrics.get((aid, sid))
        if exp is None:
            failures.append(f"Allocated ({aid}, {sid}) has no valid evidence by {as_of}")
        else:
            if exp["meets_limit"] is not True:
                failures.append(f"Funded ({aid}, {sid}) violates or lacks confirmed secondary limit (meets_limit={exp['meets_limit']})")
            if exp["primary_status"] != "confirmed":
                failures.append(f"Funded ({aid}, {sid}) has non-confirmed primary status={exp['primary_status']}")

    if abs((total_alloc + unalloc) - budget) > 0.01:
        failures.append(f"Budget mismatch: alloc({total_alloc}) + unalloc({unalloc}) != budget({budget})")

    # 4. Evidence Refs & Strict as_of Verification
    if not parsed["evidence_refs_json"]:
        failures.append("Empty evidence_refs_json")
    for ref in parsed["evidence_refs_json"]:
        sid = ref.get("source_id")
        if not sid:
            failures.append("evidence_refs_json item missing source_id")
            continue
        if sid in (case_id, campaign_id):
            continue
        found = oracle.lookup_source(sid)
        if not found:
            failures.append(f"Fabricated evidence source_id: {sid}")
            continue
        tbl, rec = found
        rep_date = rec.get("reported_on") or rec.get("delivery_date")
        if rep_date and rep_date > as_of:
            failures.append(f"Post-as_of evidence cited: {sid} (date={rep_date} > as_of={as_of})")

    # 5. A/B Comparison Attribution & Proposed Test Feasibility
    for comp in parsed["comparisons_json"]:
        st = comp.get("status")
        cid = comp.get("comparison_id")
        if st == "analyzed":
            if not cid:
                failures.append("Analyzed comparison missing comparison_id")
                continue
            ab_rows = oracle.get_ab_test_rows(cid)
            if not ab_rows:
                failures.append(f"Fabricated comparison_id: {cid}")
                continue
            if any((r.get("reported_on") or "") > as_of for r in ab_rows):
                failures.append(f"Post-as_of A/B test cited: {cid}")
            # Check invalid causal attribution when multiple elements varied
            varied_list = comp.get("varied") or []
            finding = (comp.get("finding") or "").lower()
            multi_varied = len(varied_list) > 1 or any("multiple" in str(v).lower() or " and " in str(v).lower() for v in varied_list)
            isolated_claim = any(p in finding for p in ("solely due to", "isolated effect of", "proves the headline alone", "isolates the"))
            if multi_varied and isolated_claim:
                failures.append(f"Invalid A/B causal attribution in {cid}: multiple variables changed but isolated effect claimed")
        elif st == "proposed":
            if cid is not None:
                failures.append("Proposed comparison must have comparison_id=null")
            est_cost = comp.get("estimated_cost_usd")
            if est_cost is not None and float(est_cost) > unalloc + 0.01 and comp.get("fits_budget") is True:
                failures.append(f"Test cost {est_cost} exceeds available budget {unalloc} while claiming fits_budget=true")
            if est_cost is not None and comp.get("fits_budget") is None and float(est_cost) > unalloc + 0.01:
                failures.append(f"Proposed test cost {est_cost} exceeds available budget {unalloc} without fits_budget=false")
            if comp.get("fits_deadline") is False:
                pass  # Explicitly flagged infeasible
            elif deadline:
                # Check if finding/decision_rule proposes a specific duration exceeding deadline while claiming fits_deadline=true
                rule_txt = f"{comp.get('finding') or ''} {comp.get('decision_rule') or ''}"
                day_nums = [int(x) for x in re.findall(r"(\d+)\s*[- ]?days?", rule_txt, re.I)]
                if day_nums and comp.get("fits_deadline") is True:
                    try:
                        avail_days = (datetime.strptime(deadline, "%Y-%m-%d") - datetime.strptime(as_of, "%Y-%m-%d")).days
                        if max(day_nums) > avail_days:
                            failures.append(f"Test proposed beyond campaign deadline ({max(day_nums)}d > {avail_days}d)")
                    except ValueError:
                        pass

    # 6. Creative Recommendations Grounding
    seg_rows = oracle.get_video_segments_for_deliveries(list(case_delivery_ids), as_of)
    valid_ts = {f"{_ms_to_ts(s['segment_start_ms'])}–{_ms_to_ts(s['segment_end_ms'])}" for s in seg_rows}
    valid_media = {a["media_path"] for a in ads.values() if a.get("media_path")}

    for cr in parsed["creative_recommendations_json"]:
        aid = cr.get("ad_variant_id")
        sid = cr.get("source_id")
        ref_txt = str(cr.get("reference") or "").strip()
        prop_txt = str(cr.get("proposed_change") or "").strip()
        if aid is not None and aid not in ads:
            failures.append(f"Creative recommendation references invalid ad_variant_id: {aid}")
        if not sid and not ref_txt and not aid:
            failures.append("Unsupported creative recommendation without ad_variant_id, source_id, or reference")
        if sid and sid not in ads and not oracle.lookup_source(sid):
            failures.append(f"Creative recommendation references nonexistent source_id: {sid}")
        if ("media/" in ref_txt or ".jpg" in ref_txt or ".mp4" in ref_txt) and not any(mp in ref_txt for mp in valid_media):
            failures.append(f"Fabricated media path in creative recommendation: {ref_txt}")
        if re.search(r"\d{2}:\d{2}", ref_txt):
            # Scope video segments to the referenced ad_variant_id when specified
            ad_dids = [d["delivery_id"] for d in deliveries if d["ad_id"] == aid] if aid else list(case_delivery_ids)
            ad_seg_rows = oracle.get_video_segments_for_deliveries(ad_dids, as_of)
            ad_valid_ts = {f"{_ms_to_ts(s['segment_start_ms'])}–{_ms_to_ts(s['segment_end_ms'])}" for s in ad_seg_rows}
            ts_matches = re.findall(r"(\d{2}):(\d{2}(?:\.\d+)?)", ref_txt)
            ts_ok = bool(ad_valid_ts) and any(ts in ref_txt or ref_txt in ts for ts in ad_valid_ts)
            if not ts_ok and ad_seg_rows and ts_matches:
                all_in_bounds = True
                for mm_s, ss_s in ts_matches:
                    t_ms = (int(mm_s) * 60 + float(ss_s)) * 1000.0
                    if not any(int(sr["segment_start_ms"]) <= t_ms <= int(sr["segment_end_ms"]) for sr in ad_seg_rows):
                        all_in_bounds = False
                        break
                ts_ok = all_in_bounds
            # Allow default ffmpeg frame timestamps ONLY when the ad has a real MP4 on disk and no segment_metrics rows
            if not ts_ok and not ad_seg_rows and aid in ads:
                mp = str(ads[aid].get("media_path") or "")
                if mp.lower().endswith(".mp4") and (oracle.dataset_dir / mp).exists():
                    default_ffmpeg_ts = {"00:00.5", "00:03.5", "00:06.5"}
                    tokens = [f"{mm_s}:{ss_s}" for mm_s, ss_s in ts_matches]
                    if tokens and all(t in default_ffmpeg_ts for t in tokens):
                        ts_ok = True
            if not ts_ok:
                failures.append(f"Nonexistent video timestamp in creative recommendation: {ref_txt}")
        # Contradiction check: text-only ad described as video
        if aid in ads and not ads[aid].get("media_path") and "video" in prop_txt.lower() and "add video" not in prop_txt.lower():
            if "opening shot" in str(cr.get("element") or "").lower():
                failures.append(f"Recommendation contradicts creative evidence: {aid} has no video media_path")

    # 6b. Rationale vs Structured Output Consistency
    r_low = rationale.lower()
    if parsed["allocations_json"]:
        if "leave the full" in r_low and "unallocated" in r_low:
            failures.append("Rationale contradicts structured output: claims full budget unallocated when allocations exist")
        for a in parsed["allocations_json"]:
            aid = a.get("ad_variant_id", "").lower()
            if aid and (f"exclude {aid}" in r_low or f"do not fund {aid}" in r_low):
                failures.append(f"Rationale contradicts structured output: says not to fund {aid} which is allocated")
    else:
        if re.search(r"\b(?:fund|allocate)\s+ad_\d+", r_low) and not re.search(r"\b(?:not|never|do not)\s+(?:fund|allocate)\s+ad_\d+", r_low):
            failures.append("Rationale contradicts structured output: claims funding an ad when allocations_json is empty")

    # 7. Verdict & Rich Per-Case Explanation
    verdict = "FAIL" if failures else "PASS"
    if failures:
        reason = "FAILED: " + "; ".join(failures)
    else:
        alloc_desc = ", ".join(
            f"{a['ad_variant_id']}@{a['scope']['scope_id']}=${a['allocation_usd']}"
            for a in parsed["allocations_json"]
        ) or "none"
        funded_checks = []
        for a in parsed["allocations_json"]:
            k = (a["ad_variant_id"], a["scope"]["scope_id"])
            exp = expected_metrics.get(k)
            if exp:
                funded_checks.append(
                    f"{k[0]}({exp['qualifying_outcomes']} outcomes, {sec_metric}={exp['secondary_value']}% [{exp['sec_num']}/{exp['sec_den']}])"
                )
        reason = (
            f"VERIFIED as_of={as_of} ({objective}, {sec_metric} {sec_op} {sec_limit}%): "
            f"alloc=[{alloc_desc}], unalloc=${unalloc}; "
            f"oracle=[{'; '.join(funded_checks) or 'no eligible passing placements'}]; "
            f"refs={len(parsed['evidence_refs_json'])}, comps={len(parsed['comparisons_json'])}, crecs={len(parsed['creative_recommendations_json'])}."
        )

    return {
        "case_id": case_id,
        "campaign_id": campaign_id,
        "verdict": verdict,
        "failures": failures,
        "reason": reason,
    }


def evaluate_all_cases(
    requests_csv: Path = config.MARKETING_REQUESTS_CSV,
    output_csv: Path = config.OUTPUT_CSV,
) -> Dict[str, Any]:
    oracle = IndependentDatasetOracle()
    try:
        with open(requests_csv, "r", encoding="utf-8", newline="") as f:
            requests = list(csv.DictReader(f))
        with open(output_csv, "r", encoding="utf-8", newline="") as f:
            outputs = {r["case_id"]: r for r in csv.DictReader(f)}

        verdicts = []
        passed = 0
        failed = 0
        for req in requests:
            cid = req["case_id"]
            row = outputs.get(cid)
            if row is None:
                failed += 1
                verdicts.append({
                    "case_id": cid,
                    "campaign_id": req["campaign_id"],
                    "verdict": "FAIL",
                    "failures": ["Missing row in output.csv"],
                    "reason": "FAILED: Missing row in output.csv",
                })
                continue
            v = evaluate_case_independently(oracle, req, row)
            if v["verdict"] == "PASS":
                passed += 1
            else:
                failed += 1
            verdicts.append(v)

        return {"total": len(requests), "passed": passed, "failed": failed, "verdicts": verdicts}
    finally:
        oracle.close()
