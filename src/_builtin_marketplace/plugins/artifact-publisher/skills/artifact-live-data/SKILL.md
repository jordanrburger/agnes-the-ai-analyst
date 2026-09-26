---
name: artifact-live-data
description: Attach named live-data queries to an Agnes Artifact so its charts and tables can refresh from the Agnes catalog. Use when the user wants a published artifact to show real numbers that update over time (a dashboard, a report with a live KPI, a per-viewer figure), not a one-off snapshot baked into the HTML.
---

# Live data for Agnes Artifacts

Companion to the `artifact-publisher` skill — read that one first for how to
publish, version and share an artifact at all. This skill covers the one
addition wave 2 makes: a version can carry named SQL queries whose results the
document reads and refreshes at read time, instead of numbers baked into the
HTML at publish time.

Design: `docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md` §2.

## When to reach for this

Use live data when the artifact should show numbers that change after
publish — a KPI dashboard, a report that should stay current without a new
version every day, a per-rep sales view. Do **not** use it for a one-off
chart or a point-in-time analysis: just compute the numbers once and write
them into the HTML/Markdown as usual (see `artifact-publisher`). Live data
adds a real cost (a warehouse query on every refresh) and a real limit
(catalog SQL only, no arbitrary computation) — only reach for it when the
document's whole point is that the numbers move.

## Two modes — pick one before writing SQL

| | `shared` | `viewer` |
|---|---|---|
| Runs as | one service account, chosen by the author | the signed-in person looking at the page |
| Result | one snapshot, same for every reader | one result per viewer, never shown to anyone else |
| Storage | stored server-side, served on every load | cached per-viewer for the cadence window only |
| Use for | a dashboard everyone should see the same numbers on | "your own numbers" — each rep sees their own region |
| Public-link readers | see the document with data panels marked "sign in to see the data" (unless the author also publishes a static, audience-safe snapshot in the HTML itself) | never see any result at all |

Both modes need a signed-in reader — there is no live data for an anonymous
public-link reader, in either mode. If the artifact is meant to be public, either
skip live data entirely or bake a static, already-audience-safe snapshot into
the document body, and reserve the live panel for signed-in readers only.

`viewer` is gated twice, because each reader's own rows reach the document's
script. Switching to it needs the author (you, or the person your agent acts
for) to be an **approved live-data author** — an Admin adds people to the
"Artifact live-data authors" group; Admins always qualify — otherwise it is
refused `403 viewer_data_author_not_approved`. And every version is
**security-checked** before its viewer data flows: an automatic scan plus the
server-side model look for any way the data could leave the page
(navigation, `window.open`, a link built from the rows and clicked, an
injected meta refresh, `postMessage`, WebRTC, generated code…). Until the
check passes, `Agnes.data` fails with `409 code_review_pending` and the
reader chrome says why. Render the rows on the page and never put them in a
URL, a link, a popup or a message; plain static links are fine. Read the
check with `artifact_code_review` / `agnes artifact code-review <id>`.

`shared` needs a **service account** the admin has already created and given
an `artifact_audience` (the groups it may serve) — ask the user which account
to use, or use `admin_artifacts_audience`/`agnes admin artifacts audience` to
check one's coverage before picking it. The artifact cannot be shared wider
than that account's audience; Agnes refuses the setting change
(`409 audience_exceeded`) rather than silently narrowing.

## Writing `queries.json`

One object, sent as `queries` on `artifact_create`/`artifact_update`
(or `--queries FILE.json` on the CLI):

```json
{
  "schema": 1,
  "queries": [
    {
      "name": "revenue_by_region",
      "sql": "SELECT region, SUM(amount) AS revenue FROM orders GROUP BY region ORDER BY revenue DESC",
      "description": "Revenue by region, current quarter",
      "max_rows": 5000
    }
  ]
}
```

- `name` — lowercase snake_case, `^[a-z][a-z0-9_]{0,63}$`. This is the key
  the document reads with `Agnes.data(name)`, so pick something the JS side
  will actually reference.
- `sql` — DuckDB-flavoured SQL over catalog ids, exactly what `agnes query`
  or the `query` MCP tool accepts. **Look the table up first** — the same
  catalog discovery discipline as any other Agnes query (`agnes catalog`,
  `agnes schema <table>`) — never guess a table or column name.
- `description` — optional, human-readable; shows up in the artifact's
  `data-settings`/`data` responses for whoever configures it later.
- `max_rows` — optional, default 5000, hard cap 50000. Set it to what the
  document actually renders (a table of 20 rows needs `max_rows: 20`, not
  the default).

Rules enforced server-side, both at publish and again at every refresh
(never assume publish-time validation is still true later):

- Read-only `SELECT` only — the same guard `POST /api/query` runs, plus an
  explicit refusal of `ATTACH`/`DETACH`/`INSTALL`/`LOAD`/`COPY`/
  `EXPORT DATABASE`/`IMPORT DATABASE`/file-reading functions
  (`read_*`, `glob`, `parquet_scan`, …).
- A query naming a `query_mode='remote'` table (e.g. BigQuery) is refused
  unless the artifact's `remote_allowed` setting is on — ask before turning
  that on, since it means every refresh may cost money on the customer's
  warehouse.
- Authorization is never decided by the query itself: it runs under a real
  identity (the service account in `shared`, the viewer in `viewer`), and
  that identity's own catalog RBAC and row/column access policies are what
  actually filter what comes back.

A version with no `queries.json` at all is a version with no queries — omit
the field entirely rather than sending an empty list unless you deliberately
mean "this version drops its predecessor's queries."

## Reading and refreshing from the document

The reader host injects `/_static/agnes-artifact.js` and a short-lived,
artifact-bound data token into every document response — the artifact does
not authenticate itself; the page already carries what it needs. One global,
`Agnes`, is available to the document's own inline script.

### `Agnes` does not exist yet while your script runs — wait for the page

The helper is appended **after** the document's own bytes, so an inline
script that touches `Agnes` at the top level runs before the helper is
loaded and fails with `ReferenceError: Agnes is not defined` — the page
stays on its loading state forever and nothing tells the reader why. Start
every use of `Agnes` from `DOMContentLoaded` (by then the appended helper
has run):

```js
// One wiring helper for every live panel. `Agnes.onData` draws once the
// first data has loaded and after every refresh. If that first load fails
// (network, an expired token) the helper stays silent, so after a few
// seconds draw anyway and let the panel say what went wrong. Draws never
// overlap: a request that arrives mid-draw waits and runs once afterwards,
// by when the first read has cached the reader's result. So a slow first
// load cannot run the reader's queries twice, and newer data is not missed.
function startLive(render) {
  let fired = false;
  let busy = false;
  let again = false;
  const draw = async () => {
    if (busy) { again = true; return; }
    busy = true;
    try { await render(); } finally { busy = false; }
    if (again) { again = false; draw(); }
  };
  Agnes.onData(() => { fired = true; draw(); });
  setTimeout(() => { if (!fired) draw(); }, 4000);
}

document.addEventListener("DOMContentLoaded", () => {
  if (!window.Agnes) {
    // The helper is missing: a local preview, a public-link reader of an
    // artifact that does not publish its stored snapshot (with that opt-in
    // the helper IS present and serves the snapshot), or it failed to load. Replace only the "Loading…" placeholders — never a
    // panel that holds a static snapshot published for anonymous readers.
    document.querySelectorAll("[data-live-loading]").forEach((el) => {
      el.textContent = "Live data is not available here.";
    });
    return;
  }
  startLive(render);
});
```

Put `data-live-loading` on each "Loading…" placeholder (not on a panel
that already holds a static, audience-safe snapshot) so that message
reaches only what would otherwise never finish loading. `render` must cope with a failed read: wrap its `Agnes.data` call in
`try/catch`, keep what the panel already shows, and show the error only if
nothing was drawn yet.

The same holds for `<script src>` files of your own and for `defer`/`type=
"module"` scripts placed before the helper: never read `Agnes` before
`DOMContentLoaded`.

Two rules for wiring it up:

- **Register through `startLive` (or `Agnes.onData`), and do not also call
  the function yourself right away.** `onData` calls it as soon as the
  first data has loaded (or at once, if it already has) and again after
  every refresh. An extra immediate call reads the same query twice — and
  on a reader's first visit in `viewer` mode both reads may run the
  warehouse query. `startLive`'s delayed fallback runs only when `onData`
  has not fired.
- **Never add a `DOMContentLoaded` listener from inside another one** — a
  listener added while that event is being handled never fires. Either put
  all your `Agnes` wiring in one handler, or give each snippet its own
  handler at the top level of the script, as the examples below do. The
  one-line calls in the next block belong inside such a handler.

```js
// One query's current result — resolves from the stored (or per-viewer
// cached) snapshot. In `viewer` mode a reader opening the page for the first
// time has no result yet; `Agnes.data` then runs the queries for them once
// (the server answers `409 refresh_required`, the helper refreshes and
// re-reads), so the first load may take as long as the query does.
const { columns, rows, refreshed_at, stale_seconds } = await Agnes.data("revenue_by_region");

// Re-run every query for this artifact (respects the author's cadence —
// an early call just returns the cached result with a "next refresh at" time).
await Agnes.refresh();

// What to show as the freshness line.
const { refreshed_at, stale_seconds, mode, can_refresh } = Agnes.freshness();

// Re-render whatever reads live data, after the initial load AND after every refresh.
Agnes.onData(() => renderCharts());

// Optional: poll for a fresh snapshot without a manual click (never faster
// than the author's refresh_min_interval_s, however often you ask).
Agnes.live(300); // check every 5 minutes
```

### Always render two things

1. **A visible "Data as of …" line**, built from `Agnes.freshness()`. A
   reader must never have to guess whether the number on screen is live or
   from last week:

   ```js
   function renderFreshness() {
     const { refreshed_at, stale_seconds, can_refresh } = Agnes.freshness();
     const el = document.querySelector("#freshness");
     el.textContent = refreshed_at
       ? `Data as of ${new Date(refreshed_at).toLocaleString()}`
       : "No data yet";
     document.querySelector("#refresh-btn").disabled = !can_refresh;
   }
   document.addEventListener("DOMContentLoaded", () => startLive(renderFreshness));
   ```

2. **A Refresh control**, wired to `Agnes.refresh()`, disabled (or showing
   "next refresh possible at …") when `can_refresh` is false. Never poll
   faster than the author's own `refresh_min_interval_s` — `Agnes.live()`
   already enforces the floor, so prefer it over a hand-rolled `setInterval`.

### Re-render on every data event

Whatever draws charts/tables from a query's rows should be a function
registered with `Agnes.onData`, not something that runs once at page load —
`Agnes.refresh()` and `Agnes.live()` both fire the same event, and a document
that only reads data once on load will show a stale "Data as of" line next to
numbers that quietly never update.

`drawBarChart` below stands in for however you actually render the rows — see
`artifact-publisher`'s `references/visualizations.md` for real chart/table
library recipes (Chart.js, ECharts, Tabulator, …), all served from
`/_static/`. On re-render, update the existing chart/table instance in place
(e.g. Chart.js's `chart.data = …; chart.update()`) rather than destroying and
recreating it on every refresh.

```js
let chartDrawn = false;
async function renderCharts() {
  try {
    const rev = await Agnes.data("revenue_by_region");
    drawBarChart("#chart", rev.columns, rev.rows);
    chartDrawn = true;
  } catch (err) {
    // Keep the last good chart on a transient failure; the reader chrome
    // reports the error. Only an empty panel gets a message.
    if (!chartDrawn) document.querySelector("#chart").textContent = "Live data could not be loaded.";
  }
}
// startLive (defined above) draws on the first data and every refresh, with
// a fallback if the first load fails — no separate first call.
document.addEventListener("DOMContentLoaded", () => startLive(renderCharts));
```

### Errors and truncation

A failed refresh leaves the previous snapshot in place — `Agnes.refresh()`
resolves with a per-query error rather than throwing away good data. The
reader-host chrome (not your script) already surfaces the last successful
refresh, the last error, and any row truncation, so the document itself does
not need its own error banner — just keep showing the last good snapshot and
let `Agnes.onData` re-render when a real one arrives.

## Checklist before publishing a live-data artifact

1. Confirm the tables exist and the columns are what you think (`agnes
   catalog`, `agnes schema <table>`) — do not guess.
2. Pick `shared` or `viewer` per the table above, and for `shared`, a service
   account whose `artifact_audience` already covers who you're about to
   share the artifact with.
3. Write `queries.json` with tight `max_rows` and only the columns the
   document renders.
4. Author the document to call `Agnes.data`/`Agnes.freshness`/`Agnes.onData`
   as shown above — never bake in the first result as if it were static —
   and start every one of those calls from `DOMContentLoaded`, never at the
   top level of an inline script (the helper loads after your code). Render
   through `startLive`/`Agnes.onData` (no extra immediate call, but a delayed
   fallback for a failed first load), handle a failed `Agnes.data` read in
   the panel, and never register a `DOMContentLoaded` listener inside
   another one.
5. Publish with `queries` set (`artifact_create`/`artifact_update`, or
   `--queries FILE.json`), then set the data settings
   (`artifact_data_settings` / `agnes artifact data-settings`) — mode,
   identity, cadence, `remote_allowed`.
6. Read it back once with `artifact_data`/`agnes artifact data <id>` to
   confirm the manifest and first snapshot look right before handing out the
   link.
7. `viewer` mode: check `artifact_code_review` — the version's data is held
   until the security check says `approved` (a `flagged` result lists what
   to change; publish a fixed version rather than asking for re-runs).
