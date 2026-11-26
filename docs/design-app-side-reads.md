# Reading data that lives in an app or at a third party

Status: implemented as a hybrid: live read through the app, with a one-hour private snapshot for large answers.

## Problem

A hosted app can hold data that must not be copied into Agnes: it is fresher in the source, the app enforces its own roles, or a third party owns it. Views (`sql`/`table`) only read Agnes catalog tables, so an agent cannot reach such data unless it is registered or snapshotted.

## What already exists

Actions call app endpoints with the caller's identity (signed `X-Agnes-Viewer` plus `identity_headers`, `acting_as` = owner, person or service account) and return the answer as untrusted data, audited as `data_app.agent_action_call` with `read_only`. An action marked `read_only` runs without an approval card (`data_app_action_read`, `agnes app actions call --read-only`). Gaps: only POST/PUT/PATCH/DELETE, and the answer is an opaque `body` that the agent must parse.

## Variants

| | A. Read through the app (live) | B. Temporary materialization | C. Register the source in Agnes |
|---|---|---|---|
| Freshness | live | as of fetch | as of sync |
| Copy in Agnes | none | table for a TTL | permanent |
| Rights | the app decides per caller | Agnes must replay them; a shared copy leaks across roles unless keyed per identity | Agnes RBAC and row policies |
| Joins with catalog data | no (agent joins in its own code) | yes | yes |
| Volume | 64 KB per answer, aggregate in the app | large | large |
| Audit | per call, no parameters | per call plus a table lifecycle | per query |
| New machinery | tiny | scheduler, per-identity tables, TTL sweeper, deletion on revoke | exists |

## Recommendation

Do A now (implemented here), keep B as a later option only when someone needs joins with catalog data.

A reuses the existing identity and audit path, adds no storage and leaves access decisions with the app. B duplicates data, so its retention, deletion on access revocation and per-identity isolation would all be new risk; if built, materialize per acting identity into a session-scoped table with a short TTL and refuse it when the app's identity mode is `viewer` unless the table is keyed by that viewer.

## What the first slice does

- `method: "GET"` is allowed for actions with `"read_only": true` (parameters travel as a query string, a GET without `read_only` is refused at sync).
- A successful read-only answer that is a list of JSON objects, or `{"rows": [...]}`, gets a `table` (`columns`, `rows`, `row_count`, `truncated`, capped at 5000 rows) beside the raw `body`.
- REST, MCP and CLI need no new command: they already carry actions and `read_only`.

## Identity, refusal and outage

- The app tells a person from an agent through `x-...` headers declared in `identity_headers` (`{agent}`, `{acting_as}`) and the signed assertion's `via: agent_action`.
- The app refuses with 401/403: the agent gets `ok: false` and the status code; the call is audited. Nothing is retried.
- App stopped or failing: `409 app_not_running`, `502 app_unreachable`, `504 app_timed_out`; sleeping app: `409 app_waking`. A third-party outage is the app's to report in its own status code.

## Risks

- Latency: every read waits for the app, up to 30 s.
- Volume: 64 KB cap, `truncated` is reported; the app must aggregate.
- Security: the answer is untrusted data (prompt injection); `read_only` is the app's own declaration and Agnes cannot verify it.
- Audit: parameters are deliberately not logged, so a query's content is not reconstructable from the audit trail.

## Test case: `cfo-daily-os`

Replace the snapshot tables `app_cfo_daily_os_fi_*` with two `GET` read-only actions (`entity-performance`, `kpis`) that run the Keboola Query Service query inside the app, check the viewer's role from `x-user-email` and return rows. Not done: the app's code and its Query Service credentials are not available to this session, and changing a live production app was not asked for. The prototype is covered by a unit-level test with a mocked app; a deployment check on agnes.keboola.dev is the next step for the app's owner.

## Hybrid: live first, a one-hour snapshot for large answers

A read-only action may declare `snapshot` (`page_param`, `size_param`, `page_size`, `max_rows`). Agnes reads the first page live. A page smaller than `page_size` is the whole answer and is returned live. Otherwise Agnes pages through the app itself (up to `max_rows`, default 100 000), saves the rows as parquet under `${DATA_DIR}/app_snapshots/<app>/` and answers with a 50 row preview and the snapshot id. The agent then runs one SELECT over the table `snapshot` (`data_app_snapshot_query`, `agnes app snapshots query`).

- **When it is created:** only at read time, only for an action whose owner declared `snapshot`, only when the first page is full.
- **Freshness and keeping:** a copy is fresh for `data_apps.agent_snapshot_ttl_hours` (default 8) and kept for `data_apps.agent_snapshot_keep_days` (default 7); both are read on every call. Past freshness it is served marked `stale` with `age_seconds`. Files past the keeping time are removed on the next snapshot write, on access and by the refresh job.
- **Background refresh:** the scheduler calls `POST /api/data-apps/refresh-snapshots` every 30 minutes. A copy is due at 75% of its freshness window if someone read or queried it within the keeping time (unused copies are left to expire). A sleeping app is woken and settled, then its copies are re-read as the person who made them; a failed refresh leaves the old copy in place.
- **Who sees it:** only the person who read it (`404` for anyone else). The SQL runs in an in-memory DuckDB with external access and configuration locked and a 15 s timeout, and may name only the table `snapshot`.
- **App asleep or down:** a snapshot cannot be created from an app that does not answer. If a copy of the same request within the keeping time exists for the same person, it is served marked `stale`; otherwise the usual `app_waking` / `app_not_running` answer applies.
- **Audit:** `data_app.agent_snapshot_query` (snapshot id, row count, never the SQL or rows). Creation is part of the action call's audit row (`snapshot_id`).
- **Not done:** joins with catalog tables, a size cap in bytes (only `max_rows`).
