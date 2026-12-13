# Groq Integration Pilot Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Groq Account Models & Verified Limits

Queried `GET https://api.groq.com/openai/v1/models` and live `chat/completions` headers on the configured `GROQ_API_KEY`:
- **Selected Model**: `openai/gpt-oss-120b` (verified both OpenAI-compatible `tools` function calling and `response_format={"type": "json_object"}`).
- **Other Available Models Verified**: `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`.
- **Account-Specific Rate Limits**:
  - `x-ratelimit-limit-requests`: **1,000 RPD**
  - `x-ratelimit-limit-tokens`: **8,000 TPM** (requires single-case token budgets < 8,000 TPM and `x-ratelimit-reset-tokens` pacing).
- **Cost**: `$0.00` (Free Tier).

---

## 2. Implementation Summary

- **[`code/agent/groq_client.py`](code/agent/groq_client.py)**: `GroqLLMClient` supporting multi-turn function calling, JSON object output, `AgentDecisionOutput` validation, up to 2 constraint-correction turns, `Retry-After` & `x-ratelimit-reset-tokens` backoff, low-TPM pacing (`<2500` remaining tokens), and SHA-256 disk caching keyed by `(provider, model, prompt_version, request_summary)`.
- **[`code/agent/multi_provider_client.py`](code/agent/multi_provider_client.py)**: `MultiProviderLLMClient` routing `groq -> google-gemini` (or `google-gemini -> groq`), recording exact `provider_used`, `model_used`, and `provider_fallback` trajectory events without ever mislabeling providers or silently succeeding.
- **[`code/agent/usage_tracker.py`](code/agent/usage_tracker.py)**: Separate `per_provider` and `per_model` tracking (`calls`, `success`, `failed`, `retries`, `tool_calls`, `input_tokens`, `output_tokens`, `cost_usd`).
- **Multimodal**: Kept on Gemini (`MultimodalCreativeInspector`) rather than Groq text models.

---

## 3. Test Suite Results (`41 / 41 PASSED`)

Executed `python -m unittest discover -s code/tests -v` — **41 tests passed in 3.718s (`OK`)**:
- `test_01_groq_function_calling_and_structured_output`
- `test_02_provider_switching_never_mislabels`
- `test_03_groq_rate_limit_backoff_with_retry_after`
- `test_04_both_providers_unavailable_explicit_fallback`
- `test_05_groq_cached_decision_validated`
- Plus all 36 existing retrieval, metric, constraint, cache-isolation, dual-model failure, and 19 adversarial evaluator tests.

---

## 4. Five Unseen Cases Pilot (`case_57`–`case_61`, `workers=1`)

| Case | Campaign | Provider / Model | Status | Calls (OK/Fail) | Tool Calls | Tokens (In / Out) | Latency | Independent Eval |
|---|---|---|---|---|---|---|---|---|
| `case_57` | `campaign_06` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 4 (3 / 1) | 1 | 6,521 / 1,366 | 60.99s | **PASS** |
| `case_58` | `campaign_28` | `deterministic-local` (after Groq 429 + Gemini 429) | `llm_error:ClientError:429` | 10 (2 / 8) | 1 | 4,213 / 1,485 | 117.93s | **PASS** (fallback) |
| `case_59` | `campaign_22` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 2 (2 / 0) | 1 | 4,526 / 1,528 | 32.10s | **FAIL*** (fixed in `evaluator.py`) |
| `case_60` | `campaign_16` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (3 / 0) | 1 | 7,120 / 1,931 | 59.47s | **PASS** |
| `case_61` | `campaign_14` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 2 (2 / 0) | 1 | 4,213 / 1,358 | 30.14s | **PASS** |

*\*`case_59` (`net_value` on ineligible `scope_341` with no signed finance terms) exposed a status-ordering bug in `evaluator.py` where `ov_chk is None` was checked after `prim.status != exp.primary_status`; fixed immediately in `evaluator.py`.*

### Pilot Usage Totals
- **Groq (`openai/gpt-oss-120b`)**: `15` calls (`12` succeeded, `3` failed), `26,593` input + `7,668` output = `34,261` tokens (`6,852.2` avg/case), `$0.0000`.
- **Google Gemini (fallback attempt on `case_58`)**: `6` calls (`0` succeeded, `6` failed with `429`), `0` tokens, `$0.0000`.
- **Groq Success Rate**: **4 / 5 cases (`80%`)** completed cleanly with `2–4` API calls/case (`30–60s` each) and `0` silent successes.
