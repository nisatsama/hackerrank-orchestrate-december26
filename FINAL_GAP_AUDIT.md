# Final Gap Audit — HackerRank Orchestrate December 2026

**Branch**: `feat/orchestrate-agent`  
**Audit Date**: 2026-12-12  

## Executive Summary

The existing committed solution (`819bf54`) has a solid deterministic retrieval, metric, constraint, and budget foundation (passing 37/37 sample allocation checks and 7/7 baseline unit tests), **but it is not yet a genuinely agentic, LLM-powered system**. Furthermore, live API testing shows that `gemini-3.8-flash` and `gemini-3.7-flash` currently return `504 DEADLINE_EXCEEDED` on the configured API key, whereas `gemini-3.5-flash` and `gemini-3.5-flash-lite` respond cleanly (`OK`).

---

## 1. Detailed Gap Audit

| # | Official Requirement | Current Implementation | Evidence | Gap / Partial Functionality | Risk | Corrective Action | Classification |
|---|---|---|---|---|---|---|---|
| 1 | **Real LLM-driven agent loop & tool/function calling** | `code/agent/llm_client.py` (uncommitted) uses single-turn structured JSON generation on a prebuilt packet; committed `819bf54` has 0 LLM calls. | `usage_report.md` shows `model_calls: 0`; `orchestrator.py` runs fixed sequential Python calls. | **Critical gap**: No multi-turn Gemini function-calling loop where the model selects tools, inspects results, and requests follow-up evidence. | **Critical** | Implement Gemini function calling (`tools=[...]`) in `llm_client.py` / `llm_reasoner.py` exposing 11 scoped Python tools, allowing the model to investigate and reason iteratively. | Challenge Requirement |
| 2 | **Working Gemini model verification** | `.env` sets `GEMINI_MODEL=gemini-3.8-flash`. | Live probe (`task-187`): `gemini-3.8-flash` & `gemini-3.7-flash` return `504 DEADLINE_EXCEEDED`; `gemini-3.5-flash` & `gemini-3.5-flash-lite` return `OK`. | `gemini-3.8-flash` times out on the live endpoint; `gemini-3.5-flash` is verified working. | **Critical** | Use `gemini-3.5-flash` (with `GEMINI_MODEL` configurable via env, and fallback/warning documented for `gemini-3.8-flash` 504). | Challenge Requirement |
| 3 | **LLM materially influences decisions (not just rationale)** | `orchestrator.py` computes allocations & metrics before calling `llm_reasoner.enhance()`. | `llm_reasoner.py` only merges `rationale`, `evidence_refs`, and `creative_recommendations`. | LLM does not participate in ranking placements, interpreting trade-offs, or proposing/refining allocations (subject to Python constraint guardrails). | **High** | Have the agent loop propose ranked placement decisions, creative recs, and A/B plans from tool outputs, then validate/enforce deterministic constraints in Python with correction feedback if invalid. | Challenge Requirement |
| 4 | **Multimodal creative inspection (images & videos)** | `analytics/creative_inspector.py` only reads `video_segment_metrics` and `ad_copy`/`cta`/`media_path` strings. | No `dataset/media/*.jpg` or `.mp4` files are ever opened or passed to Gemini vision. | **High gap**: Image assets (`60 .jpg`) are never visually inspected when copy/creative details matter. | **High** | Add a scoped `inspect_creative_media` tool that passes relevant `.jpg` images (and video segment metadata) to Gemini vision only when creative details affect the decision. | Challenge Requirement |
| 5 | **Causal A/B attribution & test cost/deadline** | `analytics/ab_analysis.py` parses basic per-arm cost and day counts. | Sample checks pass, but `ab_analysis.py` does not explicitly distinguish isolated-variable vs whole-ad comparisons or check `remaining_capacity` in test feasibility. | Partial causal attribution and incomplete multi-delivery pooling checks. | **Medium** | Enhance `ab_analysis` tool and LLM prompt/validation to explicitly separate isolated creative tests from multi-variable ads and verify cost + `decision_deadline` feasibility. | Scoring Risk |
| 6 | **Independent, non-generic evaluator** | `code/evaluation/evaluator.py` checks schema, budget, eligibility, and non-empty refs. | `code/evaluation/evaluation.md` has 500 nearly identical generic `PASS` lines (`allocated N eligible passing placement(s)...`). | **High gap**: Evaluator does not independently verify primary metric values, secondary denominators, pending-vs-confirmed status, A/B attribution, or creative grounding, nor does it have adversarial tests. | **High** | Upgrade `evaluator.py` with independent metric/denominator/cutoff/A&B/creative checks, per-case specific verdicts, and an adversarial test suite covering all 11 failure modes. | Challenge Requirement |
| 7 | **Usage report & scored agent traces** | `code/evaluation/usage_report.md` reflects the `deterministic-local` run (`0` calls). `scored_traces.jsonl` lacks tool-call trajectories. | `usage_report.md` lines 6–25; `main.py` trace writer only logs final summary fields. | Must reflect the actual Gemini-powered 500-case run, including tool calls, retries, cache hits, fallbacks, and real token counts. | **High** | Record full tool-call + reasoning trace per case in `scored_traces.jsonl` and regenerate `usage_report.md` from the final Gemini run. | Challenge Requirement |
| 8 | **Submission archives (`code.zip`, `chat_transcript.zip`, `output.csv`)** | Present at repo root from baseline run. | `python -m zipfile -t` passed on baseline; `code/` currently has uncommitted edits. | Must be regenerated after Phase 2–6 upgrades and scanned for `.env`/secrets. | **Medium** | Regenerate and verify all 3 artifacts only after Phase 5–6 pass; keep `.env` excluded. | Challenge Requirement |

---

## 2. Explicit Investigation Checklist Answers

- **Real LLM-driven agent loop?** No (baseline had 0 LLM calls; uncommitted draft was single-turn).
- **Model selects and invokes tools?** No — must be implemented in Phase 2.
- **Inspects tool results and requests additional evidence?** No — must be implemented in Phase 2.
- **Materially influences campaign decisions?** No — must be implemented in Phase 2.
- **Inspects actual local image/video assets where relevant?** No — `dataset/media/` is untouched; must be implemented in Phase 3.
- **Distinguishes confirmed, pending, unavailable, and partial-window?** Yes in `analytics/metrics.py` (`confirmed`, `pending`, `unavailable`), though `partial_window` and LLM interpretation need explicit coverage.
- **Uses valid A/B comparisons & avoids misattribution?** Partially — `ab_analysis.py` reads `ab_tests.sqlite`, but causal isolation vs full-ad distinction needs explicit enforcement.
- **Specific creative recommendations?** Partially — video segments work well, image/copy recs need vision + copy inspection.
- **Test costs & result deadlines?** Partially — regex-based in `ab_analysis.py`, needs deterministic tool + LLM verification.
- **Independent evaluator?** No — currently produces generic `PASS` lines without independent metric/denominator/adversarial checks.
- **Scored agent traces in `code.zip`?** Partially (`scored_traces.jsonl` exists, needs tool-call trace).
- **Development-agent traces in `chat_transcript.zip`?** Yes (`log.txt` + `agent-trace.zip`), needs updating after final work.
- **Usage report matches `output.csv`?** Yes for baseline (`0` calls), must be regenerated for the Gemini run.

---

## 3. Proposed Plan for Phase 2–7

1. **Model Configuration**: Use `gemini-3.5-flash` (verified live on this API key; `gemini-3.8-flash` times out with `504 DEADLINE_EXCEEDED`), while keeping `GEMINI_MODEL` configurable via `.env`.
2. **Phase 2 (Agentic Tool-Calling Loop)**: Expose the 11 scoped Python tools to Gemini via `google-genai` function calling, let Gemini investigate and propose decisions/recommendations/comparisons, and enforce Python deterministic validation with a correction turn if any constraint is violated.
3. **Phase 3 (Multimodal Inspection)**: Add `inspect_creative_media` using Gemini Vision on relevant `.jpg` assets in `dataset/media/` (and `video_segment_metrics` for `.mp4`), only when creative details affect the decision.
4. **Phase 4 (Independent Evaluator + Adversarial Tests)**: Upgrade `evaluator.py` to independently verify metrics, denominators, `as_of`, A/B attribution, creative refs, and test feasibility, and prove it catches all 11 adversarial failure modes.
5. **Phase 5–7 (Incremental Verification -> 500-case Run -> Packaging)**: Test 1 tool call -> 1 image call -> 1 case -> 37 sample cases -> adversarial tests -> 500 cases -> `LLM_INTEGRATION_REPORT.md` & `FINAL_CHECKLIST.md`.
