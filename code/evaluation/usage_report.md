# Token Usage and Cost Report

## Summary (Final 500-Case Hybrid Submission)

- **Requests Processed**: 500 (50 passing LLM decisions + 450 deterministic baseline decisions)
- **Total Model API Calls**: 456 (245 succeeded, 211 failed, 171 retries)
- **Total Tool Calls**: 220
- **Total Input Tokens**: 533683
- **Total Output Tokens**: 53037
- **Total Tokens**: 586720
- **Average Tokens per Request (500-case avg)**: 1173.44
- **Estimated Total Cost (USD)**: $0.054491
- **Estimated Cost per Request (USD)**: $0.000109

## Per-Provider & Per-Model Breakdown

| Provider | Model | Cases | API Calls | Success | Failed | Retries | Tool Calls | Input Tokens | Output Tokens | Est. Cost (USD) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| deterministic-local | evidence-engine-v1 | 450 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | $0.000000 |
| google-gemini | gemini-3.5-flash | 1 | 9 | 4 | 5 | 4 | 2 | 7976 | 471 | $0.001312 |
| google-gemini | gemini-3.5-flash-lite | 37 | 421 | 220 | 201 | 163 | 207 | 497187 | 47086 | $0.053179 |
| groq | openai/gpt-oss-120b | 12 | 26 | 21 | 5 | 4 | 11 | 28520 | 5480 | $0.000000 |
