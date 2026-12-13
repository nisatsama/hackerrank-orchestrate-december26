# HackerRank Orchestrate December 2026 — Solution

Evidence-driven marketing budget allocation agent and deterministic evaluator for **Are the Campaigns Working?**.

## Setup

Requires Python 3.10+ (tested on Python 3.12.10). Uses only the Python standard library (`requirements.txt` has no mandatory third-party dependencies).

## Reproduce `output.csv` and Evaluation Reports

From the repository root:

```bash
python code/main.py
python code/evaluation/main.py
```

Run the test suite:

```bash
python -m unittest discover -s code/tests -v
```

## Architecture

- `tools/brief_retriever.py`: Loads the 30 campaign briefs from `dataset/campaign_briefs/`.
- `tools/evidence_retriever.py`: Indexes all 8 SQLite tables (`ads`, `case_scopes`, `ad_limits`, `delivery_report`, `outcome_reports`, `secondary_reports`, `ab_tests`, `video_segment_metrics`) with strict `as_of` cutoff filtering, latest-snapshot deduplication, and `settles_on` pending detection.
- `analytics/metrics.py`: Computes deterministic primary (`cost_per_outcome`, `max_confirmed_outcomes`, `net_value`) and secondary (`<=`, `>=`) metrics.
- `analytics/budget_optimizer.py`: Allocates budget across eligible, secondary-passing placements while enforcing scope caps, ad limits, and remaining capacity.
- `analytics/ab_analysis.py`: Analyzes completed A/B comparisons by pooling arm deliveries and proposes controlled follow-up tests with cost/budget/deadline feasibility.
- `analytics/creative_inspector.py`: Inspects video segment engagement (timestamped CTA clicks/playbacks) and ad copy/CTA metadata.
- `validation/output_validator.py`: Deterministically validates schema, JSON arrays, budget reconciliation, eligibility, and evidence provenance.
- `evaluation/evaluator.py` & `evaluation/main.py`: Evaluates all 500 scored requests and writes `evaluation/evaluation.md` and `evaluation/usage_report.md`.

## Reproducibility & Cost

The core pipeline is 100% deterministic (`provider=deterministic-local`, `model=evidence-engine-v1`), producing identical `output.csv` and `evaluation/evaluation.md` across runs with $0.0000 API cost.
