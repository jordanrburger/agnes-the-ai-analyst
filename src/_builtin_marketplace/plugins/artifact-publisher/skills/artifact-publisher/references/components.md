# Report components

Four custom elements that show live query results in a report without
writing script: `<agnes-kpi>`, `<agnes-table>`, `<agnes-chart>` and
`<agnes-provenance>`. Use them in a document whose artifact has live data
(`artifact-live-data`); a complete report is in
`references/report-example.md`.

```html
<script src="/_static/agnes-components.js"></script>
```

Put the tag in the `<head>` or the body. Load `/_static/chart.umd.min.js`
before it only when the document uses `<agnes-chart>`. The elements wait for
the live-data helper (`Agnes`), which Agnes injects into the document by
itself, and re-render on every refresh.

## Contract version 1

`Agnes.components.version` is `1` (also `window.AgnesComponents.version`).
Version 1 elements accept only the attributes listed here; an unknown
attribute is ignored. A later version may add attributes and elements but
must keep every version 1 document working unchanged.

Every value is shown as text. An attribute is never evaluated as code or
HTML. Styling comes from CSS custom properties with defaults, and the
document's design-system tokens (`--ds-*`) are used when present:
`--agnes-text`, `--agnes-muted`, `--agnes-border`, `--agnes-surface`,
`--agnes-radius`, `--agnes-pad`, `--agnes-font`, `--agnes-ok`,
`--agnes-warn`, `--agnes-bad`, `--agnes-verified`, `--agnes-chart-height`.

## Column names of a `metric` query

Agnes compiles a `metric` entry with fixed aliases: the aggregate is always
the column `value`, and the time grain (when `grain` is set) is always the
column `period`. Each requested dimension keeps its own name. Use
`value="value"`, `x="period" y="value"` and so on; do not guess the metric's
own name. An `sql` entry names its columns itself.

## `<agnes-kpi>`

```html
<agnes-kpi query="mrr_now" value="mrr" label="Monthly recurring revenue"
           format="currency" unit="USD"
           target-query="mrr_plan" target-value="plan"
           direction="higher" at-risk="0.05" off-track="0.10"></agnes-kpi>
```

| Attribute | Meaning |
|---|---|
| `query` | the query name; it must return exactly ONE row |
| `value` | the numeric column to show |
| `label` | text above the number |
| `unit` | text after the number; with `format="currency"` the 3-letter ISO currency code |
| `format` | `number` (default), `percent` (the value is a fraction: `0.12` shows 12%) or `currency` |
| `target` | a literal target number |
| `target-query`, `target-value` | the target from another one-row query; mutually exclusive with `target` |
| `direction` | `higher` (default, bigger is better) or `lower` |
| `at-risk`, `off-track` | relative deviation limits, defaults `0.05` and `0.10`; `off-track` must exceed `at-risk` |

Status is the relative deviation from the target in the bad direction:
below `at-risk` is **On track**, below `off-track` is **At risk**, anything
else is **Off track**. With `direction="lower"` a value above the target is
the bad direction. The element also shows the delta against the target as a
signed percentage. There is no previous-period comparison in version 1.

A KPI with no target shows the number and the verification chip only.

### Unknown, never green

The status is **Unknown** (and the number `—` when it cannot be read) when
the query returns no row or more than one row, the
column is missing, the value or target is null or not a number, the target
is zero or negative, both `target` and `target-query` are set, or the limits
are invalid. A reason line says which. A missing target is not an error;
no target means no status.

## `<agnes-table>`

```html
<agnes-table query="by_country" columns="country,mrr" labels="Country,MRR"></agnes-table>
```

`columns` (default: all) picks and orders columns, `labels` renames them,
`key` optionally names a column whose value identifies each row for Ask
Agnes (Pick and Region). Every component also marks itself with
`data-agnes-query` so Ask Agnes knows which query fed it.
Cells are text; a column of numbers is right-aligned and formatted. The
table shows the first 200 rows of a complete result and says so.

### A query over its row cap

Live data is the whole result or an error. When a query's result would have
more rows than its row cap (the instance's per-query limit, 5000 by default,
or the query's lower `max_rows`), every component reading it — table, chart,
KPI, filter — shows the reason instead of any rows ("query 'orders' returns
more than 5000 rows; live data is never shown in part"). Components on other
queries keep working. Fix the query: aggregate in SQL, add a date
parameter, write a top-N list as `ORDER BY … LIMIT N`, or build a hosted
data App when every row is needed.

## `<agnes-chart>`

```html
<agnes-chart query="mrr_trend" type="line" x="month" y="mrr" series="country"></agnes-chart>
```

`type` is `line` (default) or `bar`; `x` and `y` name columns; `series`
optionally splits one line or bar group per value of a column. Needs
`/_static/chart.umd.min.js`. Data comes from the query only; there are no
callbacks or options to pass. Colours follow `--ds-chart-1` and onwards.

## `<agnes-provenance>`

```html
<agnes-provenance query="mrr_now"></agnes-provenance>
```

Shows when the data is as of, the status of the query, the metric name and
who approved it when it is verified, and a "Check numbers" link to the
trusted page at `/p/{share_id}/numbers`.

## `<agnes-action>`

```html
<agnes-action action="file-issue" label="File an issue"></agnes-action>
```

A button for an action the version declares (`--actions`). It only opens
Agnes' own action page in a new tab, where the reader prepares, confirms and
follows the run; it shows no status and carries no numbers. `results` is
optional and hands over opaque result ids by input alias, for example
`results="revenue=<result id>"`; without it the page uses the report's current
numbers.

## Verified is not on track

Two different things sit side by side on a KPI, and they must not be read
as one:

- the **status** (On track, At risk, Off track, Unknown) is the AUTHOR's
  assessment of the number against a target they chose;
- the **chip** (Verified number, Verified calculation · your data, Not verified, Lapsed) is AGNES's statement
  about where the number comes from. It is Verified number only for a query
  written as a `metric` entry that the metric's approval still covers and
  whose data is fresh enough. An `sql` query is always Not verified; a
  revoked or changed approval, or data older than the approval allows, is
  Lapsed.

Never describe a red or green status as verified, and never write "verified"
yourself in the text around a KPI. The number and its chip always come from
the same result, and both update together when the data refreshes or the
verification expires. A document's own script can draw a badge but cannot
vouch; only the trusted "Check numbers" page does.

Use `metric` entries (a query entry with `metric` naming an approved
metric instead of `sql`) for every number the report's decision rests on.

## What stays plain markup

The cause of a result and the action to take are the author's words and
stay ordinary headings and paragraphs; there is no element for them. There is no tab element.

## `<agnes-filter>` and `<agnes-time-filter>`

Let a reader narrow numbers. `<agnes-filter>` works in two modes:

- `param="name"` drives a reader parameter that the components' SQL entries
  declare in `queries.json` (a value such as an account, a campaign or a
  region, single or several). This is the mode for your own SQL.
- `dimension="name"` works on `metric` entries that opt in with
  `reader_filters`, within what the approved metric and its owner allow.

`<agnes-time-filter>` works on `metric` entries that opt in with
`reader_time_range` and on SQL entries that declare `from` and `to` date
`parameters`. See `artifact-live-data` for declaring parameters.

### A report filtered by account and period

`queries.json` (the CLI file form): one query lists the choices, one is
filtered. `$accounts IS NULL` is true when the reader picked *All*, so the
guard is what makes an empty selection mean every account.

```json
{"schema": 1, "queries": [
  {"name": "accounts",
   "sql": "SELECT DISTINCT account FROM ad_spend ORDER BY account"},
  {"name": "spend_by_campaign",
   "sql": "SELECT account, campaign, SUM(spend) AS spend FROM ad_spend WHERE day BETWEEN $from AND $to AND ($accounts IS NULL OR account IN ($accounts)) GROUP BY account, campaign ORDER BY spend DESC",
   "parameters": [
     {"name": "from", "type": "date", "min": {"days_ago": 730}, "default": {"days_ago": 30}},
     {"name": "to", "type": "date", "min": {"days_ago": 730}, "max": "today", "default": {"days_ago": 1}},
     {"name": "accounts", "type": "string[]", "default": []}]}
]}
```

The page:

```html
<script src="/_static/agnes-components.js"></script>

<agnes-time-filter scope="report" label="Period" presets="7,30,90"></agnes-time-filter>
<agnes-filter scope="report" param="accounts" label="Account"
              options-query="accounts" options-column="account" multiple></agnes-filter>

<agnes-table query="spend_by_campaign" columns="account,campaign,spend"
             labels="Account,Campaign,Spend"></agnes-table>
```

The reader sees a searchable checkbox list of accounts with *Apply* and
*Reset*, and a period picker. Every component on the page whose query
declares `accounts` (or `from` and `to`) follows them, including components
added later, for example in another tab. Use `for="id1,id2"` instead of
`scope="report"` to drive only the listed components.

Rules for `param` filters:

- **Where a list goes in SQL.** A `string[]` or `int[]` placeholder may sit
  only as the whole list of an `IN`: `col IN ($p)` or `col NOT IN ($p)`, and
  as `$p IS NULL` / `$p IS NOT NULL` written out (not `ISNULL`). Anywhere
  else the publish is refused.
- **Empty means All only with the guard.** The reader's *All* sends an empty
  list, and the filter offers *All* only when every `IN ($p)` sits under
  `$p IS NULL OR ...` as above, in the main query's `WHERE` or `HAVING`. Without the guard an empty list matches no
  rows and the filter offers *Default* (the published value) instead. A
  published default that is not among the options is still listed, selected.
- **Lists are sets.** Order and repeats do not matter: `["B", "A", "A"]` is
  `["A", "B"]`.
- **Limits.** At most 100 values in one selection, and the whole selection
  (dates included) at most 4,096 bytes as JSON. Apostrophes are fine
  (`O'Brien`); values must not contain a backslash or a control character. The control disables *Apply* and says
  why before the server would refuse.
- **Options.** `options="a,b,c"` (fixed), or `options-query` plus
  `options-column`, read from the published result of that query (no filtered
  run). The options query may return at most 5,000 rows, otherwise the
  control says "Too many options". Each option must fit the parameter's type:
  an `int[]` option must be a whole number JavaScript can hold exactly (up to
  9,007,199,254,740,991); for larger ids declare the parameter `string[]`
  and cast in SQL. Without `options` or `options-query` the parameter's
  `allowed` list is used. The options list is not a permission: the server
  checks every value the reader sends.
- **One kind per name.** Every component the filter drives must declare the
  parameter with the same type; otherwise the filter is disabled and says
  that its targets disagree. A component added later whose query declares the
  name with another type does not take the report's choice: it says it does
  not support that filter.
- **`multiple`** needs a list parameter. Without `multiple` the filter is a
  single choice (a select, searchable above 6 options); on a list parameter it
  sends a one-value list.
- **`from` and `to`** belong to `<agnes-time-filter>`; `param="from"` is
  refused.
- **Cost and access.** Each new selection is a filtered run with the same
  rules as the time filter: per-reader access in `viewer` mode, the cached
  result serves the same selection again, and runs count against the
  artifact's hourly limit (`artifacts.limits.max_filtered_runs_per_hour`,
  default 60; an admin raises it for a busy report).
- **Signed-in readers only.** Filtered runs need a signed-in reader. On a
  public snapshot (a public link read without signing in) every filter,
  period picker and click-to-filter chart or table is shown turned off with
  "Sign in to filter these numbers", and the published numbers stay. Write
  a public report so it reads well at its published defaults. A page whose
  data access lapsed (disconnected) shows "Reload the page to filter these
  numbers" the same way.
- *Reset* restores the published default of that one parameter; other filters
  and the period stay.

### Click a bar or a row to filter

A bar `<agnes-chart>` or an `<agnes-table>` can set a `param` itself: the
reader clicks a bar or a row and every other component whose query declares
the parameter follows. No `<agnes-filter>` is needed; when one drives the
same parameter on the same components, both show the same choice.

```html
<agnes-chart query="spend_by_account" type="bar" x="account_name" y="spend"
             drill="accounts" drill-column="account_id" drill-clears="campaigns"></agnes-chart>
<agnes-table query="spend_by_campaign" columns="campaign_name,spend"
             drill="campaigns" drill-column="campaign_id"></agnes-table>
<agnes-table query="spend_by_ad_group" columns="ad_group_name,spend"></agnes-table>
```

| Attribute | Meaning |
|---|---|
| `drill` | the SQL reader parameter a click sets (not `from` or `to`); bar charts and tables only |
| `drill-column` | the raw result column the value comes from (default: the chart's `x`, the table's `key`, else its first column); use the id column, not a display name |
| `drill-for` | comma-separated ids of the components to filter; default: every component whose query declares the parameter |
| `drill-clears` | comma-separated parameters reset to their default whenever this one changes (account clears campaign); a loop or a name nothing on the page sets turns the click off |

- A click sets one value (a one-value list for a list parameter); clicking
  the picked value again, or *Reset* in the line above the component,
  returns to the published default. Ctrl or Cmd-click adds or removes a
  value of a list parameter.
- The clicked component never filters itself by its own parameter; it marks
  the picked bars or rows instead.
- A value that is null, outside a target's `allowed` or date bounds, or that
  does not fit the type is not clickable. A chart label that covers rows
  with different `drill-column` values is not clickable either: give each
  bar one id.
- A `<agnes-filter>` on the same parameter must drive the same components or
  none of them; a partial overlap turns the click off with a note.
- Each click is a filtered run for each affected component, against the
  artifact's hourly limit like any filter; clicks are coalesced for a quarter
  of a second, but a run already started still counts. The clicked value
  must keep every affected component under its row cap; one over it shows
  `row_cap_exceeded` in that component.
- Declare the drill parameter `string[]` with `"default": []` and the
  `($p IS NULL OR col IN ($p))` guard: the published default (All) is what
  the publish check runs.
- Like every filter it needs a signed-in reader; on a public snapshot the
  bars and rows are not clickable and the line above says "Sign in to filter
  these numbers by clicking".

Full worked example: `references/report-example.md`.

### Metric filters and the time filter

```html
<agnes-filter for="kpi1,by_region" dimension="region" label="Region"
              options="EMEA,US,APAC"></agnes-filter>
<agnes-filter for="kpi1" dimension="country" label="Country"
              options-query="countries" options-column="country" multiple></agnes-filter>
<agnes-time-filter for="kpi1,trend" label="Period" presets="7,30,90"></agnes-time-filter>
<agnes-kpi id="kpi1" query="mrr_now" value="value"></agnes-kpi>

<!-- one period for the whole report, every tab included -->
<agnes-time-filter scope="report" label="Period" presets="7,28,90"></agnes-time-filter>
```

| Attribute | Meaning |
|---|---|
| `for` | comma-separated element ids of the components to filter |
| `param` | the SQL reader parameter to drive (not `from` or `to`); use `param` or `dimension`, never both |
| `dimension` | the metric dimension name to filter by |
| `label` | text above the control |
| `options` | comma-separated fixed choices |
| `options-query`, `options-column` | choices from another entry's column; at most 5,000 rows for `param` and 200 for `dimension`, otherwise the control says "Too many options" |
| `multiple` | allow several values (a `param` filter needs a `string[]` or `int[]` parameter) |
| `presets` | (time filter) comma-separated day counts, default `7,30,90` |
| `scope="report"` | (without `for`) drive every component on the page whose query takes the parameter (or, for the time filter, a period), including components added later, for example in another tab |

The time filter offers the presets and *Report period* (the published
numbers). It also offers
*Custom range*: From and To (inclusive) date inputs bounded by the queries'
`min` and `max`, applied with *Apply range*, so a reader typing a date runs
nothing until they confirm, and the "Filtered by period" note names the last
day included. "Last N days" means the N whole days before today (UTC), for metric
and SQL entries alike; a custom To is the last day included.

The selection narrows the entry's own constraints, never widens them, and
Reset restores the entry as published. A component shows a pending note
while the filtered run is out, then the numbers, the selection the result
echoes and the chip of that filtered result; "Check numbers" opens exactly
that result. A component whose query does not allow the dimension shows
a reason that says whether the metric owner switched the filter off, the number does not support
that dimension, or the report does not offer it. A KPI whose `target-query` does not allow it
keeps the unfiltered target and says "Target unaffected by filter". The
options entry is a normal entry under the same data identity.
