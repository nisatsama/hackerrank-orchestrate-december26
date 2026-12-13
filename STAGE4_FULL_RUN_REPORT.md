# Stage 4 Full-Run Report (Halted Safely at 14 / 500 Cases)

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Execution Summary & Stop Condition Triggered

- **Stop Condition Triggered**: `More than 5 consecutive fallbacks at case_55 (14/500)` (`case_48`, `case_49`, `case_50`, `case_52`, `case_54`, `case_55` — 6 consecutive `429 RESOURCE_EXHAUSTED` failures).
- **Exact Quota Error**:
  `429 RESOURCE_EXHAUSTED: Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemini-3.5-flash-lite, description: Generate content requests per day limit exceeded on Free Tier. Please retry in 2h59m31s.`
- **Completed Cases Preserved**: `14 / 500` in `code/evaluation/_stage4_500_checkpoint.jsonl` and `output_full_500.csv`
  - **Fresh Gemini (`llm_ok`)**: `8 / 14` (`case_36`, `case_37`, `case_38`, `case_41`, `case_43`, `case_44`, `case_46`, `case_47`)
  - **Cache Hits**: `0 / 14`
  - **Explicit Fallbacks**: `6 / 14` (`case_48`, `case_49`, `case_50`, `case_52`, `case_54`, `case_55` — all `429 RESOURCE_EXHAUSTED`)

---

## 2. Usage & Cost (14 Completed Cases)

- **Provider / Primary / Fallback**: `google-gemini` / `gemini-3.5-flash` (0/4 calls; 503/504) / `gemini-3.5-flash-lite` (57/92 calls succeeded)
- **Model Calls**: `96` (`57` succeeded, `39` failed, `29` retries)
- **Tool Calls**: `120`
- **Multimodal Calls**: `2` (`2` succeeded, `5,625` input + `467` output tokens, `6,898.9 ms`, `$0.000562`)
- **Total Tokens**: `181,023` input + `15,447` output = `196,470` (`14,033.57` avg/case)
- **Estimated Total Cost**: `$0.018211` (`$0.001301` / case)

---

## 3. Independent Evaluator Results (`11 / 14 PASS`, `3 / 14 FAIL`)

Every failure was investigated:
1. **`case_38` & `case_43` (`Nonexistent video timestamp in creative recommendation: 00:00.5`)**:
   - **Cause**: These ads had `.mp4` files with no rows in `video_segment_metrics.sqlite`, so `inspect_creative_media` extracted default `ffmpeg` frames at `[00:00.5, 00:03.5, 00:06.5]`. Gemini accurately cited `00:00.5`, while `evaluator.py` only checked `video_segment_metrics` rows. (Valid behavior; `evaluator.py` needs to allow default `ffmpeg` frame timestamps `[00:00.5, 00:03.5, 00:06.5]` when `ads.media_path` ends in `.mp4`.)
2. **`case_55` (`Primary status mismatch for (ad_46, scope_338): got unavailable, expected confirmed`)**:
   - **Cause**: `ad_46` had `qualifying_outcomes = 0` for `cost_per_outcome`. `analytics/metrics.py` correctly marked `spend / 0` as `unavailable`, whereas `evaluator.py` kept `p_status = "confirmed"`. (Evaluator bug; `evaluator.py` should align `cost_per_outcome` with `0` outcomes to `unavailable`.)

---

## 4. Recommended Next Steps

1. **Quota**: The current Free Tier API key has a **500 requests/day** limit on `gemini-3.5-flash-lite` (resets in `~3 hours`, ~1:30 PM IST), while `gemini-3.5-flash` is returning `503/504`. With ~7–10 calls per multi-turn case, 500 cases requires ~3,500–5,000 API calls (or ~1,000 calls if optimized to 2 turns/case), which exceeds a 500 RPD Free Tier quota.
2. **Options**:
   - Provide a **paid-tier / higher-quota `GEMINI_API_KEY`** in `.env` so all 500 cases can complete with Gemini without hitting the 500 RPD cap, OR
   - Optimize the agent to **2–3 turns/case** (batching initial retrieval tools) and run as far as quota allows once reset, clearly documenting any quota-limited fallback cases.
3. Fix the two evaluator edge cases (`case_38`/`43` `.mp4` default timestamps and `case_55` `0`-outcome `unavailable` status) before resuming.
