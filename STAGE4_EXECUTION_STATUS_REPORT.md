# Stage 4 Execution Status Report

**Branch**: `feat/orchestrate-agent`  
**Time**: `2026-12-13T17:02 IST` (58 minutes remaining before `18:00 IST` deadline)  
**Original `output.csv` SHA-256**: `f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa` (unchanged)

---

## 1. Execution Status & Coverage

- Background execution (`task-647`) was interrupted by a server restart at `17:01 IST` with **`61 / 500`** unique cases checkpointed (`439` remaining).
- Because `< 60` minutes remain before `18:00 IST`, remaining `439` cases cannot complete sequentially before the deadline while reserving time for validation and packaging.
- **Checkpointed Coverage (`61 / 500`, `0` duplicates, saved to `output_candidate_61.csv`)**:
  - `fresh_groq`: `10`
  - `fresh_google-gemini` / `fresh_gemini`: `41`
  - `cache_hit`: `2`
  - `fallback` (explicitly marked): `8`

---

## 2. Independent Evaluator Results

- **61 Checkpointed Cases**: **`58 / 61 PASS`**, **`3 / 61 FAIL`**
  - `case_73` (`fresh_google-gemini`): `Empty evidence_refs_json`
  - `case_89` (`fresh_google-gemini`): `Empty evidence_refs_json`
  - `case_94` (`fresh_google-gemini`): `Empty evidence_refs_json`
- **500-Case Baseline `output.csv`**: **`500 / 500 PASS`**, **`0 / 500 FAIL`** under the upgraded independent SQLite oracle evaluator.

---

## 3. Actual Usage Across the 61 Checkpointed Cases

| Provider | Model | Cases | Attempts (OK / Fail) | Retries | Tool Calls | Input Tokens | Output Tokens | Est. Cost |
|---|---|---|---|---|---|---|---|---|
| `groq` | `openai/gpt-oss-120b` | 12 | 26 (21 / 5) | 4 | 11 | 28,520 | 5,480 | $0.000000 |
| `google-gemini` | `gemini-3.5-flash-lite` | 41 | 461 (236 / 225) | 182 | 219 | 529,275 | 49,660 | $0.056957 |
| `google-gemini` | `gemini-3.5-flash` | 8 | 59 (5 / 54) | 40 | 3 | 8,927 | 504 | $0.001312 |
| **Total** | — | **61** | **546 (262 / 284)** | **226** | **233** | **566,722** | **55,644** | **$0.058269** |
