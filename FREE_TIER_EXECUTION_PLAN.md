# Free-Tier Execution Plan — HackerRank Orchestrate December 2026

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Offline Evaluator Fixes & Re-Evaluation Results

1. **Fixes Applied in [`code/evaluation/evaluator.py`](code/evaluation/evaluator.py)**:
   - **Default `.mp4` frame timestamps (`case_38`, `case_43`)**: Scoped `video_segment_metrics` checks to `ad_variant_id`'s deliveries, and allowed exact default `ffmpeg` timestamps `{"00:00.5", "00:03.5", "00:06.5"}` **only** when the referenced ad has a real `.mp4` file on disk and zero `video_segment_metrics` rows. Arbitrary timestamps and non-MP4 ads still fail.
   - **Zero-outcome `cost_per_outcome` (`case_55`)**: Aligned `evaluator.py` with `analytics/metrics.py` so `cost_per_outcome` with `0` qualifying outcomes expects `primary.status == "unavailable"` rather than `"confirmed"`.
2. **Regression Suite (`python -m unittest discover -s code/tests -v`)**: **34 / 34 passed** (`3.740s`), including new `test_18_default_ffmpeg_timestamps_only_for_mp4_without_segments` and `test_19_cost_per_outcome_zero_vs_nonzero_qualifying_outcomes`.
3. **Offline Re-Evaluation of 14 Checkpointed Cases**: **14 / 14 PASS**, **0 FAIL**, **14 unique `case_id`s**, **0 duplicates** (`8` `fresh_gemini` + `6` `fallback` explicitly marked).

---

## 2. Configured Credentials Audit (Names Only)

- **`.env` variable names**: `GEMINI_API_KEY`, `GEMINI_MODEL`, `LLM_ENABLED`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_TRACK_USAGE`.
- **Other providers**: None configured (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` are all absent).

---

## 3. Official Free-Tier Quotas & Capability Analysis

| Provider | Tool Calling & JSON | Official Free-Tier Limits | Realistic Case Capacity (at 2–3 calls/case, ~3.5k tok/case) | Current Status / Blocker |
|---|---|---|---|---|
| **Google Gemini (`gemini-3.5-flash-lite`)** | Native function calling + strict `response_schema` JSON + Vision | **500 RPD** (per project, resets midnight PT ≈ 1:30 PM IST). Dynamic RPM/TPM. | **~160–220 cases/day** (at 2–3 calls/case with 15% retry/correction overhead). At current ~6.5 calls/case: **~65–80 cases/day**. | Currently exhausted (500 RPD hit; `retry in ~3h`). `gemini-3.5-flash` returning 503/504. |
| **Groq (Llama 3.3 70B / Llama 4 Scout)** | OpenAI-compatible `tools` + JSON object mode | **30 RPM**, **1,000 RPD**, **8k–12k TPM**, **200k–500k TPD** (org-level). | **~40–140 cases/day** (TPD-bound! At 14k tok/case -> ~35 cases; if trimmed to 3.5k tok/case -> ~140 cases). | Requires user to add free `GROQ_API_KEY` to `.env`. No vision on text models. |
| **OpenRouter (`:free` variants)** | Unified `tools` + JSON mode | **20 RPM**, **50 RPD** (<$10 lifetime credit; 1,000 RPD if >=$10 credit). | **~15–20 cases/day** (50 RPD cap). | Too small on standard free tier without $10 credit. |

---

## 4. Realistic Assessment & Proposed Strategy

1. **Honest Capacity Finding**:
   - No single free-tier provider currently available can complete **all 500 multi-turn cases** within the remaining ~7.5 hours before the `18:00 IST` deadline without either:
     - **(A) Prompt/Tool-Loop Compression + Multi-Provider Free Tier**: Optimize the agent to **2–3 API calls/case & ~3,500 tokens/case** (Turn 1: parallel tool batch; Turn 2: final JSON; multimodal `inspect_creative_media` only for image/video creative-dependent cases), then run **Gemini Free Tier** after the `~1:30 PM IST` reset (~160–220 cases) + **Groq Free Tier** if you add a free `GROQ_API_KEY` (~100–140 cases). Even combined, free-tier token/request caps cover **~260–360 cases**, not all 500 in one day.
     - **(B) Gemini Reset + Explicit Quota-Bounded Run**: Wait for the `~1:30 PM IST` Gemini RPD reset, run the compressed 2–3 turn Gemini agent on as many cases as the 500 RPD allows (~160–220 cases), and explicitly record the remaining cases as `quota_exhausted` (or keep the validated deterministic baseline `output.csv` for submission if 500/500 complete deterministic coverage is preferred over partial LLM + fallback).

2. **Recommended Configuration**:
   - Implement **2–3 turn tool batching** (`max_tool_turns=3`, instructing Gemini to batch all needed `get_*` / `compute_scope_ad_summary` calls in Turn 1, `inspect_creative_media` only when creative visuals matter, and final JSON in Turn 2–3) to cut token usage by ~4x (`~14k -> ~3.5k` tokens/case) and API calls by ~3x (`~6.5 -> ~2.5` calls/case).
   - Optionally add `GROQ_API_KEY` support via OpenAI-compatible client as an explicit secondary provider if you wish to supply a free Groq key.
   - Never silently switch to deterministic decisions or claim 500 LLM cases when quota only covers a subset.
