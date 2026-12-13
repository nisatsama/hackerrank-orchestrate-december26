# Milestone 2 Report — Multimodal Creative Inspection

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-12  

---

## 1. Implementation Details

- **[`code/agent/multimodal_inspector.py`](code/agent/multimodal_inspector.py)**:
  - **Image inspection (`.jpg`/`.jpeg`/`.png`)**: Sends actual local image bytes from `dataset/media/` to Gemini Vision using structured `MediaInspectionSchema`.
  - **Video inspection (`.mp4`)**: Uses `ffmpeg` to extract timestamped JPEG frames at the exact midpoints of `video_segment_metrics` segments (or `[00:00.5, 00:03.5, 00:06.5]` when no segments exist) and passes each labeled frame (`Frame at timestamp MM:SS:`) to Gemini Vision.
  - **Observation vs. Interpretation separation**: Schema enforces separate `direct_observations` (`timestamp_or_region`, `observable_detail`), `visible_text`, `interpretations`, and `limitations`.
  - **Selective invocation & caching**: Exposed via `inspect_creative_media(ad_id)` in [`code/agent/agent_tools.py`](code/agent/agent_tools.py) with SHA-256 disk caching (`.media_cache.jsonl`) so each asset is inspected at most once.
  - **Grounding validation**: [`code/agent/llm_reasoner.py`](code/agent/llm_reasoner.py) rejects fabricated media paths and unverified `MM:SS` video timestamps.
- **[`code/agent/usage_tracker.py`](code/agent/usage_tracker.py)**:
  - Tracks multimodal calls, successes/failures, cache hits, input/output tokens, latency (ms), and estimated cost separately under `usage.multimodal`.

---

## 2. Actual Verification Outputs

### A. JPG Image Test (`ad_28`, `media/att/bring-your-phone-still-1448495016928983.jpg`)
- **Model**: `gemini-3.5-flash` (`status: inspected`)
- **Direct Observations**:
  - `top center`: AT&T logo featuring a stylized blue and white globe icon alongside white text `'AT&T'`.
  - `upper middle`: Headline text in white bold font reading `'Learn how to get AT&T unlimited starting at'`.
  - `center`: Price display featuring large dark blue text `'$25 mo per line for 4 lines'`.
  - `bottom center`: Multiple hands of diverse skin tones holding four colorful smartphones (bright yellow-green, white, mint green, and vibrant orange).
- **Visible Text**: `AT&T`, `Learn how to get`, `AT&T unlimited`, `starting at`, `$25 mo`, `per line`, `for 4 lines`, `AT&T may temporarily slow data speeds if the network is busy.`, `Taxes & fees extra. Terms & restr's apply.`
- **Limitations**: Small disclaimer text slightly blurry due to low resolution; specific smartphone models not named.

### B. MP4 Video Frame Test (`ad_13`, `media/starbucks/scheduled-pickup-1094349916323568.mp4`)
- **Extracted Timestamps** (from `video_segment_metrics` midpoints): `["00:01.5", "00:03.5", "00:05.9", "00:08.9"]`
- **Model**: `gemini-3.5-flash-lite` (explicit fallback after `gemini-3.5-flash` transient 503/504)
- **Direct Observations**:
  - `00:01.5`: A smiling woman with reddish hair holds out a green iced Starbucks beverage towards the camera.
  - `00:03.5`: A person wearing a denim jacket holds a smartphone and a key ring with keys.
  - `00:05.9`: A close-up shot of coffee with a superimposed Starbucks app interface showing pickup time options.
  - `00:08.9`: A close-up background of coffee swirling, with promotional text and fine print at the bottom.
- **Visible Text**: `STARBUCKS REWARDS`, `Coffee break? We've got you.`, `Order ahead in the app`, `Pick the time that works for you`, `ASAP in 3-6 mins`, `11:10-11:15`, `11:15-11:20`.
- **Limitations**: Audio cues like funky music are inferred from on-screen subtitles rather than heard directly.

### C. Multimodal Usage Statistics (2 Live Asset Tests)
- **Calls**: `2` (`2` succeeded, `0` failed, `0` cache hits)
- **Input Tokens**: `5,701`
- **Output Tokens**: `935`
- **Total Latency**: `10,754.6 ms`
- **Estimated Cost**: `$0.000944`

### D. Grounding Rejection & Unit Tests
- Added `test_rejects_fabricated_media_path_and_timestamp` in [`code/tests/test_llm_validation.py`](code/tests/test_llm_validation.py), proving `media/fake/nonexistent.jpg` and unverified `00:45` timestamps are rejected.
- All **10/10 unit tests** pass (`python -m unittest discover -s code/tests -v`).

---

## 3. Investigation of Milestone 1 High Token Consumption

In Milestone 1 (`case_01`), 9 model calls consumed **66,425 total tokens** (`62,553` input + `3,872` output, `$0.0117`). Root causes:
1. **Quadratic multi-turn history growth**: Calling 27 tools across 7 separate turns re-sent the full accumulated conversation history on every turn.
2. **Redundant tool calls**: Gemini called both `compute_scope_ad_summary` AND individual `get_primary_outcomes` + `get_secondary_metrics` for every delivery.
3. **Per-turn primary model retries**: When `gemini-3.5-flash` hit 503/504, retrying it 3 times on *every* subsequent turn multiplied failed calls (21 failed calls in `task-261`).

### Concrete Optimizations
1. **Sticky per-request fallback** (implemented in `llm_client.py`): Once `gemini-3.5-flash` falls back to `gemini-3.5-flash-lite` on a request, keep `active_model` on the fallback for remaining turns of that request.
2. **Batching & turn budget**: Keep `max_tool_turns=6` and encourage `compute_scope_ad_summary` before drilling into individual deliveries only when `status == "pending"` or `unavailable`.
3. **Asset-level media cache**: `.media_cache.jsonl` ensures the 88 media files are inspected at most once across all 500 cases.
