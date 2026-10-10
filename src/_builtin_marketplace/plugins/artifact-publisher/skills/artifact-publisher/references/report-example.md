# Worked report: a decision report with components

The report follows the content system `agnes/decision-report@1`: publish it with `content_system="agnes/decision-report@1"` (the CLI and MCP accept the reference as given), so its section markers and order are checked.

One complete report: a decision first, the numbers it rests on, the cause
and the action as the author's own text, and the provenance of the data.
Names (`revenue/mrr`, the columns) are placeholders; look the real metric
up and use its approved dimensions. Component reference:
`references/components.md`; queries: `artifact-live-data`.

## `queries.json`

```json
{"schema": 1, "queries": [
  {"name": "mrr_now", "metric": "revenue/mrr", "time_range": {"last_days": 1}, "max_rows": 1, "reader_filters": ["country"]},
  {"name": "mrr_by_country", "metric": "revenue/mrr", "dimensions": ["country"], "time_range": {"last_days": 1}, "max_rows": 20, "reader_filters": ["country"]},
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
<p>Recurring revenue is close to plan and the gap sits in one market. Keep the Q4 plan and contact the two affected customers.</p>

<!-- cs:actions -->
<h2>Action list</h2>
<ul>
  <li><strong>Contact customers:</strong> offer the higher tier to named accounts.</li>
  <li><strong>Update the forecast:</strong> change the forecast and rerun planning.</li>
  <li><strong>Monitor:</strong> take no action; review at the next report.</li>
</ul>

<!-- cs:status -->
<h2>Status against target</h2>
<agnes-filter for="mrr_kpi,mrr_countries" dimension="country" label="Country"
              options="CZ,DE,US"></agnes-filter>
<div class="kpis">
  <agnes-kpi id="mrr_kpi" query="mrr_now" value="value" label="Monthly recurring revenue"
             format="currency" unit="USD" target-query="mrr_plan" target-value="plan"
             at-risk="0.03" off-track="0.08"></agnes-kpi>
</div>
<agnes-chart query="mrr_trend" type="line" x="period" y="value"></agnes-chart>
<agnes-table id="mrr_countries" query="mrr_by_country" columns="country,value" labels="Country,MRR"></agnes-table>

<!-- cs:problems -->
<h2>Problems and likely causes</h2>
<p>Hypothesis: most of the shortfall is one market where two large contracts
renewed at a lower tier. The other markets are on or above plan.</p>

<!-- cs:recommendations -->
<h2>Recommended actions</h2>
<ul>
  <li>Contact customers: account management offers both accounts the higher tier by the end of the month.</li>
  <li>Monitor the other markets until the November close.</li>
</ul>

<!-- cs:provenance -->
<h2>Data and verification</h2>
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

Recurring revenue is close to plan and the gap sits in one market. Keep the
Q4 plan and contact the two affected customers.

<!-- cs:actions -->
## Action list

- **Contact customers:** offer the higher tier to named accounts.
- **Update the forecast:** change the forecast and rerun planning.
- **Monitor:** take no action; review at the next report.

<!-- cs:status -->
## Status against target

Monthly recurring revenue against the Q4 plan (query `mrr_now`, target from
`mrr_plan`), the six-month trend (`mrr_trend`) and revenue by country
(`mrr_by_country`).

<!-- cs:problems -->
## Problems and likely causes

Hypothesis: most of the shortfall is one market where two large contracts
renewed at a lower tier. The other markets are on or above plan.

<!-- cs:recommendations -->
## Recommended actions

- Contact customers: account management offers both accounts the higher tier by the end of the month.
- Monitor the other markets until the November close.

<!-- cs:provenance -->
## Data and verification

Data as of, metric and approver: see the provenance block and the "Check
numbers" page of this artifact.
```

Do not copy figures from the live queries into the Markdown source or into
the sentences around the components: they would be stale by the next
refresh and nothing would show it.
