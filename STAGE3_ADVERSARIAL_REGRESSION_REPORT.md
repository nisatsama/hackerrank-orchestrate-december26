# Stage 3 Adversarial Regression Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Test Suite Execution (`32 / 32 PASSED`)

Executed `python -m unittest discover -s code/tests -v` — **32 tests passed in 4.604s (`OK`)**:

### A. Adversarial Evaluator Scenarios (`17 / 17` Rejected as `FAIL`)
In [`code/tests/test_adversarial_evaluator.py`](code/tests/test_adversarial_evaluator.py):
1. `test_01_rejects_post_as_of_evidence` — **PASS** (rejects `Post-as_of` report)
2. `test_02_rejects_ineligible_placement` — **PASS** (rejects `eligible=0` scope)
3. `test_03_rejects_incorrect_primary_denominator` — **PASS** (rejects wrong CPO denominator)
4. `test_04_rejects_secondary_limit_violation` — **PASS** (rejects failed secondary rate)
5. `test_05_rejects_pending_metric_treated_as_confirmed` — **PASS** (rejects `pending` marked `confirmed`)
6. `test_06_rejects_invalid_ab_causal_attribution` — **PASS** (rejects isolated claim on multi-varied test)
7. `test_07_rejects_unsupported_creative_recommendation` — **PASS** (rejects rec without IDs/reference)
8. `test_08_rejects_test_cost_exceeding_available_budget` — **PASS** (rejects unaffordable test claiming `fits_budget=true`)
9. `test_09_rejects_invented_ids` — **PASS** (rejects `outcome-report_99999`)
10. `test_10_rejects_budget_arithmetic_mismatch` — **PASS** (rejects `alloc + unalloc != budget`)
11. `test_11_rejects_fabricated_media_path` — **PASS** (rejects `media/fake/missing.jpg`)
12. `test_12_rejects_nonexistent_video_timestamp` — **PASS** (rejects `00:55–00:59`)
13. `test_13_rejects_contradicting_creative_evidence` — **PASS** (rejects video edit on text-only `ad_12`)
14. `test_14_rejects_allocation_exceeding_placement_cap` — **PASS** (rejects exceeding `ad_limit`)
15. `test_15_rejects_test_proposed_beyond_deadline` — **PASS** (rejects `14d` test vs `2d` deadline)
16. `test_16_rejects_incorrect_net_value` — **PASS** (rejects corrupted `net_value`)
17. `test_17_rejects_rationale_contradicting_decision` — **PASS** (rejects prose contradicting `allocations_json`)

### B. Stage 3 New & Core Regression Tests (`15 / 15` Passed)
- `test_cache_isolation_across_case_campaign_and_as_of` ([`test_llm_validation.py`](code/tests/test_llm_validation.py)) — **PASS**: SHA-256 keys differ across `case_id`, `campaign_id`, and `as_of`.
- `test_cached_decisions_pass_through_same_output_validation` ([`test_llm_validation.py`](code/tests/test_llm_validation.py)) — **PASS**: `cache_hit` decisions are checked by `validate_case_output` identically to fresh Gemini responses (non-positive allocation caught).
- `test_both_models_unavailable_retries_fallback_and_no_silent_success` ([`test_llm_validation.py`](code/tests/test_llm_validation.py)) — **PASS**: Mocked `503 UNAVAILABLE` on both `gemini-3.5-flash` and `gemini-3.5-flash-lite` executed `1` primary + `5` fallback attempts (`failed_calls=6`), recorded `model_fallback` in `_trajectory`, set `_llm_status=llm_error:RuntimeError:503...`, incremented `fallback_count=1`, and prefixed `rationale` with `[LLM_FALLBACK:...]`.
- `test_validator_accepts_valid_decision_with_affordable_proposed_test` ([`test_constraints.py`](code/tests/test_constraints.py)) — **PASS**: Valid allocations + affordable proposed test (`estimated_cost_usd=15.0 <= available_for_test_usd=15.0`, `fits_budget=True`) returns `[]` errors.
- `test_validator_catches_zero_allocation_and_inconsistent_test_budget` ([`test_constraints.py`](code/tests/test_constraints.py)) — **PASS**: Rejects `allocation_usd <= 0`, `available_for_test_usd != unallocated_budget_usd`, and `fits_budget=true` when unaffordable.
- Plus all 10 existing retrieval, metric, constraint, end-to-end, and LLM grounding tests — **PASS**.

---

## 2. Investigation of `case_22` (`constraint_fallback`)

From `code/evaluation/_stage2_remediated_37_trace.jsonl`:
- **Status**: `constraint_fallback:scope scope_109 allocation 126.0 exceeds cap 78.0;Media/visual reference for ad_100 requires calling inspect_creative_media('ad_100') first`
- **Trajectory**: Ran 25 tool calls across Turns 1–4 (`get_campaign_brief`, `get_case_scopes`, `get_ab_comparisons`, `get_delivery_performance`, `compute_scope_ad_summary`, `get_ad_limits`, `get_ad_creative_metadata`), then hit `validation_reject_1`, `validation_reject_2`, and `correction_failed`.
- **Root Cause**:
  1. **Cap violation (necessary rejection)**: Gemini summed two ads in `scope_109` (`max_spend_usd = 78.0`) to `$134.0` (Turn 1), `$0.0` (Correction 1), and `$126.0` (Correction 2). Rejecting this prevented an invalid over-cap allocation.
  2. **Avoidable tool-access limitation**: Gemini called `get_ad_creative_metadata('ad_100')` in Turn 4 without calling `inspect_creative_media('ad_100')`, then cited `ad_100`'s `media_path` in `creative_recommendations`. Because correction turns use `response_schema` without `tools`, Gemini could not invoke `inspect_creative_media('ad_100')` during correction.
- **Conclusion**: The fallback was **necessary** to preserve hard budget/cap and media-grounding constraints; we did NOT weaken any constraints.

---

## 3. Decision Provenance Breakdown (37-Case Remediated Run)

- **Fresh Gemini Decisions (`llm_ok`)**: `24 / 37`
- **Cached Gemini Decisions (`cache_hit`)**: `11 / 37` (validated identically by `validate_case_output` and independent oracle)
- **Explicit Fallbacks**: `2 / 37` (`case_22` constraint fallback, `case_32` transient `503 UNAVAILABLE`)
- **Independent Evaluator**: `37 / 37 PASS, 0 FAIL`
