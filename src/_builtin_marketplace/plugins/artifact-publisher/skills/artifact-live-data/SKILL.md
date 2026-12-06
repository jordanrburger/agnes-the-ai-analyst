---
name: artifact-live-data
description: Attach named live-data queries to an Agnes Artifact so its charts and tables can refresh from the Agnes catalog. Use when the user wants a published artifact to show real numbers that update over time (a dashboard, a report with a live KPI, a per-viewer figure), not a one-off snapshot baked into the HTML, or to fix an existing one whose numbers are stale or wrong, whose dates or periods do not move, or whose query must change.
---

# Live data for Agnes Artifacts

Companion to the `artifact-publisher` skill — read that first for
publishing, versions and sharing. Here: a version can carry named SQL
queries over the Agnes catalog; the document reads their results when it is
opened and can refresh them, instead of numbers baked in at publish time.

## When to use it

Use live data when the numbers must change after publishing — a KPI
dashboard, a report that stays current without a new version every day, a
per-rep sales view. For a one-off chart or a point-in-time analysis,
compute the numbers once and write them into the document. Live data costs
a warehouse query per refresh and only runs catalog SQL.

## Pick a mode first

| | `shared` | `viewer` |
|---|---|---|
| Runs as | one service account the author picks | the signed-in person looking at the page |
| Result | one stored snapshot, the same for every reader | each reader's own result, never shown to anyone else |
| Use for | a dashboard everyone sees the same numbers on | "your own numbers" — each rep sees their region |
| Anonymous public-link readers | only if the author opts in to publishing the stored snapshot (below) | never |

**Recommended: `viewer`.** Use it by default, and for every decision report:
it runs as the reader, so each person sees the numbers their own access
allows and nobody is shown data beyond it. Choose `shared` when every reader
must see the same numbers, and only with a service account the user picked;
never pick one yourself and never run a report under the owner's identity.
The mode starts as `none` — a report published with queries shows nothing
until you set `viewer` (or `shared`) with `artifact_data_settings`.

**`shared`** needs a service account an admin has created and given an
artifact audience (the groups it may serve). `data_mode="shared"` without
`data_identity_user_id` is refused ("shared data needs a backing account").
You cannot list the eligible accounts yourself, and the user rarely knows an
account id, so do not ask for one. Send the user to the Data panel instead
(next section): its *Service account* list shows exactly the accounts this
artifact may use, and marks any that cannot read the tables the queries use.
If the list is empty, an admin has to create or enable one (the *Service accounts*
section of `/admin/users`, then set its *Artifact audience*); an admin can check an account's coverage
with `admin_artifacts_audience`.
The artifact cannot be shared wider than that audience: a setting or
sharing change that would exceed it is refused with `409
audience_exceeded`, never silently narrowed. Where live data decided per person
is on, an admin can instead allow one person the data in **Share** on the
open artifact, in the browser.
A data read can be refused with `audience_exceeded` too: with `reason:
"reader"` only the people behind this call are outside the account's audience
(the caller; through an agent also its owner) and other readers keep the
numbers, so tell the user to ask the artifact's owner; with `reason:
"artifact"`, or no `reason`, the data is stopped for everyone.
The account must also be able to read every table the queries use: switching
to `shared`, or publishing a version of a `shared` artifact whose queries read
a table the account cannot, is refused with `409 identity_cannot_read` naming
the tables. A table that is not in the table catalog is refused the same way,
marked `(not in the table catalog)`, even when the file is synced locally.

**`viewer`** hands each reader's own rows to the document's script, so it
is gated twice:

1. Switching to `viewer` needs an approved live-data author (a member of the
   "Artifact live-data authors" group, which an admin manages; admins always
   qualify) — otherwise `403 viewer_data_author_not_approved`. Viewer data
   is served for a version only while its publisher is approved.
2. After each publish, the version gets an automatic security check (a
   scan plus the instance's model) for ways the rows could leave the page:
   navigation, `window.open`, a link built from the rows, a meta refresh,
   `postMessage`, WebRTC, generated code. Until it passes, the page's data
   is held and the reader sees why. Render rows on the page only — never
   put them in a URL, a link, a popup or a message. Plain static links are
   fine.

**Public snapshot (shared mode only).** Anonymous readers of a public link
normally get no live data. With `artifact_data_settings(id,
public_snapshot_allowed=True)` they receive the stored shared snapshot
(read-only, no refresh) — only while the link is public, has no password,
the instance allows public links, and the service account's audience still
covers the artifact. Turn it on only when the user means to publish those
rows to anyone with the link. Filters, period pickers and click-to-filter
need a signed-in reader: on a public snapshot they show "Sign in to filter
these numbers" and the published numbers stay, so a report meant for public
readers must say what it shows without them.

**BigQuery read as each person.** On an instance where BigQuery tables are
read under each person's own Google account, `shared` cannot read them yet:
the refusal is `passthrough_path_unsupported` with a hint to switch to
per-viewer data. Use `viewer` for those tables; do not offer `shared`.

## Guide the user through the Data panel

The artifact's detail page in Agnes (`/artifacts/<id>`) has a **Data**
section. When the user sets live data up by hand, or asks what it means,
walk them through it in these terms:

| What the user sees | What it means and what to do |
|---|---|
| *No live data* | The document shows only what is written in it. |
| *Same data for everyone* | `shared`. Pick an account in *Service account*, then **Save data settings**. Only accounts an admin enabled for artifacts are listed, with the groups each may serve ("May serve readers in: …"); the artifact must not be shared beyond those groups. An account marked "cannot read …" lacks access to those tables: pick another, or ask an admin to grant it the data package. |
| *Each reader sees their own* | `viewer`. Greyed out with "Only members of the "Artifact live-data authors" group and Admins can choose this" when the user is not approved: an admin adds them to that group. |
| *Open account* (next to the account) | Admin-only link to the account's settings. Authors do not need it. |
| *Refresh at most* | The cadence: readers opening the page more often reuse the last result. |
| *Allow queries on warehouse tables that are queried live* (Advanced) | `remote_allowed`. Needed when a query reads a remote (warehouse) table; each refresh may then run a billed warehouse query. |
| "this artifact's current version publishes no queries" | The settings are saved but there is nothing to run: publish a version with `queries` first. |
| Header "Each reader sees their own · data held" | `viewer` is on and readers' data waits for the version's security check (see Verify below). |
| **Refresh now** | `shared` only: runs the queries immediately instead of waiting for a reader. |

Settings only take effect after **Save data settings**; choosing a radio
button alone changes nothing.

## Bind what you render (Ask Agnes: Pick and Region)

A reader can click an element or drag a box in the companion page ("Ask
Agnes") and send it with a question. The server then resolves the rows
itself — but only if it knows WHICH query fed the element. Nothing in the
DOM says that, so declare it:

```js
document.addEventListener("DOMContentLoaded", () => {   // the helper loads after your HTML
  Agnes.bind(document.getElementById("chart"), "revenue_by_region");   // the query
  Agnes.bind(document.getElementById("card-mrr"), "kpis", "mrr");      // the query AND the row key
});
```

`Agnes.bind(el, name, key?)` sets `data-agnes-query="<name>"` (and
`data-agnes-key="<key>"`). Write the attributes by hand when you render
markup yourself (`<tr data-agnes-key="acme">`, `<div data-agnes-query=
"kpis">`). Bind every chart container, KPI card, table and card that shows
a query's data; bind a row key on anything that shows ONE row (a card, a
table row, an SVG bar's `<g>`). A Chart.js or cartesian ECharts chart also
gets its clicked bar's dataset, label and value without a key; a hand-rolled
SVG chart needs `data-agnes-key` on each bar's group to be that precise.

Say which CELL a number shows, so Pick and a render trace can check it
against the source: `Agnes.bind(el, "revenue_by_region", "DE", {field:
"revenue", key_field: "region", format: "number"})`. `field` is the column,
`key_field` the column the key belongs to (never leave it out when you give
a key over several rows), `format` one of `number`, `percent`, `currency`,
`text`, and `result` the `result_id` of the answer you drew (every
`Agnes.data` and `Agnes.run` answer carries one). `<agnes-kpi>` and
`<agnes-table>` do all of this themselves. `Agnes.trace()` lists what the page
says it shows; only the server's reading of the cell proves it.

## Write the queries

Each query is `{"name", "sql", "description"?, "max_rows"?}`:

- `name` — `^[a-z][a-z0-9_]{0,63}$`; the key the document reads with
  `Agnes.data(name)`.
- `sql` — read-only DuckDB SQL over catalog tables, exactly what `agnes
  query` accepts. Look tables and columns up first (`agnes catalog`,
  `agnes schema <table>`); never guess. Select only the columns the page
  renders.
- `description` — optional, up to 500 characters, shown to whoever
  maintains it.
- `max_rows` — optional, at most 50000. Leave it out and the query may
  return up to the instance's per-query row cap (default 5000), following it
  when an admin raises it; a value you set is still capped by that limit. A
  query whose result would have MORE rows than its cap fails with
  `row_cap_exceeded` and shows nothing, so never use `max_rows` to cut a
  list: write `ORDER BY … LIMIT N` in the SQL (a result of exactly the cap is
  fine).

With shared data, a publish runs each new or changed query once before it
writes anything: one over its cap refuses the publish with `422
row_cap_exceeded` naming the query, and nothing is published. A query the
check could not run (timeout, data source down, no backing account) is
published anyway and listed in the answer's `warnings`; tell the person
and check it with `artifact_data` after a refresh. Each warning is
`{"code": "row_check_unavailable", "query", "reason_code", "reason"}` with
`reason_code` one of `deadline`, `engine_error`, `no_account`,
`not_started`, `byte_limit`, or `not_checked_viewer_mode` (viewer mode: one
warning with `query: null`, nothing runs at publish). A shared-data publish
by an agent, a chat, a restricted or agent token, or anyone who is not a
plain signed-in person publishing as themselves always gets `not_started`
for every new or changed query: run `artifact_refresh(id)` and read
`artifact_data(id)` before you hand out the link. A query counts as changed
when anything but its `description` differs (SQL, parameters, `max_rows`,
metric or certified definition, time range, pin); a publish that changes
only the page runs nothing, and restoring an earlier version is not
checked. When a refresh later finds a query over its cap, the owner gets
one Inbox notice `artifact_row_cap` per artifact, query and version (no
SQL, rows or filter values).

How to send them differs by surface:

- **MCP and REST:** `queries` is the ARRAY:
  `artifact_create(..., queries=[{"name": "revenue_by_region", "sql": "SELECT region, SUM(amount) AS revenue FROM orders GROUP BY region ORDER BY revenue DESC LIMIT 20", "max_rows": 20}])`.
- **CLI:** a file, `--queries queries.json`, containing either the array or
  `{"schema": 1, "queries": [...]}`. `agnes artifact update` always needs the
  page as well (`--html`, `--markdown` or `--parts`), even to change only
  `--queries`; without it the CLI exits 2.

Checked when you publish and again at every refresh:

- `SELECT` only; `ATTACH`, `COPY`, `INSTALL`/`LOAD`, `EXPORT`/`IMPORT
  DATABASE` and file-reading functions (`read_*`, `glob`, `parquet_scan`,
  …) are refused.
- A query on a remote (warehouse) table is refused unless the artifact's
  `remote_allowed` is on — send it in `data_settings` when creating (see the
  publish order below).
- The query never decides who sees what: it runs as the service account
  (`shared`) or the reader (`viewer`), and that identity's catalog access
  and row/column policies filter the result.
- At most 50 queries, 20,000 characters of SQL each. Instance defaults per
  run: 60-second timeout, 5 MB result, 500 refreshes per day, and at least
  60 seconds between refreshes.

### Let readers pick a date range or a value (reader parameters)

A SQL query can declare typed `parameters` and use them as `$name`
placeholders, so a reader picks
the period instead of you precomputing every day. This is how a report with
a custom From/To range (most Tableau dashboards) stays an artifact:

```json
{"name": "gb_by_vertical",
 "sql": "SELECT vertical, SUM(CASE WHEN day BETWEEN $from AND $to THEN gb END) AS gb, SUM(CASE WHEN day BETWEEN date_add($from, INTERVAL '-1 year') AND date_add($to, INTERVAL '-1 year') THEN gb END) AS gb_prior_year FROM deals WHERE day >= date_add($from, INTERVAL '-1 year') AND day <= $to GROUP BY vertical",
 "parameters": [
   {"name": "from", "type": "date", "min": {"days_ago": 1095}, "default": {"days_ago": 30}},
   {"name": "to", "type": "date", "min": {"days_ago": 1095}, "max": "today", "default": {"days_ago": 1}}]}
```

- Parameters use the certified query format: `name` (lowercase snake),
  `type` (`date`, `string`, `int`, `float`, `bool`, or the list types
  `string[]` and `int[]`, see below), `default`, and `min`/`max` or
  `allowed`. A date's `default`, `min` and `max` may be `"today"`,
  `{"days_ago": N}`, `{"months_ago": N}` (first day of the month N months
  back, `0` this month), `{"month_end_ago": N}` (last day of that month) or
  `{"year_start": N}` (1 January N years back), resolved in UTC on every run;
  a negative N looks forward (`{"months_ago": -1}` is next month's first day).
- A `string` or `string[]` parameter may add `"format": "year_month"` when it
  takes a month written `YYYY-MM` (month 01 to 12, such as `2026-01`). The
  default, every `allowed` value and every value a reader sends must match.
  `year_month` is the only format and there are no custom patterns. A
  publish with another name, a format on a non-string parameter, or a default
  or `allowed` value that does not match is refused with `422
  invalid_queries` and the reason in `findings`, such as "parameter 'm'
  format must be one of year_month". A run with `2026-13`, `2026-1` or
  `26-01` is refused with `invalid_parameter_value`.
- A query declares at most 20 parameters by default; an admin can raise
  `artifacts.limits.max_parameters_per_query` up to 100. Over the cap the
  publish is refused with `422 invalid_queries` and the finding "at most N
  parameters are allowed on this instance; an admin can raise
  artifacts.limits.max_parameters_per_query up to 100": merge parameters
  (one list parameter instead of several scalars) or ask an admin; never
  split one filter across several queries to dodge it. The cap applies
  when you publish, so an artifact already published keeps working if it is
  lowered later. It applies to your own SQL; a certified query keeps its
  own cap of 20.
- Every parameter needs a `default`: the published snapshot binds the
  defaults, so `Agnes.data(name)` keeps working without a reader. The result
  at the defaults (an empty list means All) must stay under the row cap,
  because that is what the publish check runs. Every date
  parameter needs a `min`, which bounds how far back a reader can go.
- `from` and `to` go together, both dates, and are the period the time filter
  drives; `to` is the last day included, so write `day BETWEEN $from AND $to`.
  Agnes refuses a `from` after `to`.
- A placeholder stands only for a value: a comparison operand, an `IN` list
  item, a `BETWEEN` bound or a scalar function argument (a list placeholder
  has its own two positions, below). `$from - INTERVAL 1
  YEAR` is refused; write `date_add($from, INTERVAL '-1 year')`, which is also
  how you express year over year. SQL comments are not allowed in a query with
  parameters.
- A reader's values arrive typed and are bound as literals (never as text in
  the SQL); a malformed, out-of-range or unknown value is refused with `422`.
- Each new choice is a filtered run: in `viewer` mode it runs as the reader,
  so their access still applies; in `shared` mode as the data identity. Runs
  are cached per range for the artifact's refresh interval (in `shared` mode
  one reader's run serves the next) and count against
  `artifacts.limits.max_filtered_runs_per_hour` (default 60 per artifact),
  the per-identity hourly limit and the daily refresh cap. A report-wide range
  over N queries costs N runs per new range; ask an admin to raise the limit
  for a busy report.
- The numbers are your own SQL, so they are labelled unverified.

#### Several values: list parameters

A reader picking several accounts, campaigns or regions sends a list.
Declare the parameter as `string[]` or `int[]` and put it where SQL takes a
list of values:

```json
{"name": "spend_by_campaign",
 "sql": "SELECT account, campaign, SUM(spend) AS spend FROM ad_spend WHERE day BETWEEN $from AND $to AND ($accounts IS NULL OR account IN ($accounts)) GROUP BY account, campaign",
 "parameters": [
   {"name": "from", "type": "date", "min": {"days_ago": 730}, "default": {"days_ago": 30}},
   {"name": "to", "type": "date", "min": {"days_ago": 730}, "max": "today", "default": {"days_ago": 1}},
   {"name": "accounts", "type": "string[]", "default": []}]}
```

- **Never a comma-separated string.** Do not pass several values as one
  string and split it in SQL (`SPLIT`, `string_split`): declare a
  `string[]` parameter and use `col IN ($p)`.
- **Two positions only.** `col IN ($p)` / `col NOT IN ($p)`, with `$p` the
  whole list, and `$p IS NULL` / `$p IS NOT NULL` written out (`ISNULL` and
  `NOTNULL` are refused). Anywhere else (`=`, `BETWEEN`, a function argument,
  `IN ($p, 'x')`, the select list) the publish is refused. Each value is
  bound as a literal; a text with an apostrophe, such as `O'Brien`, is bound
  as `CONCAT('O', CHR(39), 'Brien')`, so the same SQL also runs on a BigQuery
  table.
- **Empty means All only with the guard.** An empty list makes `$p IS NULL`
  true, so `($p IS NULL OR col IN ($p))` returns every row when the reader
  picked nothing. Without the guard an empty list matches no rows. The
  report filter offers *All* only when the guard sits in the main query's
  `WHERE` or `HAVING` (not in a CTE, a subquery or a `UNION` branch), joined
  to the rest by `AND` only, and every other use of `$p` is inside the other
  side of that `OR`.
- **Lists are sets.** Agnes removes repeats and sorts the values, so order
  never matters, in the page, the CLI and MCP alike.
- **Limits.** At most 100 values in a list, each string up to 1,000
  characters; the whole `params` object at most 4,096 bytes as JSON. A
  string value (in a list or not) must not contain a backslash or a control
  character. `allowed` applies to each value, the `default` may be `[]`, and
  `min`/`max` are refused on a list.
- **`int[]` and large ids.** A page holds whole numbers exactly only up to
  9,007,199,254,740,991. Declare ids above that as `string[]` and cast in
  SQL (`CAST(id AS VARCHAR) IN ($ids)`).
- **Same rules as the date filter.** Per-reader access, the cache and the
  hourly limit `artifacts.limits.max_filtered_runs_per_hour` apply to every
  new selection.

In the page, `<agnes-filter param="accounts" ...>` builds the control (see
the components reference); from script, `Agnes.run("spend_by_campaign",
{params: {accounts: ["A", "B"]}})`. From the CLI repeat the flag,
`agnes artifact query ID spend_by_campaign --param accounts=A --param
accounts=B`, and send an empty list with `--param accounts=list:`.

In the document, `Agnes.run(name, {params: {from: "2026-01-01", to:
"2026-03-31"}})` resolves with the rows for that range, and
`<agnes-time-filter scope="report">` (see the components reference) drives
every panel whose query declares `from` and `to`. `artifact_data` lists each
query's `parameters` with the bounds and defaults resolved for today.

Use an artifact for a read-only report whose readers pick values the author
declared; build a hosted data app instead when readers need free-form input,
write-back or logic the SQL cannot express.

## Publish order

**Local catalog tables:**

1. `artifact_create(..., queries=[...])` (or `update` with `queries`).
2. `artifact_data_settings(id, data_mode="shared", data_identity_user_id="<service account id>",
   refresh_min_interval_s=3600)` — or `data_mode="viewer"`.
   CLI: `agnes artifact data-settings ID --mode shared --identity SA_ID --cadence 3600`.
   For `shared` without an account id from the user, stop here and send
   them to the Data panel to pick the account and save.

In `viewer` mode nothing runs until a reader opens the report: the helper
asks for each query, and a query that has not run for that reader yet runs
then. Until the version's security check finishes the data is held, and the
page loads it by itself once the hold lifts. In `shared` mode the first run
is queued automatically when queries and settings are valid. A new version
whose queries are unchanged keeps its numbers; changed queries run again on
the next read (viewer) or are queued on publish (shared).

**Remote (warehouse) tables** — creation validates with remote access off
unless you send it on, so ask the user first: every refresh may run a billed
warehouse query. Then one call:

`artifact_create(..., queries=[...], data_settings={"data_mode": "viewer", "remote_allowed": true})`
(CLI: `agnes artifact create ... --queries q.json --mode viewer --remote`).

`data_settings` goes through the same gate as `artifact_data_settings`
(`viewer` needs an approved live-data author; `shared` needs
`data_identity_user_id` and an account whose audience covers the artifact) and
a refusal publishes nothing. Without `data_settings` (or with `{}`) a remote
query is still refused. For an artifact that already exists, use
`artifact_data_settings(id, remote_allowed=True, data_mode=...)` and then publish
a new version with the queries.

**Every later version keeps the queries** unless told otherwise: published
without `queries` (or with `null`), it carries the base version's bundle
forward unchanged. Send `queries` only to change it — a list replaces the
bundle, `queries=[]` removes the live data. Keep your query file anyway; an
Editor can also read each query's `name`, `sql`, `description` and
`max_rows` back from `artifact_data(id)`.

**Certified query entries** (`{"name", "certified_query", "params"}`) follow the
newest certified version of their query. A `date` param takes the same relative
forms, stored as written and resolved at every run, so a dashboard that should
move with the day never needs a fixed date: `"as_of": "today"`, or
`"date_from": {"months_ago": 12}, "date_to": {"months_ago": 0}` for the last 12
closed months. When a new UTC day changes the resolved dates, the old numbers
are hidden and the entry is refreshed on open. Only when the person asks to keep the
version certified now, lock it: `artifact_data_settings(id,
certified_locks={"name": true})` (CLI `--lock name`), or `"lock": true` on the
entry when publishing. Once a newer version exists the numbers stay but are
`unverified` (`locked_to_earlier_definition`). `false` unlocks; there is no way
back to the earlier version, so ask first. When no row of a reader's answer
had a column the query reads from an MCP input, the numbers stay but are
`unverified` (`input_column_missing`), and `verification.missing_columns`
(`{input: [columns]}`) names them. A lock is not `artifact_lock`, which
locks the look.

## Read and refresh from the document

The reader host appends a helper script and a short-lived, artifact-bound
data token to the page; the document does not authenticate itself. The
helper defines one global, `Agnes`, and runs AFTER your own inline scripts
— the reader host appends it after your HTML, so at the top level of your
script `window.Agnes` does not exist yet and a call there fails with
`ReferenceError: Agnes is not defined`. Touch `Agnes` only from a
`DOMContentLoaded` handler registered at the top level of your script (never
one added inside another handler; it would not fire), or from a listener for
the `agnes:data` event, which the helper dispatches on `document` once its
data manifest has loaded.

The helper renews its token (valid 15 minutes) before it expires, so a page
left open keeps working, and it retries a renewal that fails for a
transient reason. It disconnects only when renewal is definitively refused
(access revoked, the artifact trashed or its link changed) or the token's
deadline passes: from then on `Agnes.data` and `Agnes.refresh` reject at
once, `freshness()` reports `can_refresh: false, disconnected: true`, and
the reader chrome asks the reader to reload the page. You write no code for
this beyond keeping the last good data on a failed read and disabling your
Refresh control on `can_refresh`.

```js
// Everything below runs inside a DOMContentLoaded handler: the helper is
// appended after your HTML, so window.Agnes does not exist at the top level.
document.addEventListener("DOMContentLoaded", async () => {
  if (!window.Agnes) return;   // no helper: a local preview, or no live data here

  // Read only on load. One query's result: { columns, rows, row_count,
  // refreshed_at, stale_seconds, truncated, generation, last_error }. A
  // successful call does NOT mean the query succeeded: check last_error and
  // whether rows is present (see below). last_error is one plain sentence
  // written for readers; show it as it is. In viewer mode a reader's first
  // read runs the queries for them first.
  const rev = await Agnes.data("revenue_by_region");

  // Freshness for the "Data as of" line and the Refresh button:
  // { refreshed_at, stale_seconds, oldest_refreshed_at, mode, can_refresh,
  //   next_allowed_at, last_error, truncated, missing_columns, held,
  //   disconnected, queries, oldest_as_of, as_of_due, failed_updates,
  //   not_computed, withheld }
  // With several queries `refreshed_at` is the newest and `stale_seconds` the
  // stalest; pair the age with `oldest_refreshed_at`, never with `refreshed_at`.
  // Per-reader (viewer) reports: `oldest_as_of` is when the oldest numbers
  // shown were fetched, `as_of_due` is true once they are older than one
  // cadence or from an earlier UTC day, `failed_updates` names queries that
  // still show their last good numbers after a failed update, `not_computed`
  // and `withheld` name queries with no numbers yet or none shown. Each entry
  // of `queries` may carry `as_of` and `attempt` ({at, state, reason}, set when
  // the latest update failed and the earlier numbers are still shown).
  const f = Agnes.freshness();

  // Register a render function: called once the data manifest has loaded, after
  // every refresh (including one whose job finishes later), and after every poll.
  Agnes.onData(renderDashboard);

  // Optional: pick up refreshes triggered elsewhere (another reader, an Editor)
  // every N seconds — never faster than the author's cadence; pauses in
  // background tabs. Not needed for this page's own refreshes. Agnes.live(0) stops it.
  Agnes.live(300);

  // Wire the Refresh button — do NOT call Agnes.refresh() on load. Every
  // refresh re-runs the queries against the warehouse and counts against the
  // author's daily refresh cap, so only a reader's explicit click should
  // trigger one.
  document.getElementById("refresh-btn")?.addEventListener("click", async () => {
    // Resolves with { status: "done" | "failed" | "pending" | "not_refreshed"
    // | "unknown", error, ... }; rejects on a network or HTTP failure.
    const result = await Agnes.refresh();
  });
});

// Alternatively, react to the helper's own signal that the data is ready:
document.addEventListener("agnes:data", (event) => {
  // event.detail is Agnes.freshness() at that moment.
});
```

Several panels reading at once is fine: concurrent refreshes share one
request, so the query bundle runs once.

### The recommended pattern: one render function for the whole page

```js
// Draw every panel from one function. onData calls it after the first load
// and after every refresh; the fallback timer draws anyway if the first load
// fails, so each panel can say what went wrong.
function startLive(render) {
  let fired = false, busy = false, again = false;
  const draw = async () => {
    if (busy) { again = true; return; }
    busy = true;
    try { await render(); } finally { busy = false; }
    if (again) { again = false; draw(); }
  };
  Agnes.onData(() => { fired = true; draw(); });
  setTimeout(() => { if (!fired) draw(); }, 4000);
}

const drawn = {};
function note(selector, text) {
  // A small status line under each panel (your own element).
  document.querySelector(selector + "-note").textContent = text;
}
async function renderDashboard() {
  const f = Agnes.freshness();
  document.querySelector("#freshness").textContent = f.refreshed_at
    ? `Data as of ${new Date(f.refreshed_at).toLocaleString()}`
    : "No data yet";
  const refreshBtn = document.querySelector("#refresh-btn");
  const nextAt = !f.can_refresh && f.next_allowed_at
    ? new Date(f.next_allowed_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : "";
  refreshBtn.disabled = !f.can_refresh;
  refreshBtn.title = nextAt ? `Next refresh available at ${nextAt}` : "";
  document.querySelector("#refresh-hint").textContent = nextAt ? `Next refresh available at ${nextAt}` : "";
  for (const [name, selector] of [["revenue_by_region", "#revenue"], ["orders_by_week", "#orders"]]) {
    let result;
    try {
      result = await Agnes.data(name);
    } catch (err) {
      // Over its row cap: no rows exist to show, say why.
      if (err.code === "row_cap_exceeded") {
        document.querySelector(selector).textContent = err.message;
        drawn[name] = false;
        continue;
      }
      // Network, held viewer data, disconnected: keep the last good panel.
      if (!drawn[name]) document.querySelector(selector).textContent = "Live data could not be loaded.";
      continue;
    }
    const hasRows = Array.isArray(result.rows);
    if (!hasRows || !result.refreshed_at) {
      // No usable result (never refreshed, unavailable, or withheld): say so,
      // never draw it as an empty chart.
      if (!drawn[name]) document.querySelector(selector).textContent = result.last_error
        ? `Data unavailable: ${result.last_error}` : "No data yet.";
      continue;
    }
    drawPanel(selector, result.columns, result.rows);   // your chart/table code
    drawn[name] = true;
    const stamp = new Date(result.refreshed_at).toLocaleString();
    note(selector, result.last_error
      ? `Showing data from ${stamp}. Last refresh failed: ${result.last_error}`
      : "");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  if (!window.Agnes) {
    // No helper: a local preview, or an anonymous reader without a public snapshot.
    document.querySelectorAll("[data-live-loading]").forEach((el) => {
      el.textContent = "Live data is not available here.";
    });
    return;
  }
  const button = document.querySelector("#refresh-btn");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const r = await Agnes.refresh();
      if (r.status === "failed") document.querySelector("#freshness").textContent = `Refresh failed: ${r.error || "see the panels"}`;
      if (r.status === "pending") document.querySelector("#freshness").textContent = "Refreshing…";
    } catch (err) {
      document.querySelector("#freshness").textContent = "Refresh failed; showing the previous data.";
    } finally {
      button.disabled = !Agnes.freshness().can_refresh;
    }
  });
  startLive(renderDashboard);
});
```

- Register through `startLive` / `Agnes.onData` and do not also call the
  render function yourself right away.
- Put `data-live-loading` on each "Loading…" placeholder (not on a panel
  holding static content) so only those get the fallback message.
- Always show a "Data as of …" line and a Refresh control disabled while
  `can_refresh` is false, with a visible line next to it (`#refresh-hint`
  in the example; the page needs that element) saying when the next
  refresh is available (`next_allowed_at`, in the reader's local time):
  a greyed-out button with no reason reads as broken. The helper re-reads
  the manifest when `next_allowed_at` passes and calls `onData` again, so
  the control re-enables on its own. To pick up refreshes made by others,
  use `Agnes.live()`, not your own `setInterval`.
- On re-render, update the chart in place (Chart.js: `chart.data = …;
  chart.update()`) rather than recreating it. Chart and table recipes:
  the `artifact-publisher` skill's `references/visualizations.md`.

### Failures and the row cap

- **An answer is not a success.** `Agnes.data` can resolve with a
  `last_error`, with no `rows`, or with no `refreshed_at`. Check all three
  before drawing. Never render a missing or withheld
  result as an empty chart; show carried-forward rows as stale, with their
  original `refreshed_at`.
- `Agnes.data` rejects on a network failure, held viewer data, or a
  disconnected page. Keep the last good panel.
- **Live data is the whole result or an error, never part of it.** A query
  whose result would have more rows than its row cap (the instance's
  per-query limit, 5000 by default, or its own lower `max_rows`) rejects
  `Agnes.data(name)` with `error.code === "row_cap_exceeded"` and the
  reason in `error.message` ("query 'orders' returns more than 5000 rows;
  live data is never shown in part"). Nothing of it is shown, its earlier
  rows are dropped, and the other queries keep working. `result_too_large`
  (413) is the same failure when the byte limit (5 MiB per result by
  default) cut the rows first. A filtered or parameter run reports either
  code differently: its run answers HTTP 200 with `"status": "failed"` and
  `"error_code": "row_cap_exceeded"` or `"result_too_large"`, and
  `Agnes.run` rejects with that code. Show the message
  in that panel. To fix the query: aggregate in SQL (`GROUP BY`, `SUM`),
  add a reader filter (a date parameter), write a top-N list as
  `ORDER BY … LIMIT N` (exactly N rows is fine), or build a hosted data App
  when the reader needs every row. An admin can raise the per-query limit up
  to 50 000. `truncated` is always `false` now; do not branch on it.
- `Agnes.refresh()` rejects on a network or HTTP failure and otherwise
  resolves with `status`: `done`, `failed` (the previous snapshot stays;
  per-query `last_error` says why), `not_refreshed` (inside the cadence),
  `pending` or `unknown`. For `pending` the helper keeps following the job
  and calls your `onData` function when the new snapshot lands.
- What Agnes shows on its own: the status bar shows held viewer data and a
  disconnected page (with the reload prompt); the reader menu — only when
  the artifact's `reader_menu` is on — shows the last refresh and errors,
  a query over its row cap included. Show errors from your own Refresh control and panels rather
  than relying on the menu.

## Verify before handing out the link

- **Shared mode:** `artifact_refresh(id)` (or `agnes artifact data ID
  --refresh`), wait, then `artifact_data(id)` until every query has a
  snapshot. Check `last_error` and `error_code` (`row_cap_exceeded`: the
  query returns more rows than its cap and shows none); `last_error` is the
  readers' sentence, so run a failing query with `agnes query` to see the
  source's own message. Inside the cadence the
  refresh answers `429 refresh_too_soon` with `next_allowed_at`.
- **Viewer mode:** `artifact_data` shows no rows (they belong to each
  reader). Check `artifact_code_review(id)`: `data_released: true` means
  readers get data. By `state`: `pending` — wait; `flagged` — read
  `findings`, fix the page and publish a new version; `needs_admin` — ask an
  admin to review it; `error` or stuck — `artifact_code_review(id,
  rerun=True)` (subject to a cooldown). `author.approved: false` means
  the version's publisher is not an approved live-data author — ask an
  admin to add them (membership is checked live; no new version needed).
  Nothing ran at publish, so nobody checked the row cap: open the link as a
  signed-in reader at the published defaults and confirm the panels load, or
  count the rows with `agnes query` first.
- Both: `artifact_data_status(id)` (`agnes artifact data-status ID`)
  says per query whether it loaded (`state`: `ready`, `withheld`,
  `failed`, `refused`, `not_run`) and how long it took:
  `result_duration_ms` for the run behind the numbers shown,
  `last_attempt_duration_ms` and `last_attempt_status` for the latest
  attempt, failed ones included. It never runs a query. `scope: none`
  with `reason: not_observable_to_this_credential` means the numbers
  are per reader and only that person's own browser sees them;
  `reason: never_run` means nothing ran yet; `no_kept_result` means none
  of your own results is kept (nothing ran, or it expired).
- Both: open the page and check the console for CSP errors.

### Check that the numbers agree

A query that runs without an error can still show a wrong number. Readers
lose trust in the whole page the moment two panels disagree, so check the
figures themselves before you hand out the link, on every version you
publish:

- **One figure, one result.** Derive a total and its breakdown, or a number
  shown in two places, from the same query result where you can. Otherwise
  run both queries and compare them, then check the values the rendered page
  shows, after rounding and any list cut-off.
- **Compute every claim the text makes.** "The list sums to the change
  above", "the segments add up to the total", "matches last week's report":
  run the arithmetic on the real rows. On a live page, render such a
  sentence from the data it describes, or leave it out; a hard-coded claim
  goes false at the next refresh.
- **One definition of each period.** Panels presented together share the
  same start, end and data cutoff. Decide whether "last week" is the
  previous calendar week or the last seven days, and say which. Compute a
  relative period in SQL from today (`current_date - INTERVAL 7 DAY`), not
  from dates typed into the query; keep fixed dates only when the user asked
  for that historical period.
- **The same population.** A total and its breakdown include and exclude
  the same things (new customers, churned ones, internal accounts,
  currencies).
- **The defined source.** Take a business figure (revenue, ARR, churn,
  pipeline) from where the organisation defines it: its semantic layer or
  metric (`get_semantic_context`, `metric_get`) or the system its glossary
  names. When they conflict or leave the source unclear, ask the user
  before choosing a table that only resembles it.
- **Viewer mode.** You cannot see the readers' rows, so run the same SQL
  with the same parameters through `agnes query` (or the `query` tool) under
  your own access and do these checks on that result. A query `over:
  "fetches"` reads tables that exist only inside the artifact, so for it call
  the same MCP tool yourself with the fetch's arguments, follow every page
  the fetch follows, and check the figures on all the rows together, not on
  one page. Either way
  it checks your rows only: tell the user a reader's may differ, and never
  put your validation totals into the page.

Fix an unexplained difference before you publish. Only a difference that
is intended may stay, labelled next to the number with what each side
counts, and with no sentence saying the two reconcile. Report the checks you
ran and their results ("the box and the list both give +12,400"), not only
that the page loads.

## Live data from MCP tools (fetches)

Only when the `artifact_mcp_live_data` switch is on. A report can take its
rows from a tool of a connected MCP source (Linear issues, GitHub pull
requests, …) instead of the catalog: Agnes calls the tool **as each reader,
with that reader's own sign-in**, turns the answer into a typed table (a
*fetch*), and a SQL query marked `"over": "fetches"` reads those tables.

**When to use it.** The numbers live in a tool the reader is signed in to,
change during the day, and should respect what each reader may see there
("my team's open issues by status", "PRs merged this month by author").
Not for numbers already in the catalog (use a catalog query), not for a
team-wide shared figure (fetches never run in `shared` mode), not for
anonymous public links (they get no data), not for writing anything back.

**What must already be true** (otherwise publishing is refused with the
code in brackets — tell the user who has to act):

- the data mode is not `shared` (`409 fetch_needs_viewer_mode`); a new
  artifact starts at `none`, and you set `viewer` after creating it (see the
  publish order below);
- an admin listed the tool as `"<source>/<tool>"` in
  `artifacts.mcp_fetch_tools` (`fetch_tool_not_allowed`);
- the tool is an enabled, read-only passthrough tool
  (`fetch_tool_unavailable`, `fetch_tool_mutating`) of a source where each
  person signs in with their own account (`fetch_source_not_per_user`);
- the resolved arguments match the tool's input schema
  (`fetch_arguments_invalid`).

### 1. Look at a real answer first

Call the tool yourself once, with the arguments the report will use and a
small page size, and read the JSON it returns. Never guess the shape. From
that answer pick:

- `rows_path` — the dotted path to the LIST of rows (`issues` in Linear's
  `{"issues": [...], "hasNextPage": true, "cursor": "…"}`, `items` in
  GitHub's `{"total_count": …, "incomplete_results": false, "items":
  [...]}`). Required; it must point at a list, unless `key_column` is set.
- `key_column` — only when the tool answers one entry per name instead of a
  list, such as months in `{"series": {"total": {"2026-09": {...},
  "2026-10": {...}}}}`. Set `rows_path` to that object (`series.total`) and
  `key_column` to a new column name (`month`): each entry becomes one row,
  the entry key lands in that `VARCHAR` column, first in the table, and
  column paths are read inside the entry value. It must not repeat a
  declared column name; `dedupe_on` may name it. A list at `rows_path` then
  fails `fetch_not_tabular`.
- `missing_rows_are_empty: true` — only when the tool leaves the list out
  (or sends null) on an empty answer, as GitHub search does with `items`;
  then no match is zero rows instead of `fetch_not_tabular`. With it on, a
  renamed list key also reads as zero rows, so leave it out for tools that
  always send the list.
- `columns` — only what the page shows: `{name, path, type, required?}`
  where `path` is a dotted path inside one row (`user.login`; a key with an
  inner space works too, `movements.Net New.accounts`) and `type` is
  `VARCHAR`, `BIGINT`, `DOUBLE`, `DECIMAL(p,s)`, `BOOLEAN`, `DATE`,
  `TIMESTAMP` or `JSON`; use `DECIMAL` for money.
  Mark `required: true` on the key you group or dedupe by: if the tool
  changes its answer and the field disappears, the fetch fails
  (`fetch_shape_changed`) instead of silently counting NULLs. A missing
  optional field is NULL; a value that does not convert fails the fetch.
- the paging fields the answer carries (next step).

`source` is the MCP source's name in Agnes and `tool` the upstream tool's
own name (`list_issues`), not the prefixed name you call it by in chat
(`linear_list_issues`).

### 2. Paging and dates

- **Cursor paging** — `"paging": {"cursor_arg": "cursor",
  "next_cursor_path": "cursor", "has_more_path": "hasNextPage"}`. Agnes
  sets `cursor_arg` itself on each next page; leave it out of `arguments`.
- **Page paging** — `"paging": {"page_arg": "page", "per_page_arg":
  "perPage", "start": 1}` with `perPage` set in `arguments`; paging stops
  on a short or empty page. Leave `page` out of `arguments`. When the
  answer carries the total row count (GitHub search: `total_count`), add
  `"total_path": "total_count"` and Agnes asks for the later pages in
  parallel; the numbers come back faster and stay the same.
- `max_pages` is required with paging (instance default cap 10). Hitting it
  keeps the rows but marks the numbers incomplete, so size the page and the
  filter to fit: prefer a narrower query (open issues, one repository, last
  30 days) over more pages.
- `incomplete_path` names a true/false flag the tool sets when its own
  answer is incomplete (GitHub search: `incomplete_results`).
- `dedupe_on` names a column whose repeats are dropped; use the item id.
  Paging is not a snapshot: it removes repeats, it cannot recover a missed
  item.
- **Dates** — never write a fixed date. `{"$relative_date": {"days_ago":
  30}}` becomes `2026-10-12` on the run date (UTC); add `"format":
  "datetime"` for `2026-10-12T00:00:00Z`; `{"$relative_date": "today"}`.
  To build a string, `{"$concat": ["merged:>=", {"$relative_date":
  {"days_ago": 30}}]}`. These are the only `$` markers; there are no
  reader parameters on fetches.

### 3. The bundle

A bundle with fetches is the object form of `queries.json`, sent whole as
`queries` (MCP, REST) or as the `--queries` file (CLI):

```json
{"schema": 1,
 "fetches": [
  {"name": "issues", "source": "linear", "tool": "list_issues",
   "arguments": {"limit": 100, "createdAt": {"$relative_date": {"days_ago": 30}},
                 "fields": ["id", "title", "statusType", "createdAt"]},
   "rows_path": "issues",
   "columns": [{"name": "id", "path": "id", "type": "VARCHAR", "required": true},
               {"name": "status_type", "path": "statusType", "type": "VARCHAR"},
               {"name": "created_at", "path": "createdAt", "type": "TIMESTAMP"}],
   "paging": {"cursor_arg": "cursor", "next_cursor_path": "cursor", "has_more_path": "hasNextPage"},
   "max_pages": 5, "dedupe_on": "id"},
  {"name": "merged_prs", "source": "github", "tool": "search_pull_requests",
   "arguments": {"perPage": 100,
                 "query": {"$concat": ["repo:example-org/example-repo is:pr is:merged merged:>=",
                                       {"$relative_date": {"days_ago": 30}}]}},
   "rows_path": "items",
   "columns": [{"name": "number", "path": "number", "type": "BIGINT", "required": true},
               {"name": "author", "path": "user.login", "type": "VARCHAR"}],
   "paging": {"page_arg": "page", "per_page_arg": "perPage", "start": 1, "total_path": "total_count"},
   "max_pages": 10, "incomplete_path": "incomplete_results", "missing_rows_are_empty": true,
   "dedupe_on": "number"}],
 "queries": [
  {"name": "issues_by_status", "over": "fetches",
   "sql": "SELECT status_type, count(*) AS issues FROM issues GROUP BY status_type ORDER BY issues DESC"},
  {"name": "merged_by_author", "over": "fetches",
   "sql": "SELECT author, count(*) AS merged FROM merged_prs GROUP BY author ORDER BY merged DESC"}]}
```

- Fetch and query names share one namespace; a query over fetches reads
  only this artifact's fetch names (no catalog table, no `read_*()`), and a
  bundle with fetches needs at least one query over them.
- Query results, not fetched rows, are what the page reads with
  `Agnes.data(name)`. Aggregate in SQL: the page should not need the raw
  items.
- Limits (instance defaults): 10 fetches per report, 10 pages per fetch,
  10,000 rows per fetch, 5 MB per fetch, 20 MB per reader's refresh, and
  20,000 tool calls per report per day for all readers together (every
  page is a call, and a failed page still counts). With many readers, keep
  the refresh cadence long (`refresh_min_interval_s` of an hour or more).

Publish order: `artifact_create(..., queries=<the object above>)`, then
`artifact_data_settings(id, data_mode="viewer")` (never `shared`). Viewer
mode needs an approved live-data author, as above.

### 4. Read completeness in the page

Each query over fetches answers with extra fields beside `rows`:
`complete` (false when a fetch hit its page cap or the tool said its answer
was incomplete), `stale` (an earlier result is shown after a passing
failure, with its original `refreshed_at`), `run_date` (the UTC date the
`$relative_date` values were resolved for) and `refusal` (`{kind, source,
source_id?, connect_url?}`) when the numbers are not shown.
`Agnes.freshness()` sums them up as `incomplete`, `stale` and `refusals`, and
lists certified-query input columns no row had as `missing_columns`
(`[{query, column: "<input>.<column>"}]`).
The reader status bar, which Agnes always shows whatever the `reader_menu`
setting, already says `Connect <source> to see these numbers.` (with a
`Connect <source>` link Agnes builds), `No access to <source> for these
numbers.`, `Daily limit reached for these numbers.`, `Numbers may be
incomplete.` and `<query>: input column <input>.<column> is missing in every
row, so this number is not verified.`; say the same next to the panel it concerns.

A run over fetches can take tens of seconds. The status bar already shows
`Fetching numbers from <sources>: N of M sources done, P pages received`
and then `Computing numbers…`; inside the panel, show the same progress
instead of a bare "Loading…". `Agnes.onProgress(fn)` (or the
`agnes:data-progress` document event, `event.detail`) hands you
`{state: "running", phase: "fetching" | "computing", fetches: [{name,
source, pages_received, pages_expected, state}]}` about once a second while
the refresh waits, and `{state: "idle"}` once it has settled:

```js
document.addEventListener("agnes:data-progress", (event) => {
  const p = event.detail;
  const el = document.querySelector("#issues-loading");
  if (p.state !== "running") return;
  if (p.phase === "computing") { el.textContent = "Computing numbers…"; return; }
  const pages = p.fetches.reduce((n, f) => n + f.pages_received, 0);
  el.textContent = `Fetching numbers: ${pages} pages received`;
});
```

Then the completeness note:

```js
function fetchNote(result) {
  if (result.refusal && result.refusal.kind === "needs_connection")
    return `Connect ${result.refusal.source} to see these numbers.`;
  if (result.refusal && result.refusal.kind === "budget_exhausted")
    return "Daily limit reached for these numbers.";
  if (result.refusal) return `No access to ${result.refusal.source} for these numbers.`;
  if (result.last_error) return result.stale
    ? `Showing earlier numbers. Last refresh failed: ${result.last_error}`
    : `Data unavailable: ${result.last_error}`;
  if (result.complete === false) return "Numbers may be incomplete.";
  return "";
}

document.addEventListener("DOMContentLoaded", () => {
  if (!window.Agnes) return;
  Agnes.onData(async () => {
    const result = await Agnes.data("issues_by_status");
    document.querySelector("#issues-note").textContent = fetchNote(result);
    const withheld = result.refusal && result.refusal.kind !== "budget_exhausted";
    if (withheld || !Array.isArray(result.rows) || !result.refreshed_at) {
      clearPanel("#issues");   // never leave an earlier figure under "No access"
    } else {
      drawPanel("#issues", result.columns, result.rows);
    }
  });
});
```

- Never draw a refused result as zero, and never leave the panel's earlier
  figure on screen under it: `needs_connection`, `forbidden` and
  `unavailable` carry no rows, so clear the panel; `budget_exhausted` keeps
  the last numbers, marked stale. Check `last_error` before `complete`: a
  failed run is not an incomplete one. Say in words what to connect; the
  status bar carries the Connect link. Do not turn `connect_url` into a link
  on the page: a link built from live data is what the version's security
  check flags.
- Signing in to the source again computes a reader's numbers afresh; an
  automatic token refresh keeps the cached ones.
- Do not label incomplete numbers as totals ("at least 250 open issues").

### 5. Verify

`artifact_data(id)` lists the `fetches` Agnes stored (name, source, tool,
rows_path, columns, paging, max_pages, missing_rows_are_empty, key_column); the Data panel shows the same.
Then open the report yourself as a signed-in reader: you need your own
connection to each source. Check the panels, the note under each, and
`Agnes.freshness().refusals` in the console. If a fetch fails, its query's
`last_error` names the fetch and the cause: `fetch_not_tabular` (wrong
`rows_path`), `fetch_shape_changed` (a required field is missing),
`fetch_type_error` (a column's `type` does not fit), `fetch_paging_loop`,
`fetch_too_large` / `response_too_large` / `run_too_large` (narrow the
arguments). Changing a fetch is a new version and resets the security
check.
