# Final Submission Checklist

- [x] **Branch Isolation**: All work completed on `feat/orchestrate-agent` (`main` untouched).
- [x] **Challenge Inputs Preserved**: `dataset/`, `problem_statement.md`, `AGENTS.md`, `README.md`, `SUBMISSION.md`, `agent_trace_instructions.md` unmodified.
- [x] **Tests**: `python -m unittest discover -s code/tests -v` — 43/43 tests passing (including 19 adversarial evaluator scenarios).
- [x] **Final `output.csv`**: 500 data rows, 500 unique `case_id`s, exact 8-column header, valid JSON arrays, **500/500 PASS** on independent evaluator (`50` passing LLM decisions + `450` complete deterministic baseline decisions).
- [x] **Original Deterministic Baseline Preserved**: `code/evaluation/deterministic_baseline_output.csv` (`SHA-256: f9cd24fc831d2f52961d906cf09b4ac09cbf93b035b7e1bb55679c14ee92bfaa`).
- [x] **Evaluation & Usage Reports**: `code/evaluation/evaluation.md` (500 PASS, 0 FAIL with provenance) and `code/evaluation/usage_report.md` (actual token & cost totals).
- [x] **Code Archive**: `code.zip` at repository root — excludes `__pycache__`, `.env`, caches, and datasets; includes `evaluation/evaluation.md`, `evaluation/usage_report.md`, `evaluation/scored_traces.jsonl`.
- [x] **Transcript Archive**: `chat_transcript.zip` at repository root — contains `log.txt` and `agent-trace.zip`.
- [x] **Secret Scan**: Verified 0 API keys or credentials in `output.csv`, `code.zip`, and `chat_transcript.zip`.
- [x] **Ready for Upload**: Upload `code.zip`, `output.csv`, and `chat_transcript.zip` on the [December challenge page](https://www.hackerrank.com/contests/hackerrank-orchestrate-december26/challenges/are-the-campaigns-working) before `2026-12-13 18:00 IST`, then complete the AI interview before `19:00 IST`.
