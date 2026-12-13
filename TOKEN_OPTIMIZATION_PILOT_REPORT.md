# Token Optimization Pilot Report

**Branch**: `feat/orchestrate-agent`  
**Date**: 2026-12-13  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Token Consumption Analysis (`case_57`, `case_59`, `case_60`, `case_61`)

Baseline Groq pilot averaged **6,852.2 total tokens/case** (`5,318.6` input + `1,533.6` output):
1. **13 tool schemas JSON**: `4,025` chars (`~1,006` tokens) sent on **every** tool-calling turn (`~2,012` tokens across 2 turns).
2. **`campaign_reasoning.txt` + system instructions**: `1,989` chars (`~497` tokens/turn).
3. **`get_case_evidence_bundle()`**: `3,863–4,579` chars (`~965–1,144` tokens), repeating `"name"`, `"unit"`, `"operator"`, `"limit"`, and empty lists (`ad_limits: []`, `ab_comparisons: []`).
4. **Reasoning output tokens**: `openai/gpt-oss-120b` averaged `1,533.6` completion tokens/case at default reasoning effort.
5. **Turn 2 `AgentDecisionOutput` tool misfire**: Naming `AgentDecisionOutput` in the prompt caused Groq to attempt calling it as a tool before falling into the `json_object` turn.

---

## 2. Optimizations Implemented

1. **Focused 5-tool schema (`get_focused_callable_map` in [`agent_tools.py`](code/agent/agent_tools.py)) + 1-line descriptions (`<=70` chars)** in [`groq_client.py`](code/agent/groq_client.py): Cut tool-schema overhead by ~78%.
2. **Compressed `get_case_evidence_bundle()`** in [`agent_tools.py`](code/agent/agent_tools.py): Compact keys (`ad_id`, `scope_id`, `primary.{val,st}`, `secondary.{val,st,ok,num,den}`), `brief` capped at 280 chars, `ad_copy` capped at 160 chars, and empty keys omitted while retaining all IDs, denominators, and `as_of` filters.
3. **Compressed prompt ([`campaign_reasoning.txt`](code/agent/prompts/campaign_reasoning.txt))**: Reduced from `1,989` chars to `~850` chars and removed `AgentDecisionOutput` from Groq's system prompt so Groq does not attempt to call it as a tool.
4. **Low reasoning effort**: Added `reasoning_effort="low"` on `openai/gpt-oss-*` requests, cutting average output tokens by **40.3%** (`1,533.6 -> 915.0` tokens/case).

---

## 3. Regression Tests (`42 / 42 PASSED` in `3.361s`)

- `test_06_context_compression_and_evidence_completeness` ([`test_groq_and_providers.py`](code/tests/test_groq_and_providers.py)): Verified compressed `get_case_evidence_bundle()` stays compact (`<4500` chars even with A/B + video segments) while preserving all `scopes`, `summaries`, `deliveries`, `reports`, `ad_limits`, `ab_comparisons`, and `video_segments`.
- All 41 existing unit, provider, and 19 adversarial tests continue passing.

---

## 4. Five New Unseen Cases Pilot (`case_68`, `case_70`, `case_71`, `case_72`, `case_73`, `workers=1`)

| Case | Campaign | Provider / Model | Status | Calls (OK/Fail) | Retries | Tool Calls | Tokens (In / Out / Total) | Latency | Independent Eval |
|---|---|---|---|---|---|---|---|---|---|
| `case_68` | `campaign_20` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 2 (2 / 0) | 0 | 1 | 2,356 / 704 / **3,060** | 6.54s | **PASS** |
| `case_70` | `campaign_20` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (3 / 0) | 0 | 1 | 3,942 / 889 / **4,831** | 31.28s | **PASS** |
| `case_71` | `campaign_25` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 8 (5 / 3) | 2 | 3 | 11,335 / 1,106 / **12,441** | 125.11s | **PASS** |
| `case_72` | `campaign_19` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (3 / 0) | 0 | 1 | 4,345 / 926 / **5,271** | 31.00s | **PASS** |
| `case_73` | `campaign_29` | `groq` / `openai/gpt-oss-120b` | `llm_ok` | 3 (3 / 0) | 0 | 1 | 4,470 / 950 / **5,420** | 56.43s | **PASS** |

### Pilot Totals & Honest Target Assessment
- **Completion Rate**: **5 / 5 (`100%`)** via Groq `openai/gpt-oss-120b` (`fallback_count: 0`).
- **Independent Evaluator**: **5 / 5 PASS**, **0 FAIL**.
- **Totals**: `19` calls (`16` succeeded, `3` failed), `2` retries, `7` tool calls, `26,448` input + `4,575` output = `31,023` total tokens (`$0.0000`).
- **Average Total Tokens / Case**: **`6,204.6`** (vs `6,852.2` baseline; **best single case `case_68` hit `3,060` tokens in 2 calls**).
- **Why the 5-case mean exceeded 4,000**:
  1. On `case_70`, `case_72`, and `case_73`, Turn 2 returned non-JSON or triggered `jdata` Turn 3 (`+1,800` tokens each).
  2. `case_71` executed `3` tool calls + `1` correction turn (`12,441` tokens).
  - If Turn 2 directly emits JSON (as in `case_68` at `3,060` tokens), standard cases average `~3,000–3,500` tokens; with 3-turn fallback + multi-tool cases, realistic average is `~4,800–6,200` tokens/case.
