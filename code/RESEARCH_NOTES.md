# Research Notes — HackerRank Orchestrate December 2026

## 1. Dataset Inventory

| File / Folder | Size / Count | Purpose |
| --- | --- | --- |
| `dataset/marketing_requests.csv` | 500 rows | Scored client budget allocation requests (`case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`). |
| `dataset/sample_marketing_requests.csv` | 37 rows | Sample requests (0 overlap with the 500 scored requests). |
| `dataset/sample_output.csv` | 37 rows | Worked reference plans matching `sample_marketing_requests.csv`. |
| `dataset/output.csv` | 0 data rows | Blank submission header template. |
| `dataset/output_json.md` | — | JSON field specification for `output.csv`. |
| `dataset/campaign_briefs/` | 30 `.md` files | Shared campaign briefs (`campaign_01`–`campaign_30`). |
| `dataset/media/` | 88 files (`.mp4`: 28, `.jpg`: 60) | Creative image and video assets referenced by `ads.sqlite`. |
| `dataset/ads.sqlite` | `ads` (221 rows) | Client (`campaign`: 207) and competitor (`peer`: 14) creatives. |
| `dataset/case_scopes.sqlite` | `case_scopes` (1,239 rows) | Case-specific and peer delivery scopes, eligibility, and scope spend caps. |
| `dataset/ad_limits.sqlite` | `ad_limits` (792 rows) | Ad-specific spend and remaining capacity limits per scope. |
| `dataset/delivery_report.sqlite` | `delivery_report` (2,155 rows) | Ad delivery metrics (impressions, clicks, interactions, video_starts, spend_usd). |
| `dataset/outcome_reports.sqlite` | `outcome_reports` (4,571 rows) | Funnel (`2,289`) and qualifying outcome (`2,282`) snapshots with `reported_on` and `settles_on`. |
| `dataset/secondary_reports.sqlite` | `secondary_reports` (2,193 rows) | Secondary metric numerators, denominators, `window_days`, `reported_on`, `settles_on`. |
| `dataset/ab_tests.sqlite` | `ab_tests` (210 rows, 98 distinct `comparison_id`) | Completed A/B comparisons linking `arm_id` and `delivery_id`. |
| `dataset/video_segment_metrics.sqlite` | `video_segment_metrics` (594 rows, 270 deliveries) | Segment-level video playback and CTA click counts in milliseconds. |

## 2. Database Schemas

- `ads(ad_id TEXT, campaign_id TEXT, ad_copy TEXT, cta TEXT, media_path TEXT, ad_source TEXT, brand TEXT)`
- `case_scopes(scope_id TEXT, case_id TEXT, country TEXT, region TEXT, audience TEXT, platform TEXT, channel TEXT, device TEXT, os TEXT, language TEXT, age_band TEXT, eligible INTEGER, max_spend_usd REAL)`
- `ad_limits(limit_id TEXT, scope_id TEXT, ad_id TEXT, max_spend_usd REAL, remaining_capacity INTEGER, effective_on TEXT, reported_on TEXT, reason TEXT)`
- `delivery_report(delivery_id TEXT, scope_id TEXT, delivery_date TEXT, impressions INTEGER, clicks INTEGER, interactions INTEGER, video_starts INTEGER, spend_usd REAL, ad_id TEXT)`
- `outcome_reports(report_id TEXT, delivery_id TEXT, event TEXT, stage TEXT, count INTEGER, reported_on TEXT, settles_on TEXT, measurement_definition TEXT)`
- `secondary_reports(report_id TEXT, delivery_id TEXT, metric TEXT, numerator INTEGER, denominator INTEGER, window_days INTEGER, reported_on TEXT, settles_on TEXT)`
- `ab_tests(comparison_id TEXT, arm_id TEXT, delivery_id TEXT, assignment_method TEXT, changed_element TEXT, held_fixed TEXT, reported_on TEXT)`
- `video_segment_metrics(segment_report_id TEXT, delivery_id TEXT, segment_start_ms INTEGER, segment_end_ms INTEGER, playbacks_at_start INTEGER, playbacks_at_end INTEGER, cta_clicks INTEGER, reported_on TEXT)`

## 3. Primary and Foreign-Key Relationships

Validated on the full dataset (0 orphan scopes, 0 orphan ads, 0 missing cases):
- `marketing_requests.case_id` → `case_scopes.case_id`
- `marketing_requests.campaign_id` → `ads.campaign_id` and `campaign_briefs/*.md`
- `case_scopes.scope_id` → `delivery_report.scope_id`
- `delivery_report.ad_id` → `ads.ad_id`
- `delivery_report.delivery_id` → `outcome_reports.delivery_id`, `secondary_reports.delivery_id`, `ab_tests.delivery_id`, `video_segment_metrics.delivery_id`
- `(ad_limits.scope_id, ad_limits.ad_id)` → per-scope, per-ad spend and capacity constraints

## 4. Reporting Date Fields

- `marketing_requests.as_of`: Decision cutoff date (`YYYY-MM-DD`). Any report with `reported_on > as_of` must be excluded.
- `marketing_requests.decision_deadline`: Latest date by which a decision or test result can be used.
- `delivery_report.delivery_date`: Date the delivery ran.
- `outcome_reports.reported_on` & `settles_on`: `reported_on` is when the snapshot was published; `settles_on` (62 non-null rows) indicates when pending outcomes settle. If `settles_on > as_of`, the outcome is pending, not confirmed.
- `secondary_reports.reported_on` & `settles_on`: `settles_on` (77 non-null rows) indicates when the secondary observation window settles. If `reported_on > as_of` or `settles_on > as_of`, the secondary metric is `pending` (unless no report exists at all, in which case `unavailable`).
- `ad_limits.effective_on` & `reported_on`: Filter by `reported_on <= as_of` and `effective_on <= as_of` (or latest applicable limit).
- `ab_tests.reported_on` & `video_segment_metrics.reported_on`: Must satisfy `reported_on <= as_of`.

## 5. Measurement Definitions

Three primary objectives across the 500 requests:
1. `cost_per_outcome`: `spend_usd / qualifying_outcomes` (lower is better; `null` if `qualifying_outcomes == 0`).
2. `max_confirmed_outcomes`: `qualifying_outcomes` count (higher is better).
3. `net_value`: `qualifying_outcomes * (outcome_value_usd - incentive_cost_usd) - spend_usd` (higher is better; `incentive_cost_usd` defaults to `0.0` when empty).

Secondary metrics:
- Rate = `(numerator / denominator) * 100` (percent), rounded to 2 decimal places for display.
- `secondary_operator` is either `<=` (28 metrics, e.g., return/uninstall/failure/rejection rates) or `>=` (5 metrics, e.g., `intended_audience_share_of_delivered_guides`, `approved_poster_share_of_qr_entries`, `target_company_share_of_booked_demos`, `first_attempt_assigned_test_link_share`, `correct_practice_org_share_of_workflow_starts`).
- `meets_limit`: `true` if confirmed and satisfies operator/limit, `false` if confirmed and violates limit, `null` if pending/unavailable.

## 6. Campaign Brief Structure

30 markdown files in `dataset/campaign_briefs/`, each containing:
- Campaign title & `Campaign ID` (`campaign_01`..`campaign_30`)
- `What the campaign is about` (markets, target audience, eligibility rules)
- `Success criteria` (`Primary metric`, `Qualifying outcome`)
- `Budget` (`Total budget`, `Testing allowance`, `Decision deadline`)

## 7. Creative Media Inventory

- 221 ads in `ads.sqlite`: 207 `campaign` ads, 14 `peer` ads.
- 88 media files in `dataset/media/`: 60 `.jpg` images, 28 `.mp4` videos.
- `video_segment_metrics.sqlite` covers 270 deliveries with `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`.

## 8. Sample Request & 9. Sample Output Analysis

- `sample_marketing_requests.csv` and `sample_output.csv` (37 cases) demonstrate exact schema expectations:
  - `allocations_json`: `[{"ad_variant_id": ..., "scope": {"scope_id": ...}, "allocation_usd": ...}]`
  - `unallocated_budget_usd`: `budget_usd - sum(allocation_usd)` (rollout allocations only; proposed test cost is NOT deducted).
  - `decision_metrics_json`: reports `spend_usd`, `qualifying_outcomes`, `primary`, and `secondary` for evaluated `(ad_id, scope_id)` pairs.
  - `creative_recommendations_json`: specific `ad_variant_id`, `element`, `proposed_change`, `reference`, `reason`, `source_id`.
  - `comparisons_json`: `status: "analyzed"` for completed `ab_tests` (with `comparison_id`, `arms`, `varied`, `held_fixed`, `finding`) and `status: "proposed"` for future tests (`comparison_id: null`, `decision_rule`, plus `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, `fits_deadline` when requested).
  - `evidence_refs_json`: `[{"source_id": ..., "detail": ...}]`.

## 10. Important Data-Quality Problems and Edge Cases

1. **Ineligible scopes (`eligible = 0`)**: Must never receive allocations, even if they have high raw conversion counts (e.g., `case_02`).
2. **Peer scopes (`eligible IS NULL`, `case_id IS NULL`)**: Used only as inspiration/benchmarks when comparable; never fundable as client scopes.
3. **Future / Unsettled reports**: Reports with `reported_on > as_of` must be excluded; reports with `settles_on > as_of` must be marked `pending` (value `null`, `meets_limit: null`) and not funded as confirmed passes.
4. **Ad-specific limits (`ad_limits.sqlite`)**: `max_spend_usd = 0.0` blocks an ad in a scope; `remaining_capacity` (when non-null) caps additional spend/outcomes; multiple limit rows may exist for the same `(scope_id, ad_id)` across dates—filter by `reported_on <= as_of` and `effective_on <= as_of`.
5. **Zero qualifying outcomes**: `cost_per_outcome` is `null` (`unavailable`), never division by zero.
6. **Zero denominator in secondary reports**: Secondary metric is `unavailable`, `meets_limit: null`.
7. **No LLM API keys in environment**: `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` are all unset; therefore, our core engine must be 100% deterministic, evidence-grounded, and reproducible without external API dependencies, while optionally supporting LLM enrichment if an API key is supplied.
