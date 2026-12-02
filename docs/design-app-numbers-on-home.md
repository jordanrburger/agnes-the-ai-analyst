# Numbers from a hosted app on Home

Status: implemented, including the monitoring source (section 6). Monitoring reads an app number only for a Home pin of its owner, so a shared set holds no app number yet; the other kinds of source are unchanged. A `view` source reads the catalog and does not need the app to run, so the "app stopped" states of section 5 apply to `action` sources only.

## Problem

A person pins numbers to Home from three kinds of source today: a named query of an artifact with live data, an approved metric of the semantic layer, and Agnes's own usage. A hosted data app can declare `metrics` in `agnes-config/views.json` (label, unit, direction, thresholds, a `view`), but they show nowhere on Home. For an app whose numbers live in its own storage this cannot be fixed by pointing at the catalog: a manifest metric's `view` must be a declared `sql` or `table` view over the Agnes catalog, and such an app's numbers are reachable only through its read-only actions.

The product consequence: an app that owns finance, HR or operations numbers cannot put its headline numbers in front of the person who owns them, and a prototype that wants four KPIs on Home would hard-code them.

## What already exists

- `home_pins` (`kind` in `artifact | usage | metric`, at most 8 per person, `GET /api/me/home/pins?with_values=true` returns each pin's stored last value without running the query). A pin of kind `metric` stores the metric id in `query_name`.
- Manifest `metrics` with `name`, `label`, `description`, `unit`, `view`, `thresholds`, `direction`, `tab`, validated and synced by `POST /api/data-apps/{slug}/agent-access/sync`.
- Read-only actions (`"read_only": true`): called live as the person, answer returned as `table` when it is a list of objects or `{"rows": [...]}`, capped at 64 KB, with `409 app_waking | app_starting | app_not_running` and `502 app_unreachable` when the app is not ready. Precedent for naming one as a data source: `signals.source`.
- Home tile states for the existing kinds: loading, value, unavailable with a reason, flagged by a check.

## Proposal

### 1. Manifest: a metric names where its value comes from

A manifest metric gets exactly one source, as `signals.source` already does:

```json
{
  "name": "revenue_ytd",
  "label": "Revenue, year to date",
  "unit": "currency",
  "direction": "lower_is_worse",
  "thresholds": {"warning": 0.9, "critical": 0.8},
  "view": "number-revenue-ytd"
}
```

- `view`: a declared catalog view (today's field, unchanged).
- `action`: a declared action with `read_only: true` (new). `422 metric_action_unknown | metric_action_not_read_only` at sync, `422 metric_source_ambiguous` when both are set.
- Parameters: none. A metric whose view or action needs a parameter must give it a default in the declaration, so a tile can run it with no input. A parameter without a default is `422 metric_parameter_required` at sync for an `action`; a `view` that needs input is simply not offered, so manifests written before this stay valid.

### 2. Value contract

The answer is exactly one row. That row is the number. Columns, by name:

| Column | Required | Meaning |
|---|---|---|
| `value` | yes | a finite number |
| `previous` | no | the same number one period earlier; with it the tile shows the change |
| `period` | no | text naming the period (`October 2026`) |
| `target` | no | a number; with it the tile shows the status (on target, close, off) like other numbers |

Anything else (no row, more than one row, `value` missing or not finite) is a bad answer and shows as "couldn't read" with a plain reason, never the raw text of the answer. The change is computed by Agnes from `value` and `previous`: a percentage for `unit: currency | count`, percentage points for `unit: percent`. The tile is coloured from `direction` and `thresholds`, not from the app.

The app does the accounting, Agnes does not: a ratio, a total after adjustments or a currency conversion is computed in the app and arrives as `value`.

Which row is "the" number (the group total, not one company) is the app's decision, so an app that holds several rows per metric declares a view or action that returns the one row. Agnes does not pick a row by a flag or an order: a guess of which of eight rows is the headline would show a wrong number with a confident tile.

#### Checked against a real app

The contract was tested against the manifest of an existing finance app on a test instance (read-only calls, no change). None of its four manifest metrics fits as it stands:

- the cash view returns eight rows (one per company and one group row marked by `is_group`) with the number in a column named `cash_position`;
- the matching action returns eight rows with other column names and the group row not first;
- the KPI action's answer is text over the 64 KB cap (`truncated`), with no table;
- the revenue and profit metrics point at a view whose period parameter has no default, and the close metric has no view, only an action with a required period.

So the first slice includes a small change on the app side, not only in Agnes: one view per headline number that returns one row with `value` (and `previous`, `period`, `target` where it has them), the group figure, for the current period by default. A column mapping in the manifest (`value_column`) was considered and left out of the first slice: it would let an existing multi-row view work, but not without a way to choose its row, which is the guess ruled out above.

### 3. Pin kind `app`

`home_pins.kind` gains `app`. `artifact_id` holds the app slug and `query_name` the metric name, like `metric` does today. The unique key `(user_id, artifact_id, query_name)` already prevents a double pin. A new Alembic revision widens `ck_home_pins_kind`.

Add a number lists app metrics as a group named after the app, next to the existing groups: the app's `label`, `description` and unit, one row per metric the person may read (the app is viewable by them and agent access is on and synced). The 8-pin limit is shared.

### 4. Reading and the cached last value

Home asks for pins with values as today. For an `app` pin the server:

1. Reads the stored last value first and answers with it. Only when it is older than 30 minutes (or missing) does it run the source, as the person the request acts for, with a short timeout. For `action` it uses the read-only action call; for `view` the view read. The 30 minutes are per pin: a reload, a second tab or a second pin of the same app does not run it again inside the window. A person's explicit **Refresh** on the number is the one way past the window, at most once a minute.
2. On success stores the number as the pin's last value.
3. On `app_asleep`, `app_starting`, `app_not_running`, `502`, `504` or a bad answer, returns the stored last value marked stale, with the reason. A read never wakes or starts an app (a wake from Home would run on the server loop, could undo an owner's stop and leave the app unpromoted until someone visits it), so an `action` number of a sleeping app shows its last value until the app is opened.
4. A read that finds the app asleep or starting is not recorded: the next request runs it again, and the web tile asks again every 30 seconds until the app answers. Any other failure (stopped, failed, no answer, bad answer) is recorded and does not reset the window, so an app that is down is not retried on every page load. A person's Refresh or Retry goes past the window, at most once a minute.

The stored value is per pin, therefore per person, never per app. An app with `data_identity: viewer` can show two people two different numbers; sharing one stored value across viewers would leak the first viewer's number to the second. The cost is one small row per pin.

New table `home_pin_values(pin_id PK -> home_pins ON DELETE CASCADE, value, previous, period, target, fetched_at)`, Postgres only (A3), removed with the pin.

### 5. Tile states

| State | Tile |
|---|---|
| Fresh value | value, change, `fetched_at` |
| App starting or asleep, stored value exists | stored value faded with "updated 2 h ago"; Home retries once in the background |
| App starting or asleep, nothing stored | the reason in words ("The app is asleep. Open it to refresh this number."); a starting app is asked again every 30 seconds |
| App stopped or failed, stored value exists | stored value faded with a warning "the app is stopped"; the owner also gets Start the app |
| App stopped or failed, nothing stored | name and a warning "the app is stopped" in words; owner gets Start the app |
| App deleted, trashed or never deployed | warning "the app no longer exists" or "the app isn't deployed yet"; Unpin |
| Bad answer (no `value`, not a number) | name and "couldn't read this number", **Show details** for the app's own answer; never the answer as the value or the caption |
| Agent access off, app removed, no access | the existing "can't see this number anymore" and "removed" tiles |

An app's answer is untrusted data. It is shown only in **Show details**, escaped, and is never a caption.

An app number is *unverified* in the sense of the glossary's Verified number: nobody approved it as a metric, and the tile names its source ("From <app>") instead of showing a verified mark.

The period, when the app returns one, shows as a small caption under the value (`October 2026`), so the change has a clear "against what".

### 6. Checks and findings

Pinning already starts personal monitoring of a Home pin and unpinning ends it, so an `app` pin joins it like the other kinds. The monitoring source resolver (`src/monitoring/sources.py`) gets a fourth source, an app metric, that:

- reads the metric as the person who owns the personal set, through the same view or action call, with the same 30-minute window per metric and person, and never starts a stopped app;
- records each reading as an observation with the source (`<app> · <metric>`), `period`, freshness and `target`, and states that the value is unverified; the history Agnes shows (range of the six earlier periods, lowest and highest) comes from these observations, so the stored last value is a cache and not the history;
- turns an unreadable app (stopped, deleted, bad answer) into a failed observation, which by the glossary's definition of a finding cannot resolve one that is open;
- refuses a source the whole audience of a shared set cannot read, as for artifact sources (`monitoring_source_not_shared`); an app with `data_identity: viewer` is allowed only in a personal set, because no single value is common to a group.

The agent that writes the assessment sees the value, `previous`, `target`, thresholds, the metric's `description` and the app's `about`, which is the context the app's owner wrote for exactly this purpose. The tile status follows the assessment, and the number's panel offers the same actions as for other numbers (**Ask why**, **Mark as seen**, **Remind me tomorrow**, **Tell someone**).

This is the largest part of the change and the main reason the first slice is bigger than "a tile".

### 7. Surfaces and rules

- REST: `POST /api/me/home/pins/app` (body `{app, metric}`), mirroring the three existing pin routes; reads through `GET /api/me/home/pins`. Person credential only, like the other pin routes.
- CLI and MCP: the same verbs as the existing pin commands, so the parity test covers them.
- Gated by `home_dashboard` and `agent_data_app_access`; no new switch or environment variable. One new setting: the refresh window (default 30 minutes, allowed 5 to 1440), an `instance.yaml` key declared in `_KNOWN_FIELDS` and read with `get_value(..., default=30)` inside the function that uses it, on every call, so an admin changes it in `/admin/server-config` with no restart (`docs/CONFIGURATION.md`). A value outside the range falls back to the default. The same window serves Home reads and the monitoring source.
- Audit: pin created or removed uses the existing home-pin events; a value read is a read of the app's own view or action and is already audited as `data_app.agent_view_read` or `data_app.agent_action_call` (no values).
- RBAC: the app must be viewable by the caller and agent access ready; the acting identity decides whose reach the view or action runs with. A pin whose app the person can no longer open reads as "can't see this number anymore".
- Docs: `app/user_docs/home.md` (Pinning a number) and `app/user_docs/data-apps.md`, `docs/api-reference.md`, the data-app-builder skill's manifest reference, a `changelog.d` fragment. No glossary change: "number" and "pin" keep their meaning; "App number" is not introduced as a new word.

## Alternatives considered

- **The app pushes the value** (like an app notification to the Inbox). Works while the app sleeps and makes Home fast, but adds a write path, a state the app must keep fresh, and a job per app. Left for a later optional layer for apps that run a scheduled job; the read path and the stored value above are what it would write into.
- **Register the app's numbers as catalog tables.** Duplicates data the app deliberately keeps to itself and moves access decisions from the app to Agnes.
- **A semantic-layer metric per app number.** Needs a catalog table underneath, which these apps do not have.
- **Hard-coding the numbers in a page.** The reason for this design.

## Risks

- Latency: every uncached read waits for the app (up to 30 s on a cold start). Home never blocks on it: the stored value or "Loading…" shows at once and the number fills in.
- Cold apps: a read never wakes an app, so eight app pins cost at most eight reads per window and no starts.
- Volume: the 64 KB cap is enough for one row; a larger answer is a bad answer.
- Stale numbers read as current: the faded style and the age are required, not optional.
- A manifest `action` that is not really read-only: Agnes cannot verify the declaration, as for other read-only actions.

## Decisions

- Checks and findings are in the first version, through a monitoring source for an app metric (section 6).
- A read never wakes or starts an app; a stopped, deleted or undeployed app shows a warning; a pin's source runs at most once every 30 minutes.
- The period is a small caption on the tile.
- A number from a `viewer`-identity app can be in a personal set only. Apps with `owner` or `service_account` identity may also be in a shared set, since every member would read the same value.
- A scheduled run reads as the person the personal set belongs to, never as anyone else. If the app's own data identity is gone (its owner was deactivated), the read fails as an unsuccessful observation with the reason "the app's data owner is no longer active", an open finding stays open, and the app's admins are told. Agnes never substitutes another identity.
- The refresh window is an `instance.yaml` setting, default 30 minutes (section 7).

## Out of scope

Plan against actual, pushing values from the app, a history chart that does not come from monitoring observations, and any display of an app's number outside Home.

- The app's admins are told through the existing admin attention list (Needs an admin on Home), not through the app notification Inbox kind, so this work does not depend on an unmerged change; the row is added to that list if it has no place for it yet.
- Every successful read, from the tile, from Refresh or from monitoring, stores one observation and moves the window of that pin and person, so there is one source of truth and no second read of the app within the window.

## Open questions

1. The close-readiness metric counts companies that are ready, certified or blocked, which is three numbers, not one. Does it become one number (companies not yet ready) or stay out of Home?
2. The existing metric `description` texts name actions (`get-kpis`, `get-cash-position`) that are not the source after this change. Should sync warn when a metric's description names a different source than its `view` or `action`?
