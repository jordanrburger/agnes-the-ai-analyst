# Agent description — `agnes-config/views.json`

Every hosted app that agents should read needs this file. Without it the
**Allow agents to read this app** switch stays at `needs_description`. Always
start from the template below; do not invent the shape.

Prerequisites: an admin has turned on **Agents read hosted apps** in Server
settings (Integrations, Hosted apps) (it is off by default, and it needs Postgres), and the app is hosted
by Agnes. The description is read from Agnes's own repository, so a linked or
external app has none.

## Template

Copy it to `agnes-config/views.json`, replace every placeholder, delete what
the app does not need and deploy. In the app page's **Agents** section the
owner can turn on **Allow agents to read this app** and press **Sync
description**, but you do both by tool call (below).

```json
{
  "about": "What the app is for, in two or three sentences.",
  "tabs": [
    {"id": "overview", "label": "Overview", "path": "/", "description": "What this tab shows."}
  ],
  "views": [
    {
      "name": "open-items",
      "description": "Items still open for one region.",
      "parameters": [{"name": "region", "type": "string", "required": true}],
      "sql": "SELECT id, amount FROM items WHERE status = 'open' AND region = :region",
      "row_limit": 500,
      "tab": "overview"
    }
  ],
  "metrics": [
    {
      "name": "open-amount",
      "label": "Open amount",
      "description": "Sum of the open items.",
      "unit": "USD",
      "view": "open-items",
      "direction": "higher_is_worse",
      "tab": "overview"
    }
  ],
  "charts": [
    {
      "name": "open-amount-trend",
      "title": "Open amount",
      "description": "The amount of each open item for the chosen region.",
      "metric": "open-amount",
      "goal": "A few large items should not dominate the total.",
      "tab": "overview"
    }
  ]
}
```

## Rules

- `about` (up to 2000 characters) and at least one view or metric are required;
  everything else is optional.
- Names: `[a-z][a-z0-9_-]{0,63}`; a tab `id` may also start with a digit;
  parameter names `[a-z][a-z0-9_]{0,63}`.
- A tab needs `id` and `label`, a metric needs `name` and `label`, and a chart
  needs `name` and `title`; each is refused without them. `description` is
  optional on all three.
- A view has either one read-only `sql` statement naming its parameters as
  `:name`, or a `table` to show whole (for example an app-owned table
  `app_<slug>_<table>`). Parameter types: `string`, `number`, `date`; each is
  `required` or has a `default`; `oneOf` lists allowed values.
- `row_limit`: at most 5000, default 1000.
- A metric's `view`, a chart's `metric` and any `tab` must name something the
  file declares, or the sync is refused.
- A metric can be pinned to a person's Home when it names a `view`, or an
  `action` declared with `read_only: true` (not both), and that source has no
  required parameter without a default. The source returns one row with a
  numeric `value`, and optionally `previous`, `target`, `period` and `unit`; or
  one row per period with `period` and `value`, which Home charts (latest 12)
  and compares against the period before. Declare `"shape": "series"` on such a
  metric. Return the headline figure (for example the group total) in a view
  made for it; the server never picks one row out of several unless they are a
  series by `period`.
- Limits: 50 views, 20 parameters per view, 20 tabs, 50 metrics, 50 charts,
  30 UI targets, no limit on actions; the file is at most 256 KiB.
- Unknown keys inside `ui` are refused; an unrecognised top-level key is
  ignored, so a misspelt `metrics` silently declares nothing.

## Numbers for Home: recipes

A metric that Home cannot read shows "Couldn't load". The usual cause is a
metric that names a view with one row per entity, or a list of rows. Give each
number a view of its own and keep the per-entity view for the app's pages.

- **One number for the whole group.** Filter the group entity, not a sum over
  entities that may use different currencies:
  `SELECT TRY_CAST(revenue AS DOUBLE) AS value, currency AS unit FROM facts WHERE entity = 'GROUP'`.
- **A trend.** Return one row per period, newest or oldest first, with `period`
  and `value`, and declare `"shape": "series"` on the metric. Periods may be
  ISO dates, `YYYY-MM`, `YYYYMM` or years. Home keeps the latest 12 and takes the
  change from the period before, so a year-to-date figure per month is a trend
  and needs no `previous` column.
- **Added up over time.** A running total per day is a window over a per-day
  group: `SELECT CAST(day AS VARCHAR) AS period, SUM(SUM(spend)) OVER (ORDER BY day) AS value FROM daily GROUP BY day`.
  Put the limit in `target` on every row, and the unit in `unit`.
- **A count.** `SELECT COUNT(*) AS value FROM checks WHERE failed` is one row
  with a `value`; a metric on a list of failed rows is not.
- **A series needs history.** If the table holds one period, the tile shows the
  number without a chart. A running total or a daily figure needs one row per
  day in the table.

After a deploy, press Sync description in the app's agent access settings, or
the new metric is not offered in Add numbers. Read the new view with
`agnes app views read <slug> <view>` on the deployed app: a draft cannot be read
that way, so a mistake in the SQL shows only after it is published. Add numbers
shows a card's value only for a number already on Home; the others show a dash
until they are added.

## Optional: actions and UI targets

Add only when an agent must write through the app or drive its screen:

```json
{
  "actions": [
    {
      "name": "add-note",
      "description": "Add one note.",
      "method": "POST",
      "path": "/api/notes",
      "parameters": [{"name": "text", "type": "string", "required": true}]
    }
  ],
  "identity_headers": {"x-user-name": "{name}", "x-user-email": "{email}", "x-user-role": "AGENT"},
  "ui": {
    "targets": [
      {"name": "show-overview", "description": "Show the overview tab.", "kind": "navigate", "tab": "overview"}
    ]
  }
}
```

- An action needs `name`, `description`, `method` (`POST`, `PUT`, `PATCH`,
  `DELETE`), a `path` inside the app and typed `parameters`; `"read_only": true`
  only for an action that truly changes nothing. At least one
  `identity_headers` entry is required when actions exist; header names start
  with `x-`, never `x-agnes`.
- A UI target needs `name`, `description` and `kind` (`navigate`, `open`,
  `fill`, `click`); `destructive` defaults to false. Declaring a target does
  nothing on its own: the app must listen for the `agnes:command` message from
  the page and answer with `agnes:command-result` within 12 seconds, carrying the command's
  `id` and a boolean `ok` (a reply without both is ignored), or the
  command is reported as failed.

## Optional: say when a month's numbers can't be trusted yet

Add only for an app that shows monthly figures people act on (a close, a
statement). The server asks one read-only action of the app about the month before it
shows the pages you list. Old data gets an **Old data** bar that says which tables
were imported when; a company whose data for the month has not arrived, or a failed
data check, covers the page with a **Not ready** stop that offers *See what failed*
and *Show the numbers anyway*. The page checks again when it opens and every 5
minutes, and the bar goes once the check says ok.

```json
{
  "actions": [
    {
      "name": "get-data-trust",
      "description": "Whether one month's data can be trusted.",
      "method": "POST",
      "path": "/api/agent/data-trust",
      "read_only": true,
      "parameters": [{"name": "period", "type": "string", "required": true}]
    }
  ],
  "trust": {
    "action": "get-data-trust",
    "period_parameter": "period",
    "period_format": "YYYYMM",
    "tabs": ["income-statement", "balance-sheet"],
    "details_tab": "closing",
    "sources_tab": "data-sources"
  }
}
```

- `action` must be declared in `actions` with `read_only: true`. Its
  `period_parameter` is a `string`, or a `number` with `period_format: "YYYYMM"`;
  a `date` parameter fails the sync.
- `tabs` are the pages that show the month's numbers; leave out the pages people
  use to fix the data. `details_tab` (where *See what failed* goes) and
  `sources_tab` (where an old table is explained) are tab ids and cannot be in
  `tabs`.
- Optional: `month_parameter`, the plain parameter the app reports in its location
  for the month on screen (`YYYY-MM` or `YYYYMM`, up to 32 characters, not `tab`,
  `chat`, `settings`, `ops`, `ask` or `flag`); without it the server checks last
  month, the month being closed. `labels` turn company codes into names,
  `currency` formats amounts.
- The action answers `{"verdict": "ok" | "stale" | "blocked", "tables": [{"key":
  "journal", "last_import": "2026-12-01T04:00:00Z", "stale": true}],
  "data_version": {"present": true, "missing_subunits": ["ACME_DE_01"]},
  "failed_checks": [{"source": "completeness", "check": "ACME_CZ_01", "detail":
  "..."}]}`. The server writes its own sentences from these fields and never shows
  the action's `reason`; an answer in another shape, or an app that does not
  answer, shows nothing.
- Measure the age of a table where the import time is real: the Storage table the
  pipeline writes, not a copy that carries no import time. When the app cannot
  measure it, answer `last_import: null` and say so in `reason`; never answer
  `ok` from a threshold it did not check. Keep the threshold in a setting the
  owner can change, not in the code.
- The check runs only while agent access is on and synced for the app. After the
  sync, read the action once with a real `period` to see the verdict before telling
  the person it works.

## Turning it on and syncing: chat, MCP, CLI

Do every step yourself; never send the person to click **Sync description**.

1. **Write the file** into the app's Git repository at
   `agnes-config/views.json`. In chat, commit and push it to the draft branch
   through the Git relay or credential flow in the skill's section 0b, then
   follow the normal publish flow. `data_app_file_put` does not do this: it
   uploads files into the app's own file store, not source code. An MCP client
   without Git access asks the owner to commit and push it. The sync
   reads the *deployed* file of the published app, never a draft branch or an
   undeployed commit, so wait for the live deploy and use the app's own slug,
   not the draft's.
2. **Turn access on** once: `data_app_agent_access_set(slug, enabled=true)`;
   the owner approves the card. Pass `allowed_agents=[...]` only when the
   person asked to limit it to some agents. From a terminal:
   `agnes app agent-access <slug> --on`.
3. **Sync** after every deploy of an app that has agent access on, not only when
   the file changed: a code change can change what an action returns, and the
   sync is what makes agents see the current description.
   `data_app_agent_access_sync(slug)` (CLI: `--sync`). When it answers
   `synced: false`, fix every entry in `problems` (each names the item and
   field, for example `action_path_invalid` for an action without `path`),
   commit, deploy and sync again.
4. **Verify** with `data_app_agent_info(slug)` or `agnes app agent-info <slug>`:
   `status` must be `ready`. Until then `next_step` says what is missing and,
   for the owner or an Admin, `problems` says why. `needs_description` means
   the file is missing, invalid or lacks `about` and a view or metric;
   `needs_sync` means a deploy changed it, so sync again.
5. **After every later deploy**, run steps 3 and 4 again, then read one view with
   `data_app_view_read` and one `read_only` action with `data_app_action_read`
   (an `app_waking` or `app_starting` answer means wait about 30 seconds and call
   again). Say in the summary line that you did, or why you could not.
6. **Read every view once** with `data_app_view_read`: the sync checks the file,
   not whether its queries run, so a view that names a missing table or column
   fails only here. Call an action with `data_app_action_call` only when the
   person asked you to try it, because it writes through the app.

These calls work from the owner's or an Admin's own chat, MCP connector or
terminal. An agent that runs with its own narrowed scope is refused; it then
writes and deploys the file and says that the owner has to turn access on,
instead of reporting the app as ready. The REST calls behind them are
`PUT /api/data-apps/<slug>/agent-access` with `{"enabled": true}` and
`POST /api/data-apps/<slug>/agent-access/sync`.

## Check it

`data_app_agent_info` (or `agnes app agent-info <slug>`) shows what agents learn
from the file; `data_app_agent_access_sync` (or `agnes app agent-access <slug>
--sync`) re-reads it after a deploy. Status
`ready` means the file is valid and synced. An error names the rule that failed;
fix the file, never work around it. Full reference: the *Letting an agent read
what your app shows* section of the data apps user guide.
