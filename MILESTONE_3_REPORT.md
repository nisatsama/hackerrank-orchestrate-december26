# Milestone 3 Report — Independent Evaluation & Adversarial Testing

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-12  

---

## 1. Independent Evaluator Architecture

[`code/evaluation/evaluator.py`](code/evaluation/evaluator.py) now implements `IndependentDatasetOracle` and `evaluate_case_independently`, querying raw `dataset/*.sqlite` tables directly (independent of `EvidenceRetriever` and `analytics/metrics.py`) to verify:
1. **Strict `as_of` cutoff**: Rejects any cited `source_id` or `ab_test` whose `reported_on` or `delivery_date` exceeds `as_of`.
2. **Independent primary & secondary metric recomputation**: Re-queries latest snapshots (`reported_on <= as_of`), checks `settles_on > as_of` pending status, recomputes `qualifying_outcomes`, `cost_per_outcome`, and secondary `numerator/denominator` rates + `meets_limit`.
3. **Eligibility, caps & budget reconciliation**: Verifies `case_scopes.eligible == 1`, `ads.ad_source == 'campaign'`, `case_scopes.max_spend_usd`, `ad_limits.max_spend_usd`, `remaining_capacity`, and `sum(allocations) + unallocated == budget_usd`.
4. **A/B attribution & test feasibility**: Detects invalid causal isolation when multiple variables changed (`varied`), verifies `comparison_id` exists in `ab_tests`, and checks proposed `estimated_cost_usd` vs `unallocated_budget_usd` and duration vs `decision_deadline`.
5. **Creative & media grounding**: Verifies `ad_variant_id`, `source_id`, `media_path` existence, `video_segment_metrics` `MM:SS` timestamps, and text-only vs video contradictions.
6. **Non-generic per-case verdicts**: Every verdict cites the exact `as_of`, objective, secondary rule, allocations, unallocated budget, oracle-verified outcome/secondary counts (`[num/den]`), and evidence/comparison/creative counts.

---

## 2. Adversarial Test Suite Results (15/15 Caught)

Implemented in [`code/tests/test_adversarial_evaluator.py`](code/tests/test_adversarial_evaluator.py):

| # | Adversarial Case | Expected | Actual Verdict | Failure Caught |
|---|---|---|---|---|
| 1 | Evidence published after `as_of` | FAIL | **FAIL** | `Post-as_of evidence cited` |
| 2 | Allocation to ineligible placement | FAIL | **FAIL** | `Allocated ineligible scope` |
| 3 | Incorrect primary metric denominator | FAIL | **FAIL** | `Incorrect primary CPO denominator/value` |
| 4 | Secondary metric limit violation | FAIL | **FAIL** | `Funded (...) violates or lacks confirmed secondary limit` |
| 5 | Pending metric treated as confirmed | FAIL | **FAIL** | `Secondary status mismatch (... got confirmed, expected pending)` |
| 6 | Invalid A/B causal attribution (multi-varied) | FAIL | **FAIL** | `Invalid A/B causal attribution ... multiple variables changed` |
| 7 | Unsupported creative recommendation | FAIL | **FAIL** | `Unsupported creative recommendation without ad_variant_id, source_id, or reference` |
| 8 | Test cost exceeding available budget | FAIL | **FAIL** | `Test cost 500.0 exceeds available budget 15.0` |
| 9 | Invented evidence ID (`outcome-report_99999`) | FAIL | **FAIL** | `Fabricated evidence source_id: outcome-report_99999` |
| 10 | Budget arithmetic mismatch | FAIL | **FAIL** | `Budget mismatch: alloc(165.0) + unalloc(999.0) != budget(180.0)` |
| 11 | Fabricated media path (`media/fake/missing.jpg`) | FAIL | **FAIL** | `Fabricated media path in creative recommendation` |
| 12 | Nonexistent video timestamp (`00:55–00:59`) | FAIL | **FAIL** | `Nonexistent video timestamp in creative recommendation` |
| 13 | Recommendation contradicting creative evidence | FAIL | **FAIL** | `Recommendation contradicts creative evidence: ad_12 has no video media_path` |
| 14 | Allocation exceeding placement cap (`ad_limit`) | FAIL | **FAIL** | `Allocated (ad_12, scope_110)=70.0 exceeds ad_limit 55.0` |
| 15 | Test proposed beyond campaign deadline (`14d`) | FAIL | **FAIL** | `Test proposed beyond campaign deadline (14d > 2d)` |

---

## 3. Regression & Sample Reference Validation

- **All unit + adversarial tests** (`python -m unittest discover -s code/tests -v`): **25/25 passed** (`0.850s`).
- **Worked sample plans** (`dataset/sample_output.csv`, 37 cases): **37/37 PASS**, **0 FAIL** (0 false positives).
- **Existing `output.csv`**: Untouched (not regenerated).

---

## 4. Remaining Evaluator Limitations

- `net_value` primary value recomputation is checked via `primary.status` and `qualifying_outcomes` rather than re-parsing free-text contribution terms from `question` inside the oracle.
- Free-text `rationale` prose is checked for non-emptiness; subtle semantic contradictions inside prose (not reflected in structured JSON) rely on LLM grounding + structured checks.
