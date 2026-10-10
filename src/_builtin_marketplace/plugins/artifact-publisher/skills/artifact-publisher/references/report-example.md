# Worked report: a decision report with components

One complete report: a decision first, the numbers it rests on, the cause
and the action as the author's own text, and the provenance of the data.
Names (`revenue/mrr`, the columns) are placeholders; look the real metric
up and use its approved dimensions. Component reference:
`references/components.md`; queries: `artifact-live-data`.

## `queries.json`

```json
{"schema": 1, "queries": [
  {"name": "mrr_now", "metric": "revenue/mrr", "time_range": {"last_days": 1}, "max_rows": 1},
  {"name": "mrr_by_country", "metric": "revenue/mrr", "dimensions": ["country"], "time_range": {"last_days": 1}, "max_rows": 20},
  {"name": "mrr_trend", "metric": "revenue/mrr", "time_range": {"last_days": 180}, "grain": "month", "max_rows": 12},
  {"name": "mrr_plan", "sql": "SELECT 120000 AS plan", "description": "Plan figure agreed for the quarter"}
]}
```

Publish with `data_mode="shared"`. The plan figure is the author's own
number, so it is an `sql` entry and shows as Not verified; the metric
entries are verified while their approval holds.

## `index.html`

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Recurring revenue: keep the Q4 plan?</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 1rem; }
</style>
<script src="/_static/chart.umd.min.js"></script>
<script src="/_static/agnes-components.js"></script>
</head>
<body>
<h1>Recurring revenue: keep the Q4 plan?</h1>

<h2>Decision</h2>
<p>Keep the Q4 plan. Recurring revenue is close to plan and the gap is
explained by one market.</p>

<h2>Where we stand</h2>
<div class="kpis">
  <agnes-kpi query="mrr_now" value="mrr" label="Monthly recurring revenue"
             format="currency" unit="USD" target-query="mrr_plan" target-value="plan"
             at-risk="0.03" off-track="0.08"></agnes-kpi>
</div>
<agnes-chart query="mrr_trend" type="line" x="month" y="mrr"></agnes-chart>

<h2>Where the gap is</h2>
<agnes-table query="mrr_by_country" columns="country,mrr" labels="Country,MRR"></agnes-table>

<h2>Cause</h2>
<p>Most of the shortfall is one market where two large contracts renewed
at a lower tier. The other markets are on or above plan.</p>

<h2>Action</h2>
<ul>
  <li>Account management contacts both customers about the higher tier by the end of the month.</li>
  <li>Review the forecast again after the November close.</li>
</ul>

<h2>How these numbers were checked</h2>
<agnes-provenance query="mrr_now"></agnes-provenance>
</body>
</html>
```

## `markdown_source`

Publish the same report with its Markdown source so readers and agents get
the text without the markup. The components are live-data elements, so the
source names the queries instead of repeating figures:

```markdown
# Recurring revenue: keep the Q4 plan?

## Decision

Keep the Q4 plan. Recurring revenue is close to plan and the gap is
explained by one market.

## Where we stand

Monthly recurring revenue against the Q4 plan (query `mrr_now`, target
from `mrr_plan`), with the six-month trend (`mrr_trend`).

## Where the gap is

Recurring revenue by country (query `mrr_by_country`).

## Cause

Most of the shortfall is one market where two large contracts renewed at a
lower tier. The other markets are on or above plan.

## Action

- Account management contacts both customers about the higher tier by the end of the month.
- Review the forecast again after the November close.

## How these numbers were checked

Data as of, metric and approver: see the provenance block and the
"Check numbers" page of this artifact.
```

Do not copy figures from the live queries into the Markdown source or into
the sentences around the components: they would be stale by the next
refresh and nothing would show it.
