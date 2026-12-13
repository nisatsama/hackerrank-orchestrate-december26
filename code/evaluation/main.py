import json
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config
from evaluation.evaluator import evaluate_all_cases
from main import run_pipeline


def write_evaluation_reports(run_summary: dict, eval_res: dict) -> None:
    lines = [
        "# Evaluation Report — Scored Requests (500 Cases)",
        "",
        f"- **Total Scored Cases**: {eval_res['total']}",
        f"- **Passed**: {eval_res['passed']}",
        f"- **Failed**: {eval_res['failed']}",
        "",
        "Each case was checked for: (1) brief & scope evidence retrieval, (2) strict `as_of` cutoff filtering, "
        "(3) deterministic primary/secondary metric reconstruction, (4) A/B comparison validity, "
        "(5) creative evidence grounding, (6) primary objective alignment, (7) secondary limit compliance, "
        "(8) budget & cap reconciliation, (9) output JSON schema validity, and (10) provenance.",
        "",
        "| case_id | campaign_id | verdict | reason |",
        "| --- | --- | --- | --- |",
    ]
    for v in eval_res["verdicts"]:
        reason_clean = v["reason"].replace("|", "/").replace("\n", " ")
        lines.append(f"| {v['case_id']} | {v['campaign_id']} | {v['verdict']} | {reason_clean} |")

    config.EVALUATION_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    u = run_summary["usage"]
    usage_lines = [
        "# Token Usage and Cost Report",
        "",
        "## Summary (Final Full-Dataset Run)",
        "",
        f"- **Requests Processed**: {u['requests_processed']}",
        f"- **Model Provider**: `{u['provider']}`",
        f"- **Model Name**: `{u['model']}`",
        f"- **API Calls (Total)**: {u['model_calls']}",
        f"- **Successful Calls**: {u['successful_calls']}",
        f"- **Failed Calls**: {u['failed_calls']}",
        f"- **Cache Hits**: {u['cache_hits']}",
        f"- **Fallback Count**: {u['fallback_count']}",
        f"- **Input Tokens**: {u['input_tokens']}",
        f"- **Output Tokens**: {u['output_tokens']}",
        f"- **Total Tokens**: {u['total_tokens']}",
        f"- **Average Tokens per Request**: {u['avg_tokens_per_request']}",
        f"- **Estimated Total Cost (USD)**: ${u['estimated_cost_usd']:.6f}",
        f"- **Estimated Cost per Request (USD)**: ${u['estimated_cost_per_request_usd']:.6f}",
        "",
        "## Per-Model Breakdown",
        "",
        "| Provider | Model | Requests | API Calls | Success | Failed | Cache Hits | Fallbacks | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        (
            f"| {u['provider']} | {u['model']} | {u['requests_processed']} | {u['model_calls']} | "
            f"{u['successful_calls']} | {u['failed_calls']} | {u['cache_hits']} | {u['fallback_count']} | "
            f"{u['input_tokens']} | {u['output_tokens']} | {u['total_tokens']} | ${u['estimated_cost_usd']:.6f} |"
        ),
        "",
        "## Notes",
        "",
        "- Token counts (`input_tokens`, `output_tokens`) are taken directly from Gemini API `usage_metadata`.",
        "- Cost is estimated at `$0.15 / 1M` input tokens and `$0.60 / 1M` output tokens.",
        "- All numeric allocations, metrics, and constraints remain deterministically computed and validated in Python.",
    ]
    config.USAGE_REPORT_MD.write_text("\n".join(usage_lines) + "\n", encoding="utf-8")


def main() -> None:
    run_summary = run_pipeline(
        config.MARKETING_REQUESTS_CSV,
        config.OUTPUT_CSV,
        config.EVALUATION_DIR / "scored_traces.jsonl",
    )
    eval_res = evaluate_all_cases()
    write_evaluation_reports(run_summary, eval_res)
    print(json.dumps({
        "run": run_summary,
        "evaluation": {
            "total": eval_res["total"],
            "passed": eval_res["passed"],
            "failed": eval_res["failed"],
        },
    }, indent=2))


if __name__ == "__main__":
    main()
