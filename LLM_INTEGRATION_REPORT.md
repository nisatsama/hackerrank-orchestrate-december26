# LLM Integration Report — HackerRank Orchestrate December 2026

**Branch**: `feat/orchestrate-agent`  
**Date**: `2026-12-13`  

---

## 1. Architecture Summary

- **Multi-Provider Agentic Loop**:
  - Primary text agent: **Groq Free Tier** (`openai/gpt-oss-120b`) via [`code/agent/groq_client.py`](code/agent/groq_client.py).
  - Fallback & Multimodal agent: **Google Gemini** (`gemini-3.5-flash` / `gemini-3.5-flash-lite`) via [`code/agent/llm_client.py`](code/agent/llm_client.py) and [`code/agent/multimodal_inspector.py`](code/agent/multimodal_inspector.py).
  - Explicit routing & provenance: [`code/agent/multi_provider_client.py`](code/agent/multi_provider_client.py) & [`code/agent/usage_tracker.py`](code/agent/usage_tracker.py).
- **Scoped Tools ([`code/agent/agent_tools.py`](code/agent/agent_tools.py))**: 13 Python tools (including batched `get_case_evidence_bundle()`, drill-down `get_primary_outcomes`/`get_secondary_metrics`, `inspect_creative_media` using `ffmpeg` frame extraction + Gemini Vision, and `check_test_feasibility`) strictly bound to `(case_id, campaign_id, as_of)`.
- **Independent Evaluator ([`code/evaluation/evaluator.py`](code/evaluation/evaluator.py))**: Queries raw `dataset/*.sqlite` tables directly; verified **19/19** adversarial failure scenarios and **500/500 PASS** on the final `output.csv`.

---

## 2. Final 500-Case Hybrid Submission Breakdown

- **Total Rows**: `500` unique `case_id`s (`0` duplicates, exact 8-column header).
- **Independent Evaluator**: **500 / 500 PASS**, **0 FAIL**.
- **Provenance**:
  - `fresh_groq` (`openai/gpt-oss-120b`): `10`
  - `fresh_google-gemini` / `fresh_gemini` (`gemini-3.5-flash` / `gemini-3.5-flash-lite`): `38`
  - `cache_hit`: `2`
  - `deterministic_baseline` (`evidence-engine-v1`, SHA-256 `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa`): `450`
- **Actual LLM Usage & Cost (see `code/evaluation/usage_report.md`)**: Recorded directly from `usage_metadata` / Groq `usage` payloads for the `50` passing LLM cases.

---

## 3. Limitations

- Free-tier daily quotas (`500` RPD on Gemini, `8,000` TPM / `1,000` RPD on Groq) and sequential rate-limit pacing prevented completing all 500 cases via live LLM calls before the `18:00 IST` submission deadline; therefore, `450` remaining/fallback cases use the independently verified `500/500 PASS` deterministic baseline with explicit provenance in `scored_traces.jsonl` and `evaluation/evaluation.md`.
