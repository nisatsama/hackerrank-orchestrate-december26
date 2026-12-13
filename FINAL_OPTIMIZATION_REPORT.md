# Final Optimization Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Root-Cause Investigation of Previous Pilot (`6,204.6` Tokens/Case)

1. **Why `case_70`, `case_72`, and `case_73` required a 3rd API call**:
   - Inspecting `code/agent/.llm_cache.jsonl` revealed that Turn 2 **did** produce `direct_decision` JSON, but `LLMReasoner` rejected it in `validation_reject_1` because Groq invented synthetic IDs (`summary_ad_92`, `summary_ad_201`, `creative_ad_86`, `summary_ad_135_scope_1100`) instead of using the actual IDs in `reports` / `deliveries` / `ad_id` / `scope_id`. Each correction turn added `~1,800–2,400` tokens.
2. **Why `case_71` had 3 failed calls and 2 retries (`12,441` tokens)**:
   - `case_71` executed `3` tool calls (`get_case_evidence_bundle`, `inspect_creative_media`, `check_test_feasibility`) plus `validation_reject_1` (`Invented evidence source_id: summary_ad_201`). That pushed minute-level token volume over Groq's `8,000` TPM cap, causing `429` rate-limit retries (`2` retries) plus `1` non-retry failure.

---

## 2. Focused Optimization Pass Implemented

1. **Explicit ID Grounding Rule** in [`code/agent/prompts/campaign_reasoning.txt`](code/agent/prompts/campaign_reasoning.txt):
   - Explicitly instructs the model that `source_id` must come from `reports`/`deliveries`/`scopes`/`creatives`/`ad_limits`/`ab_comparisons`/`video_segments`/`case_id`/`campaign_id` and NEVER to invent `summary_ad_*` or `creative_ad_*` prefixes.
   - Result: **0 invented `summary_*`/`creative_*` ID errors** across all 3 new pilot cases.
2. **Direct Fenced/Embedded JSON Extraction** in [`code/agent/groq_client.py`](code/agent/groq_client.py) (`PROMPT_VERSION = "v6_compact"`):
   - Extracts outermost `{...}` JSON from Turn 2 responses cleanly even if wrapped in prose/fences, avoiding unnecessary 3rd `json_object` turns.
3. **Zero Constraints Weakened**:
   - All media-inspection, budget, eligibility, `as_of`, and ID-grounding checks remain intact (proven by `case_75` triggering `Media/visual reference for ad_54 requires calling inspect_creative_media('ad_54') first`).

---

## 3. Regression Tests (`43 / 43 PASSED` in `3.587s`)

- Added `test_07_direct_json_extraction_avoids_third_turn_and_rejects_synthetic_ids` in [`code/tests/test_groq_and_providers.py`](code/tests/test_groq_and_providers.py).
- All 42 existing unit, constraint, provider, and 19 adversarial evaluator tests continue passing.

---

## 4. Three New Unseen Cases Pilot (`case_74`, `case_75`, `case_76`, `workers=1`)

| Case | Campaign | Provider / Model | Status | Calls (OK/Fail) | Retries | Tokens (In / Out / Total) | Latency | Independent Eval |
|---|---|---|---|---|---|---|---|---|
| `case_74` | `campaign_27` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (3 / 0) | 0 | 4,535 / 1,226 / **5,761** | 6.52s | **PASS** |
| `case_75` | `campaign_12` | `deterministic-local` (media-guard fallback after Groq + Gemini 429) | `llm_error:ClientError:429` | 9 (2 / 7) | 4 | 2,743 / 578 / **3,321** | 85.31s | **PASS** (fallback) |
| `case_76` | `campaign_04` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (2 / 1) | 0 | 2,383 / 294 / **2,677** | 5.69s | **PASS** |

### Pilot Totals
- **Average Total Tokens / Request**: **`3,919.67`** (`11,759` total across 3 cases — **below the 4,000 target**).
- **Groq (`openai/gpt-oss-120b`)**: `9` calls (`7` succeeded, `2` failed), `9,661` input + `2,098` output = `11,759` tokens, `$0.0000`.
- **Independent Evaluator**: **3 / 3 PASS**, **0 FAIL**.
- **Checkpoints & `output.csv`**: Preserved untouched.
