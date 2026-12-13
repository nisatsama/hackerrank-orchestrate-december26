import csv
import hashlib
import json
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config
from tools.brief_retriever import BriefRetriever
from tools.evidence_retriever import EvidenceRetriever
from agent.usage_tracker import UsageTracker
from agent.groq_client import GroqLLMClient
from agent.llm_client import GeminiLLMClient
from agent.multi_provider_client import MultiProviderLLMClient
from agent.multimodal_inspector import MultimodalCreativeInspector
from agent.llm_reasoner import LLMReasoner
from agent.orchestrator import CampaignOrchestrator
from validation.output_validator import validate_case_output
from evaluation.evaluator import IndependentDatasetOracle, evaluate_case_independently


EXPECTED_ORIG_SHA256 = "f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa"
IST = timezone(timedelta(hours=5, minutes=30))
# Stop safely 45 minutes before 18:00 IST deadline
CUTOFF_DT = datetime(2026, 12, 13, 17, 15, 0, tzinfo=IST)


def _orig_sha256() -> str:
    return hashlib.sha256((config.ROOT_DIR / "output.csv").read_bytes()).hexdigest()


def main() -> None:
    if _orig_sha256() != EXPECTED_ORIG_SHA256:
        raise RuntimeError("Pre-run safeguard failed: original output.csv SHA-256 mismatch!")

    brief_ret = BriefRetriever()
    ev_ret = EvidenceRetriever()
    tracker = UsageTracker(provider="groq", model=config.GROQ_MODEL)
    groq_c = GroqLLMClient(usage_tracker=tracker)
    gemini_c = GeminiLLMClient(model="gemini-3.5-flash", timeout_seconds=20.0, usage_tracker=tracker) if config.GEMINI_API_KEY else None
    mp_client = MultiProviderLLMClient(groq_c, gemini_c, "groq", "google-gemini")
    mm = MultimodalCreativeInspector(model="gemini-3.5-flash", usage_tracker=tracker)
    reasoner = LLMReasoner(mp_client, multimodal_inspector=mm)
    orch = CampaignOrchestrator(brief_ret, ev_ret, tracker, llm_reasoner=reasoner)
    oracle = IndependentDatasetOracle()

    with open(config.MARKETING_REQUESTS_CSV, "r", encoding="utf-8", newline="") as f:
        requests = list(csv.DictReader(f))

    out_csv = config.ROOT_DIR / "output_candidate_500.csv"
    ckpt_jsonl = config.EVALUATION_DIR / "_stage4_500_checkpoint.jsonl"
    trace_jsonl = config.EVALUATION_DIR / "scored_traces_500.jsonl"

    completed_by_id = {}
    if ckpt_jsonl.exists():
        for line in ckpt_jsonl.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                completed_by_id[rec["case_id"]] = rec

    consecutive_fallbacks = 0
    consecutive_eval_fails = 0
    new_completed = 0
    fresh_groq = 0
    fresh_gemini = 0
    cache_hits = 0
    new_fallbacks = 0
    new_eval_pass = 0
    new_eval_fail = 0
    halted_reason = None
    t_start = time.perf_counter()

    try:
        for idx, req in enumerate(requests, 1):
            cid = req["case_id"]
            if cid in completed_by_id:
                continue

            if datetime.now(IST) >= CUTOFF_DT:
                halted_reason = f"Reached deadline safety cutoff (17:15 IST) at {cid} ({len(completed_by_id)}/500)"
                break

            if _orig_sha256() != EXPECTED_ORIG_SHA256:
                halted_reason = f"Original output.csv modified unexpectedly at {cid}"
                break

            b_calls = tracker.model_calls
            b_succ = tracker.successful_calls
            b_fail = tracker.failed_calls
            b_ret = tracker.retries
            b_tools = tracker.tool_calls
            b_in = tracker.input_tokens
            b_out = tracker.output_tokens
            b_cost = tracker.estimated_cost_usd

            t0 = time.perf_counter()
            full_row = orch.process_request(req)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)

            llm_status = full_row.pop("_llm_status", "deterministic_only")
            model_used = full_row.pop("_model_used", "evidence-engine-v1")
            provider_used = full_row.pop("_provider_used", "deterministic-local")
            trajectory = full_row.pop("_trajectory", [])

            val_errs = validate_case_output(ev_ret, req, full_row)
            ev_res = evaluate_case_independently(oracle, req, full_row)

            if llm_status == "llm_ok":
                provenance = f"fresh_{provider_used}"
                consecutive_fallbacks = 0
                if provider_used == "groq":
                    fresh_groq += 1
                else:
                    fresh_gemini += 1
            elif llm_status == "cache_hit":
                provenance = "cache_hit"
                consecutive_fallbacks = 0
                cache_hits += 1
            else:
                provenance = "fallback"
                consecutive_fallbacks += 1
                new_fallbacks += 1

            if ev_res["verdict"] == "PASS":
                consecutive_eval_fails = 0
                new_eval_pass += 1
            else:
                consecutive_eval_fails += 1
                new_eval_fail += 1

            rec = {
                "case_id": cid,
                "campaign_id": req["campaign_id"],
                "provenance": provenance,
                "provider_used": provider_used,
                "llm_status": llm_status,
                "model_used": model_used,
                "attempts": tracker.model_calls - b_calls,
                "successes": tracker.successful_calls - b_succ,
                "failures": tracker.failed_calls - b_fail,
                "retries": tracker.retries - b_ret,
                "tool_calls": tracker.tool_calls - b_tools,
                "input_tokens": tracker.input_tokens - b_in,
                "output_tokens": tracker.output_tokens - b_out,
                "estimated_cost_usd": round(tracker.estimated_cost_usd - b_cost, 6),
                "latency_ms": latency_ms,
                "validation_errors": val_errs,
                "eval_verdict": ev_res["verdict"],
                "eval_failures": ev_res["failures"],
                "eval_reason": ev_res["reason"],
                "tool_trajectory": trajectory,
                "row": full_row,
            }
            completed_by_id[cid] = rec
            new_completed += 1
            with open(ckpt_jsonl, "a", encoding="utf-8", newline="\n") as cf:
                cf.write(json.dumps(rec, ensure_ascii=False) + "\n")

            if new_completed % 25 == 0:
                elapsed_s = time.perf_counter() - t_start
                rate = new_completed / max(elapsed_s, 1.0)
                rem_cases = len(requests) - len(completed_by_id)
                est_rem_min = round((rem_cases / max(rate, 1e-6)) / 60.0, 1)
                print(
                    f"[PROGRESS {len(completed_by_id)}/500 | rem={rem_cases}] "
                    f"fresh_groq={fresh_groq}, fresh_gemini={fresh_gemini}, cache={cache_hits}, fallbacks={new_fallbacks} | "
                    f"eval=({new_eval_pass}P/{new_eval_fail}F) | "
                    f"per_provider={dict(tracker.per_provider)} | est_rem_min={est_rem_min}m",
                    flush=True,
                )

            if consecutive_fallbacks > 5:
                halted_reason = f"More than 5 consecutive fallbacks at {cid} ({len(completed_by_id)}/500)"
                break
            if consecutive_eval_fails > 5:
                halted_reason = f"More than 5 consecutive eval FAILs at {cid} ({len(completed_by_id)}/500)"
                break
    finally:
        oracle.close()

    ordered_recs = [completed_by_id[r["case_id"]] for r in requests if r["case_id"] in completed_by_id]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=config.OUTPUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for rec in ordered_recs:
            writer.writerow(rec["row"])

    with open(trace_jsonl, "w", encoding="utf-8", newline="\n") as tf:
        for rec in ordered_recs:
            tr = {k: v for k, v in rec.items() if k != "row"}
            tf.write(json.dumps(tr, ensure_ascii=False) + "\n")

    summary = {
        "halted_reason": halted_reason,
        "completed_cases": len(ordered_recs),
        "total_requests": len(requests),
        "new_completed": new_completed,
        "fresh_groq": fresh_groq,
        "fresh_gemini": fresh_gemini,
        "cache_hits": cache_hits,
        "new_fallbacks": new_fallbacks,
        "total_eval_pass": sum(1 for r in ordered_recs if r["eval_verdict"] == "PASS"),
        "total_eval_fail": sum(1 for r in ordered_recs if r["eval_verdict"] == "FAIL"),
        "orig_output_sha256_ok": _orig_sha256() == EXPECTED_ORIG_SHA256,
        "usage": tracker.to_dict(),
    }
    print("STAGE4_RESUME_SUMMARY:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
