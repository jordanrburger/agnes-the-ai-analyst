# Reading data that lives in an app or at a third party

Status: implemented as a live read through the app; nothing is stored in Agnes.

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

## Live reads, nothing stored

A read-only action is called live every time and nothing is stored in Agnes. A tabular answer (a list of objects or `{"rows": [...]}`) also comes back as `table`; the answer is capped at 64 KB, so the app aggregates or the agent pages through parameters the action declares.

- **App asleep:** the call starts the app and waits briefly. While it is not up the answer is `409 app_waking` (it was asleep) with `retry_after_seconds: 30` and a message that tells the agent to tell the person and call the same action again after about 30 seconds.
- **App already starting:** `409 app_starting`, same retry. If it still says so after several minutes the message sends the person to the app's owner.
- **App stopped or failed:** `409 app_not_running`; the owner has to start it; the agent does not retry. `502 app_unreachable` and `504 app_timed_out` are reported as they are.
- **Audit:** the action call's audit row (`data_app.agent_action_call`) carries the refusal `app_waking` or `app_starting`; never the parameters or the rows.
- **Earlier versions of this branch** also saved large answers for one hour for SQL, refreshed them in the background and served an older copy while the app was down. All of it was removed: nothing is stored, nothing refreshes and nothing is served from the past.
