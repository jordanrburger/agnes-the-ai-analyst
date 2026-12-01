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
  {"name": "mrr_by_country", "metric": "revenue/mrr", "dimensions": ["country"], "time_range": {"last_days": 1}, "reader_filters": ["country"]},
  {"name": "mrr_trend", "metric": "revenue/mrr", "time_range": {"last_days": 180}, "grain": "month"},
  {"name": "mrr_plan", "sql": "SELECT 120000 AS plan", "description": "Plan figure agreed for the quarter"}
]}
```

`max_rows` is a cap, not a cut: a result with more rows fails and shows
nothing, so leave it out unless you want a lower cap, and cut a list with
`ORDER BY … LIMIT N` in the query.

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

## Variant: click down from account to campaign to ad group

Readers click an account bar to narrow the campaigns and ad groups, then a
campaign row to narrow the ad groups. Every parameter is `string[]` with
default `[]` and the `IS NULL` guard, so *Reset* means all.

```json
{"schema": 1, "queries": [
  {"name": "spend_by_account",
   "sql": "SELECT account_id, account_name, SUM(spend) AS spend FROM ad_spend GROUP BY account_id, account_name ORDER BY spend DESC LIMIT 200"},
  {"name": "spend_by_campaign",
   "sql": "SELECT campaign_id, campaign_name, SUM(spend) AS spend FROM ad_spend WHERE ($accounts IS NULL OR account_id IN ($accounts)) GROUP BY campaign_id, campaign_name ORDER BY spend DESC LIMIT 200",
   "parameters": [{"name": "accounts", "type": "string[]", "default": []}]},
  {"name": "spend_by_ad_group",
   "sql": "SELECT ad_group_name, SUM(spend) AS spend FROM ad_spend WHERE ($accounts IS NULL OR account_id IN ($accounts)) AND ($campaigns IS NULL OR campaign_id IN ($campaigns)) GROUP BY ad_group_name ORDER BY spend DESC LIMIT 200",
   "parameters": [{"name": "accounts", "type": "string[]", "default": []},
                  {"name": "campaigns", "type": "string[]", "default": []}]}
]}
```

```html
<agnes-chart query="spend_by_account" type="bar" x="account_name" y="spend"
             drill="accounts" drill-column="account_id" drill-clears="campaigns"></agnes-chart>
<agnes-table query="spend_by_campaign" columns="campaign_name,spend" labels="Campaign,Spend"
             drill="campaigns" drill-column="campaign_id"></agnes-table>
<agnes-table query="spend_by_ad_group" columns="ad_group_name,spend" labels="Ad group,Spend"></agnes-table>
```

The account chart keeps every account bar (its query does not take
`accounts`, and a source never filters itself anyway); the campaign table
follows the account; the ad-group table follows both. `drill-clears`
resets the campaign choice whenever the account changes, in the same step,
so the ad groups are never asked for a new account with an old campaign.
Each result at its defaults (All) must fit the row cap, which the publish
check runs; the `LIMIT 200` top lists keep them under it (a date parameter
works too).
