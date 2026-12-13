from typing import Any, Dict, List, Tuple


def _ms_to_ts(ms: int) -> str:
    sec = ms / 1000.0
    m = int(sec // 60)
    s = sec - m * 60
    if s == int(s):
        return f"{m:02d}:{int(s):02d}"
    return f"{m:02d}:{s:04.1f}"


def inspect_creatives(
    retriever: Any,
    request: Dict[str, Any],
    metrics_list: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """
    Inspect video segments, ad copy/CTA, media paths, and peer ads to generate
    evidence-grounded creative recommendations.
    """
    as_of = request["as_of"]
    q_lower = (request.get("question") or "").lower()
    recs: List[Dict[str, Any]] = []
    evidence_refs: List[Dict[str, str]] = []

    # 1. Check video segment metrics on case deliveries
    best_seg_rec = None
    best_cta_score = -1
    for m in metrics_list:
        aid = m["ad_variant_id"]
        for did in m.get("delivery_ids", []):
            segs = retriever.get_video_segments(did, as_of)
            if not segs:
                continue
            # Look for a non-opening segment (start_ms > 0) with strong CTA clicks
            for s in segs:
                if s["segment_start_ms"] > 0 and (s.get("cta_clicks") or 0) > best_cta_score:
                    best_cta_score = int(s["cta_clicks"] or 0)
                    ts_range = f"{_ms_to_ts(s['segment_start_ms'])}–{_ms_to_ts(s['segment_end_ms'])}"
                    best_seg_rec = {
                        "ad_variant_id": aid,
                        "element": "video opening",
                        "reference": ts_range,
                        "proposed_change": (
                            f"Test an edited cut of {aid} that opens with the {ts_range} segment "
                            f"({s['cta_clicks']} CTA clicks from {s['playbacks_at_start']} playbacks)."
                        ),
                        "source_id": s["segment_report_id"],
                    }

    if best_seg_rec and best_cta_score > 0:
        recs.append(best_seg_rec)
        evidence_refs.append({
            "source_id": best_seg_rec["source_id"],
            "detail": f"Segment {best_seg_rec['reference']} of {best_seg_rec['ad_variant_id']} drove {best_cta_score} CTA clicks.",
        })

    # 2. If no video segment rec and question asks for creative/copy/new ad, inspect copy & peer ads
    asks_creative = any(
        k in q_lower
        for k in ["creative", "copy", "headline", "cta", "video", "image", "opening", "new ad", "brief", "test"]
    )
    if not recs and asks_creative and metrics_list:
        # Pick top eligible or reviewed campaign ad
        target_ad_id = metrics_list[0]["ad_variant_id"]
        ad = retriever.ads_by_id.get(target_ad_id, {})
        copy_txt = ad.get("ad_copy") or ""
        cta_txt = ad.get("cta") or ""
        media_path = ad.get("media_path") or ""
        first_sentence = copy_txt.split(".")[0].strip() if copy_txt else ""
        recs.append({
            "ad_variant_id": target_ad_id,
            "element": "ad copy and CTA" if copy_txt else "creative asset",
            "reference": first_sentence[:120] if first_sentence else media_path,
            "proposed_change": (
                f"Test a focused variant of {target_ad_id} aligning the opening line and '{cta_txt}' CTA "
                f"with the qualifying outcome and secondary limit."
            ),
            "source_id": target_ad_id,
        })
        evidence_refs.append({
            "source_id": target_ad_id,
            "detail": f"Creative metadata for {target_ad_id} (CTA: '{cta_txt}', media: '{media_path}').",
        })

    return recs, evidence_refs
