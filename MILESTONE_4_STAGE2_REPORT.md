# Milestone 4 — Stage 2 Report (37 Sample Cases)

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-12  
**Input**: `dataset/sample_marketing_requests.csv` (37 cases)  
**Outputs**: `code/evaluation/_stage2_sample37_output.csv`, `code/evaluation/_stage2_sample37_trace.jsonl`  
**Original `output.csv`**: Untouched (`sha256: f9cd24fc831d`)

---

## A. Reference Comparison vs. `dataset/sample_output.csv`

| Field | Exact / Match Rate | Notes & Explanation of Differences |
|---|---|---|
| `allocations_json` | **32 / 37** | 5 differences (`case_04`, `case_07`, `case_08`, `case_10`, `case_35`): `case_04`, `case_08` are valid conservative under-cap allocations by Gemini; `case_07` & `case_35` included `$0.0` placeholder entries; `case_10` missed second eligible scope `scope_42`. |
| `unallocated_budget_usd` | **33 / 37** | Matches `budget - sum(allocations)` on all 37; 4 diffs correspond directly to the 4 allocation amount differences above. |
| `decision_metrics_json` | **37 / 37** | 100% exact match on all common `(ad_variant_id, scope_id)` primary & secondary values, statuses, and `meets_limit`. |
| `creative_recommendations_json` | **17 / 37** | Presence/non-empty match; LLM cases generated grounded creative recs where reference had `[]`, while deterministic fallback omitted creative recs when no video segment or explicit creative keyword was triggered. |
| `comparisons_json` | **13 / 37** | Presence/non-empty match; differences reflect LLM proposing follow-up tests on additional cases vs reference `[]`. |
| `evidence_refs_json` | **37 / 37 valid** | All 37 cases contain valid, non-empty `source_id` citations within `as_of`. |
| `rationale` | **37 / 37 present** | 8 LLM-generated rationales + 29 deterministic fallback rationales; no rationale contradicted its structured decision. |

---

## B. Independent Evaluator Results

- **PASS**: **36 / 37**
- **FAIL**: **1 / 37** (`case_07`)
  - **Exact Failure**: `Test cost 150.0 exceeds available budget 62.0 while claiming fits_budget=true`
  - **Root Cause**: The LLM proposed a `$150` test on `case_07` while leaving `$62` unallocated and set `fits_budget=true`. Our in-loop `output_validator.py` did not yet reject `fits_budget=true` when `estimated_cost_usd > unallocated_budget_usd`, whereas the independent evaluator caught it immediately.

---

## C. Agentic Behavior

- **Cases with actual Gemini tool-calling trajectories**: **18 / 37** (10 of which hit `ClientError` mid-trajectory).
- **Completed LLM-driven decisions**: **8 / 37** (`7` `cache_hit`, `1` `llm_ok`).
- **Cases using `inspect_creative_media`**: **1 / 37** (`case_01`).
- **Models used**: `gemini-3.5-flash` (`19` cases started), `gemini-3.5-flash-lite` (`18` cases via explicit fallback).
- **Deterministic fallbacks**: **29 / 37** (all `llm_error:ClientError` — **zero silent failures**, all explicitly recorded in `_stage2_sample37_trace.jsonl`).
- **Material LLM influence**: Confirmed on the 8 LLM-completed cases (`case_04`, `case_07`, `case_08`, `case_10` produced distinct Gemini-chosen allocations and creative/test proposals rather than deterministic copies).

---

## D. Efficiency, 429/503/504 Investigation & Next Fixes

- **Requests Processed**: `37`
- **Model Calls**: `206` (`55` succeeded, `151` failed, `122` retries, `7` cache hits, `29` fallbacks)
- **Tool Calls**: `234`
- **Tokens**: `192,821` input + `9,929` output = `202,750` total (`5,479.73` avg/request)
- **Estimated Cost**: `$0.01758` (`$0.000475` / request)
- **Wall-Clock Duration**: `2m14s` (`--workers 4`)

### Why 29 `ClientError` Fallbacks Occurred
1. Running `--workers 4` in parallel triggered **429 rate-limit (`RESOURCE_EXHAUSTED`)** errors on the Gemini API alongside `gemini-3.5-flash` 503/504 errors.
2. With `effective_retries = 2` and `max_sleep = 8s`, concurrent threads exhausted retries before the rate-limit window reset.

### Concrete Fixes Needed Before Stage 3/4
1. **Rate-limit pacing**: Use `--workers 1` or `--workers 2` with longer 429 exponential backoff so `ClientError` rate-limit fallbacks drop to near zero.
2. **In-loop validator fix**: Update `code/validation/output_validator.py` to reject `allocation_usd <= 0` entries and `fits_budget=true` when `estimated_cost_usd > unallocated_budget_usd` (catching `case_07` inside the agent's correction turn).

---

## E. Regression

- `python -m unittest discover -s code/tests -v`: **27 / 27 passed** (`2.037s`).
