# Artifacts: expiry reminders and workspace usage telemetry

Issue: #2815, follow-up to items 7/8/14/15. Builds on
[`2026-09-25-artifact-people-sharing-presentation-bars-design.md`](2026-09-25-artifact-people-sharing-presentation-bars-design.md).
Decisions agreed with the product owner on 2026-09-26, after a consultation with
GPT (gpt-6-astra).

## Goals

1. **Expiry reminders.** The owner of a final artifact with an expiry date is
   reminded before it expires and when it expires. Editors can opt in. The
   reminder reaches email, Telegram/Slack, the artifact's webhooks and optionally
   a chosen agent.
2. **Workspace usage telemetry.** An admin can send how artifacts are used to ONE
   OpenTelemetry (OTLP/HTTP) endpoint for the whole workspace, independent of
   each artifact's own settings. Artifacts with live data can be told apart from
   the rest. User identity is included when the admin turns it on.

## Non-goals

- Revoking access or stopping live data at expiry. Expiry marks content as out
  of date, nothing more. The Lifecycle panel says so.
- An in-app notification inbox (none exists; see the parent spec).
- Replacing per-artifact webhooks or watches.
- Metrics dashboards inside Agnes. The receiver builds them.

## Decisions

| Question | Decision |
|---|---|
| Who is reminded | The owner, always. Editors when the owner ticks "Also remind editors". |
| How long before | Per artifact, 1–365 days or off; default 14. |
| Admin control | `artifacts.expiry_reminders.default_days` (14) and `artifacts.expiry_reminders.enforce` (false). When enforced, owners cannot change or turn off the reminder. |
| Reader warning window | Unchanged and separate: `artifacts.status_bars.expiry_warning_days`. |
| Events | `expiring` (N days before) and `expired` (at the deadline). Each fires once per expiry date. |
| Channels | Owner/editor: email (SMTP) + Telegram/Slack (linked). Per-artifact URL webhooks subscribed to the new event kind `expiry`. Optionally one agent the owner picks. |
| Telemetry destination | ONE OTLP/HTTP endpoint (logs signal), configured by an admin at runtime. |
| Telemetry content | A daily summary per artifact plus live events (read, version, comment, sharing change, status/expiry change, live-data refresh). |
| Scope | All artifacts, or only with live data, or only without. Every record carries `agnes.artifact.data_mode`. |
| Reads counted | Every artifact, regardless of `readership_enabled`. No reader notice (company environment). |
| Identity | Off by default. When on, records carry `user.id`, `user.email` and `user.full_name` of the signed-in Agnes user. Anonymous public-link reads never carry identity. |

## 1. Expiry reminders

### Settings

New artifact columns (Alembic migration `0168_artifact_expiry_reminders`,
PG-only):

- `expiry_reminder_days int NULL` — NULL means "use the instance default";
  0 means off; 1–365 is an explicit value. The effective value is resolved at
  read time: when `enforce` is on, the instance default always wins.
- `expiry_remind_editors bool NOT NULL DEFAULT false`.
- `expiry_reminder_agent_id text NULL` — an agent the owner may run
  (validated when set, re-checked at delivery).
- `expiry_revision int NOT NULL DEFAULT 0` — bumped whenever `expires_at`,
  final status or the reminder timing changes.

Service rules (in `ArtifactsService`, the only writer):

- The reminder fields are editable only by Editors and above, and only while
  `enforce` is off (`409 expiry_reminder_enforced` otherwise, for the day
  count and the off switch; the editor checkbox and agent stay editable).
- Changing `expires_at`, leaving final, or changing the reminder days bumps
  `expiry_revision` in the same transaction.

Surfaces:
- the detail page Lifecycle panel (under *Valid until*: *Remind before expiry*,
  *Also remind editors*, *Send to agent*, and the sentence "Expiry marks the
  content as out of date; it does not remove access or stop live data");
- `PATCH /api/artifacts/{id}` settings;
- CLI `agnes artifact settings --remind-days N|off|default --remind-editors/--no-remind-editors --remind-agent <slug>|none`;
- MCP `artifact_settings`;
- `ArtifactOut`.

Admin settings (`/admin/server-config`, artifacts section, live) are:

- `artifacts.expiry_reminders.default_days` (int 1–365, default 14);
- `artifacts.expiry_reminders.enforce` (bool, default false).

### Scheduling and delivery

A scheduler job `artifacts-expiry-reminders` runs every 15 minutes
(`services/scheduler` `build_jobs`, worker kind in `app/worker/kinds_*.py`).
For each final artifact with `expires_at` and an effective reminder:

- **phase `expiring`** when `now >= expires_at - days` and `now < expires_at`;
- **phase `expired`** when `now >= expires_at`.

After downtime, only `expired` is sent. A reminder that becomes due while the
artifact is already inside the window (it was just created, or its expiry was
just changed) goes out on the next run.

**Exactly once.** A new PG table `artifact_expiry_notices` with unique key
`(artifact_id, expiry_revision, phase)` is the outbox. It is inserted in the
same transaction as the scan decision, so a phase fires once per revision. The
delivery re-checks the current revision and each recipient's access before
sending, so a reminder for an expiry that was already changed is dropped.

**What is sent**, content-free except the title:

- Email, Telegram and Slack reuse the direct-share notifier's transports (not
  its recipient rules). The text reads "“{title}” expires on {date}" or "…
  expired on {date}", followed by the link **Review expiry**, which opens
  `/artifacts/{id}#lifecycle` with the date field focused. The link changes
  nothing by itself.
- Per-artifact URL webhooks with the new event kind `expiry`: the existing body
  with `kinds: ["expiry.expiring"|"expiry.expired"]`, plus `expires_at` and
  `expiry_revision`. The webhook form gains the checkbox "Expiry".
- The chosen agent: an agent run through the same path as an artifact watch on
  "my agent", with a one-line digest. It never starts on its own without the
  owner having picked it.

Watchers are not notified.

## 2. Workspace usage telemetry (OTLP)

### Configuration (admin, runtime)

`/admin/server-config` → artifacts section:

- `artifacts.usage_telemetry.enabled` (bool, default false);
- `artifacts.usage_telemetry.endpoint` — the full OTLP/HTTP logs URL, for
  example `https://collector.example.com/v1/logs`. `https` only, SSRF-guarded
  like webhooks, re-validated at every send.
- `artifacts.usage_telemetry.scope` (`all` | `live` | `static`, default `all`);
- `artifacts.usage_telemetry.include_identity` (bool, default false);
- `artifacts.usage_telemetry.events` (bool, default true: the live event
  stream on or off; the daily summary is always on while enabled).

Auth headers are a secret: the vault row `artifacts/usage_telemetry_headers`,
in `k1=v1,k2=v2` form like `OTEL_EXPORTER_OTLP_HEADERS`. It is set through a
write-only admin endpoint `PUT/DELETE /api/admin/artifacts/usage-telemetry/headers`
with a presence-only `GET`. It is never returned or audited in clear, and is
reached from the CLI with `agnes admin artifacts telemetry-headers set|clear`.

Alongside it, `POST /api/admin/artifacts/usage-telemetry/test` sends one
synthetic record and returns `{status_code, ok, error, duration_ms}`, rate
limited like the webhook tests.

An admin page section on `/admin/server-config` shows:

- the fields above;
- the header presence;
- Send test;
- delivery health: last success, last error, backlog.

### Records

OTLP/HTTP JSON (`application/json`, the stable OTLP 1.x JSON encoding). The
payload is built without new dependencies: one `ExportLogsServiceRequest` per
batch (at most 100 records), with the resource attributes `service.name=agnes`,
`service.version`, `deployment.environment` and `agnes.instance`.

Each log record has:

- `timeUnixNano` / `observedTimeUnixNano`;
- `severityText: "INFO"`;
- `body`: a short string;
- `attributes`:
  - `event.name`: one of the names below;
  - `agnes.artifact.id`;
  - `agnes.artifact.data_mode` (`none|shared|viewer`);
  - `agnes.artifact.live_data` (bool);
  - `agnes.artifact.status`;
  - `agnes.artifact.version` (where relevant);
  - `agnes.event.id` (a UUID, stable across retries);
  - with identity on and a signed-in actor: `user.id`, `user.email`,
    `user.full_name`.

  Never: document content, comment text, query data, secrets, share links or
  passwords.

| event.name | When | Extra attributes |
|---|---|---|
| `agnes.artifact.read` | a recorded open on the reader host (same 15-minute dedupe as readership, but for every artifact while telemetry is on) | `agnes.read.kind` = `user`/`anonymous`, `agnes.read.route` = `page`/`raw`/`review` |
| `agnes.artifact.version` | publish, head change, version delete | `agnes.version.action` |
| `agnes.artifact.comment` | new comment, reply or status change | `agnes.comment.action` |
| `agnes.artifact.sharing` | a sharing PUT committed | `agnes.sharing.groups_count`, `agnes.sharing.people_count` (with identity: `agnes.sharing.added_user_emails`) |
| `agnes.artifact.lifecycle` | status or expiry change, `expiry.expiring`/`expiry.expired` | `agnes.lifecycle.action` |
| `agnes.artifact.data_refresh` | a completed live-data refresh | `agnes.data.mode`, `agnes.data.ok` |
| `agnes.artifact.usage.daily` | daily at 00:15 UTC for the previous UTC day, per artifact with any activity | `agnes.usage.day`, `agnes.usage.opens`, `agnes.usage.unique_users`, `agnes.usage.anonymous_opens`, `agnes.usage.data_refreshes`, `agnes.usage.comments`, `agnes.usage.versions`; with identity on, `agnes.usage.users` (list of emails) |

The scope filter is evaluated at event time against the artifact's
`data_mode`.

### Pipeline

- Events are appended to a PG outbox table `artifact_usage_events` in the same
  transaction as the triggering write where one exists. Reads, which have no
  write, are inserted best-effort.
- The daily job aggregates from `artifact_usage_events` (reads/refreshes) and
  existing tables.
- A worker kind `artifacts-usage-telemetry-flush` drains the outbox:
  - every minute, in batches of at most 100;
  - retries with jitter for 24 h;
  - redirects disabled;
  - after five consecutively exhausted batches it pauses, records the error
    and alerts admins through the existing admin-alert path, if there is one.
    Otherwise the error is only shown on the page.
- The outbox rows are kept for 30 days, then pruned by the daily job.
- Delivery is at-least-once and unordered; receivers dedupe by
  `agnes.event.id`.
- While telemetry is disabled, nothing is written to the outbox.

## Testing

**Reminders:**
- service rules (enforce, ranges, revision bump);
- scheduler phases at the boundaries (just before the window, inside it,
  downtime past the deadline sends only `expired`, a changed expiry drops the
  pending notice, exactly once);
- delivery per channel with fakes;
- the webhook `expiry` kind;
- the agent re-check.

**Telemetry:**
- config validation;
- vault header endpoints (write-only, presence GET, audit);
- the OTLP JSON shape against a golden file;
- the scope filter;
- identity on/off, and anonymous reads never carry identity;
- the read dedupe;
- the daily aggregate;
- flush retry/pause;
- the Send test endpoint;
- an e2e test against a local OTLP receiver in the demo stack, a tiny HTTP sink
  that records requests.

**Guards:**
- audit catalog/posture for the new routes;
- CLI/MCP coverage (MCP exempt for vault writes);
- OpenAPI snapshot;
- the changelog fragment.
