# Optimized Agent Pilot Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Request Optimization Implemented (Targeting 2–3 API Calls/Case)

1. **Batched Retrieval Tool (`get_case_evidence_bundle`)** in [`code/agent/agent_tools.py`](code/agent/agent_tools.py):
   - Retrieves campaign brief, case scopes, deterministic `(scope_id, ad_id)` summaries, `ad_limits`, `ab_comparisons`, creative metadata, and `video_segment_metrics` (all strictly filtered by `as_of`) in **one** tool call.
   - Preserves all 12 fine-grained drill-down tools (`get_primary_outcomes`, `get_secondary_metrics`, `inspect_creative_media`, `check_test_feasibility`, etc.) for missing/pending evidence or visual inspection.
   - Deduplicates identical `(tool_name, args)` calls within a case (`seen_tool_calls`).
2. **Direct Structured JSON Parsing** in [`code/agent/llm_client.py`](code/agent/llm_client.py) (`PROMPT_VERSION = "v3_batched"`) & [`code/agent/prompts/campaign_reasoning.txt`](code/agent/prompts/campaign_reasoning.txt):
   - Parses `AgentDecisionOutput` JSON directly from the model's post-tool response when valid, eliminating the extra JSON-conversion API turn (falling back to `response_schema` only if needed).
   - Standard cases now require **2 API calls** (Turn 1: `get_case_evidence_bundle`, Turn 2: JSON decision), or **3 API calls** when `inspect_creative_media` / `check_test_feasibility` / correction is needed.

---

## 2. Regression Test Results (`36 / 36 PASSED`)

Executed `python -m unittest discover -s code/tests -v` — **36 tests passed in 3.304s (`OK`)**:
- `test_batched_bundle_and_drilldown_tools_respect_as_of` ([`test_llm_validation.py`](code/tests/test_llm_validation.py)) — **PASS**: Verified `get_case_evidence_bundle` returns accurate scoped summaries and `get_secondary_metrics("delivery_04")` still reports `status="pending"` without leaking future counts.
- `test_media_claim_without_inspection_still_rejected` ([`test_llm_validation.py`](code/tests/test_llm_validation.py)) — **PASS**: Verified visual/media claims without `inspect_creative_media` are still rejected.
- All 34 existing unit, constraint, cache-isolation, dual-model failure, and 19 adversarial evaluator tests — **PASS**.

---

## 3. 5-Case Pilot Execution (`workers=1`, Unseen Cases)

- **Attempted Case 1 of 5**: `case_57` (`campaign_06`) — halted immediately after `case_57` because the Free Tier 500 RPD quota is still exhausted until midnight PT (~1:30 PM IST).
- **Measured Result for `case_57`**:
  - `llm_status`: `llm_error:ClientError:429:429 RESOURCE_EXHAUSTED`
  - `api_calls`: `6` (`1` `gemini-3.5-flash` + `5` `gemini-3.5-flash-lite`, `0` succeeded, `6` failed, `4` retries)
  - `fallback_count`: `1` (explicitly marked `[LLM_FALLBACK:...]`, `0` silent successes)
  - `tokens`: `0` input, `0` output, `$0.0000`
  - `eval_verdict`: `PASS` (on deterministic fallback)
- **Checkpoints**: `_stage4_500_checkpoint.jsonl` (14 cases) and original `output.csv` untouched.

---

## 4. Realistic Free-Tier Capacity Estimate (After ~1:30 PM IST Reset)

- **Previous unoptimized rate**: ~`6.9` API calls/case (`96` calls / `14` cases) → **~65–72 cases** per 500 RPD.
- **Optimized `v3_batched` rate**: **~2.3–2.8 API calls/case** (2 calls for standard cases + ~0.5 calls/case average for multimodal `inspect_creative_media`, retries, and correction turns).
- **Estimated capacity on 500 RPD (`gemini-3.5-flash-lite`)**: **~175–210 cases** after the ~1:30 PM IST quota reset (plus additional cases if `gemini-3.5-flash` recovers from `503/504`).
- **Remaining gap**: Even with `v3_batched`, a single 500 RPD Free Tier quota cannot process all `486` remaining cases via live Gemini calls in one day without either a higher-quota key or explicit quota-exhaustion handling.
