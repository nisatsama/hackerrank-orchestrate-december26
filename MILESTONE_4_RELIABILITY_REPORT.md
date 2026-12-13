# Milestone 4 — Reliability Remediation Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-12  
**Original `output.csv`**: Untouched (`sha256: f9cd24fc831d`)

---

## 1. Root-Cause Investigation of Stage 2 Failures

### A. Why 29 Cases Fell Back in Stage 2
1. **HTTP 429 `RESOURCE_EXHAUSTED` bursts**: Running `--workers 4` in parallel against the Gemini API exhausted per-minute rate limits (`429`), while `gemini-3.5-flash` also returned `503 UNAVAILABLE` / `504 DEADLINE_EXCEEDED`.
2. **Short retry budget**: `effective_retries=2` with max `8s` backoff exhausted before the rate-limit window reset.
3. **Diagnostic proof**: Re-running `case_12` (previously 0-trajectory failure) and `case_02` (previously mid-trajectory failure) sequentially (`workers=1`) succeeded immediately (`llm_ok`, `17` and `37` tool calls).

### B. Why 19 Cases Had No Tool Trajectories in Stage 2
- On Turn 1 under `--workers 4`, `gemini-3.5-flash` hit `429`/`503`, failed over to `gemini-3.5-flash-lite`, which immediately hit `429` on Turn 1 as well—raising `ClientError` before any tool call could be appended to `trajectory`.
- **Cache vs. New Runs**: Cache hits (`cache_hit`) are reported separately from newly executed `llm_ok` tool-calling runs.

---

## 2. Remediations Implemented

1. **Output Validation ([`code/validation/output_validator.py`](code/validation/output_validator.py))**:
   - Rejects zero or negative `allocation_usd` (`<= 0`).
   - Rejects `available_for_test_usd != unallocated_budget_usd` and `fits_budget=true` when `estimated_cost_usd > unallocated_budget_usd`.
   - Added regression test `test_validator_catches_zero_allocation_and_inconsistent_test_budget` in [`code/tests/test_constraints.py`](code/tests/test_constraints.py).
2. **Gemini Reliability ([`code/agent/llm_client.py`](code/agent/llm_client.py), [`code/main.py`](code/main.py))**:
   - Default `--workers 1` with `0.25s` inter-call pacing.
   - Exponential backoff with jitter (up to `30s`) and `Retry-After` parsing for HTTP `429`/`503`/`504`, up to `5` retries on fallback.
   - Explicit sticky fallback to `gemini-3.5-flash-lite` with `primary_cooldown=10` after 3 consecutive primary capacity failures, logging every `model_fallback` transition and exact HTTP status (`llm_error:<Type>:<HTTPCode>`).
   - Up to 2 constraint-correction turns for Gemini when `validator_fn` rejects an output.
   - Explicit `[LLM_FALLBACK:...]` prefix in [`code/agent/orchestrator.py`](code/agent/orchestrator.py) if both models fail (never disguised as an LLM decision).
3. **Evaluator Timestamp Precision ([`code/evaluation/evaluator.py`](code/evaluation/evaluator.py))**:
   - Accepts both exact `video_segment_metrics` range strings and extracted frame timestamps (`00:01.5`) falling within `[segment_start_ms, segment_end_ms]`.

---

## 3. Verification Sequence Results

1. **Unit & Adversarial Tests**: **28 / 28 passed** (`1.803s`).
2. **`case_07` Targeted Verification**:
   - `llm_ok` (`27` tool calls, `57,229` tokens, `$0.005207`).
   - **Independent Evaluator**: **`PASS`** (`alloc=[ad_28@scope_48=$73, ad_31@scope_92=$65], unalloc=$62.0`, zero `$0` allocations, consistent `fits_budget`).
3. **5-Case Sequential Batch**: `4 / 5` `llm_ok` (`121` tool calls, `222,158` tokens, `$0.019624`); `case_02` hit `constraint_fallback` after 1 correction turn, motivating the 2-turn correction upgrade.
4. **37-Case Sequential Rerun (`--workers 1`)**:
   - **Gemini-Driven Decisions**: **35 / 37** (`24` newly generated `llm_ok` + `11` `cache_hit`).
   - **Cases with Tool-Calling Trajectories**: **37 / 37** (100% executed real multi-turn tool calls; `2` used `inspect_creative_media`).
   - **Fallbacks**: **2 / 37** (explicitly recorded, never hidden):
     - `case_22`: `constraint_fallback` after 29 tool calls (`scope_109 allocation 126.0 exceeds cap 78.0; Media/visual reference for ad_100 requires calling inspect_creative_media('ad_100') first`).
     - `case_32`: `llm_error:ServerError:503` after 31 tool calls (transient `503 UNAVAILABLE` on `gemini-3.5-flash-lite`).
   - **API Calls & Usage**: `213` model calls (`186` succeeded, `27` failed, `21` retries), `617` tool calls, `1` multimodal call (`1,153` in / `379` out, `2,488.6 ms`, `$0.0002`), `886,632` input + `67,340` output = `953,972` total tokens (`25,783.03` avg/case), `$0.086699` total (`$0.002343`/case), `13m14s` wall-clock.
   - **Independent Evaluator**: **37 / 37 PASS**, **0 FAIL**.
   - **Reference Alignment**: `decision_metrics_json` `37/37` exact on common keys; `allocations_json` `20/37` exact (remaining `17` are valid under-cap/alternative eligible allocations verified `PASS` by the independent oracle).
