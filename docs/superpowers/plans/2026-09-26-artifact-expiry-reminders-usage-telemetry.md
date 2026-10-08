# Artifact expiry reminders + workspace usage telemetry — Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development. Steps are TDD: failing test → implement → green → commit.

**Goal:** Remind owners (and optionally editors) before and at artifact expiry through existing channels. Export workspace artifact usage to one OTLP/HTTP logs endpoint.

**Architecture:**
- **Storage.** New Postgres-only columns and two outbox tables.
- **Reminders.** A 15-minute scheduler job writes `(artifact, expiry_revision, phase)` notices exactly once. Delivery reuses the direct-share transports, the artifact webhooks (new kind `expiry`) and the watch agent path.
- **Telemetry.** Write paths append rows to `artifact_usage_events`. A minute-level flush job posts OTLP/HTTP JSON log batches, and a daily job adds per-artifact summaries.

**Spec:** `docs/superpowers/specs/2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md` (binding).

## Global Constraints

- **Storage.** Postgres-only (A3). One Alembic migration, `0168_artifact_expiry_reminders` (down_revision `0167_artifact_user_grants`). It is recorded in `migrations/shipped_revision_ids.txt`, and new tables are added to the PK map in `scripts/migrate_duckdb_to_pg/__init__.py` when they are non-`id` PK.
- **Configuration.**
  - New non-secret settings are keys in the `artifacts` section, read via `get_value` / `artifacts_config()` on every call, and editable in `/admin/server-config` (`_KNOWN_FIELDS`, `_PARTIAL_SECTION_LEAVES['artifacts']`).
  - The telemetry auth headers are a vault secret (`system_secrets_repo()`, `artifacts/usage_telemetry_headers`) behind a write-only admin endpoint (pattern: `app/api/admin_slack_secrets.py`, audited through `log_safe`).
  - No env vars.
- **Routes.** Every new route is registered in the audit catalog/posture; CLI coverage is added, or an `_EXEMPT` entry for vault writes.
- **Content.** Nothing leaves the instance except the attributes listed in the spec. Identity attributes appear only when `include_identity` is on and the actor is a signed-in user.
- **Egress.** Outbound HTTP uses the webhook SSRF guard (`app.chat.webhook_delivery.validate_and_resolve`), https only, with no redirects.
- **Changelog.** One `changelog.d/artifact-expiry-reminders-telemetry.md` fragment (`### Added`).
- **Tests.** Run with the venv active. PG tests use pgserver.

---

### Task 1: Schema

- Migration `0168`:
  - `artifacts.expiry_reminder_days int NULL`, CHECK `0..365`;
  - `artifacts.expiry_remind_editors bool NOT NULL DEFAULT false`;
  - `artifacts.expiry_reminder_agent_id text NULL`;
  - `artifacts.expiry_revision int NOT NULL DEFAULT 0`;
  - table `artifact_expiry_notices`:
    - columns: `id` uuid PK, `artifact_id` FK cascade, `expiry_revision` int, `phase` text CHECK `expiring|expired`, `created_at`, `delivered_at` NULL, `last_error` NULL;
    - UNIQUE `(artifact_id, expiry_revision, phase)`;
  - table `artifact_usage_events`:
    - columns: `id` uuid PK, `event_name` text, `artifact_id` text (no FK: events outlive deletes), `data_mode` text, `occurred_at` timestamptz, `attributes` jsonb, `sent_at` NULL, `attempts` int default 0, `next_attempt_at`, `last_error`;
    - index on `(sent_at, next_attempt_at)`, and index on `(artifact_id, occurred_at)`.
- Models go in `src/models/artifacts.py`.
- Repo methods on `ArtifactsPgRepository`:
  - `insert_expiry_notice(conn, artifact_id, revision, phase) -> bool` (False on conflict);
  - `pending_expiry_notices(limit)`;
  - `mark_expiry_notice(conn, id, delivered: bool, error)`;
  - `append_usage_event(conn | None, event_name, artifact_id, data_mode, occurred_at, attributes) -> str` (the event id);
  - `due_usage_events(limit, now)`;
  - `mark_usage_events_sent(ids)`;
  - `defer_usage_events(ids, error, next_at)`;
  - `prune_usage_events(before)`;
  - `usage_counts_for_day(day) -> list[dict]`.
- The new columns are added to `_PUB_COLS` / `_SETTINGS_WHITELIST`.
- Tests: `tests/db_pg/test_artifact_reminders_telemetry_pg.py` and `tests/db_pg/test_alembic_0168_*.py`.

### Task 2: Reminder settings (service, config, API/CLI/MCP, Lifecycle UI)

- Config: `artifacts_config()` gains `expiry_reminders_default_days` (14) and `expiry_reminders_enforce` (False). Both are editable live in `/admin/server-config` and validated.
- Service `effective_reminder_days(artifact) -> int`:
  - 0 means off;
  - with enforce on, the instance default;
  - otherwise the artifact value, or the instance default when NULL.
- Settings fields `expiry_reminder_days` (NULL = default, 0 = off, 1–365), `expiry_remind_editors` and `expiry_reminder_agent_id`:
  - With enforce on, changing the day count answers `409 expiry_reminder_enforced`.
  - The agent must be one the owner may run; otherwise `422 invalid_reminder_agent`.
  - Every change of `expires_at`, of status to or from final, or of the reminder days bumps `expiry_revision` in the same transaction.
- Surfaces:
  - API PATCH and `ArtifactOut` (including `effective_expiry_reminder_days` and `expiry_reminder_enforced`);
  - CLI `agnes artifact settings --remind-days N|off|default --remind-editors/--no-remind-editors --remind-agent SLUG|none`;
  - MCP `artifact_settings`.
- Lifecycle panel: the controls under *Valid until*, disabled with an explanation when enforced, plus the sentence "Expiry marks the content as out of date; it does not remove access or stop live data." The panel gets an anchor `#lifecycle` that focuses the date field.
- The OpenAPI snapshot is regenerated (`info.version` stays as on main).

### Task 3: Reminder scheduler and delivery

- Worker kind `artifacts-expiry-reminders` (`app/worker/kinds_artifact_expiry.py`), with a scheduler registry row every 15 min (`services/scheduler/__main__.py::build_jobs`).
- Scan final artifacts with `expires_at`: phases per spec, `insert_expiry_notice` per phase, and only `expired` when already past the deadline.
- Delivery of each pending notice:
  - Re-read the artifact. Drop the notice (`delivered_at` set, `last_error='stale'`) when the revision changed, the artifact is no longer final, or the reminder is now off.
  - Recipients: the owner, plus editors (manage level: direct and group grants) when `expiry_remind_editors`.
  - Channels:
    - email, Telegram and Slack via the transports in `src/artifacts/share_notify.py` (refactor out a shared sender if needed);
    - artifact URL webhooks subscribed to the new kind `expiry` (extend the allowed events and the webhook form checkbox "Expiry"; body `kinds: ["expiry.expiring"|"expiry.expired"]` plus `expires_at` and `expiry_revision`);
    - the chosen agent, through the watch agent-run path, re-checking that the owner may still run it.
  - Copy: "“{title}” expires on {date}" / "“{title}” expired on {date}", with the link "Review expiry" → `{main}/artifacts/{id}#lifecycle`. HTML is escaped.
  - A failed channel is logged and does not block the others.
- Tests:
  - the phase boundaries: before the window, inside, the last day, past the deadline after downtime, and a revision change drops the notice;
  - exactly once;
  - each channel with fakes;
  - the webhook kind;
  - the agent re-check.

### Task 4: Telemetry configuration, secret, test endpoint, admin section

- Config: `artifacts_config()` gains `usage_telemetry` with `enabled` (False), `endpoint` (''), `scope` (`all`), `include_identity` (False) and `events` (True). All are editable live in `/admin/server-config` and validated: the endpoint is an https URL, and the scope is one of `all|live|static`.
- Vault: `artifacts/usage_telemetry_headers` (`k1=v1,k2=v2`).
  - `PUT` / `DELETE` / presence-only `GET` at `/api/admin/artifacts/usage-telemetry/headers`, `require_admin`, audited without the value.
  - CLI `agnes admin artifacts telemetry-headers set|clear|status`.
  - An MCP `_EXEMPT` entry.
- `src/artifacts/usage_telemetry.py` (shared with Task 5):
  - `build_otlp_payload(records, resource) -> dict`: OTLP 1.x JSON `resourceLogs` / `scopeLogs` / `logRecords` with typed `AnyValue` attributes;
  - `send_batch(payload) -> dict`: SSRF-guarded POST with the vault headers, no redirects, 10 s timeout.
- `POST /api/admin/artifacts/usage-telemetry/test` (admin) sends one synthetic record and returns `{status_code, ok, error, duration_ms}`. It is rate limited to 20 per hour per admin.
- `GET /api/admin/artifacts/usage-telemetry/status` returns `{enabled, endpoint_host, headers_set, backlog, oldest_pending_at, last_success_at, last_error, paused}`.
- The admin page `/admin/server-config` artifacts section shows the fields, header set/clear, Send test and the status.
- Tests: validation, the vault endpoints (write-only, audit), the test endpoint with a fake sender, the status shape, and the OTLP JSON golden shape.

### Task 5: Telemetry emission, flush and daily summary

- `usage_telemetry.emit(event_name, artifact, *, actor=None, attributes=None, conn=None)`: a no-op unless enabled; applies the scope and the events toggle; adds identity (`user.id`, `user.email`, `user.full_name`) only when `include_identity` is on and the actor is a signed-in human; calls `append_usage_event`.
- Hooks (event names per the spec table):
  - read: the reader host's recorded open, with its own 15-minute dedupe per `(artifact, user|anon-key)` independent of `readership_enabled`;
  - version publish, head change and delete;
  - comment create, reply and status change;
  - the sharing PUT commit;
  - lifecycle: status/expiry change and the Task 3 phases;
  - live-data refresh completion.
- Each hook is one call, and a failure never breaks the triggering request.
- Worker kinds:
  - `artifacts-usage-telemetry-flush`, every minute: batches of up to 100; exponential backoff with jitter up to 24 h; pauses after 5 consecutive exhausted batches (status shows paused; resumes when the config is saved or a test succeeds).
  - `artifacts-usage-daily`, at 00:15 UTC: for the previous UTC day, one `agnes.artifact.usage.daily` record per active artifact with counts per spec (with identity: the list of user emails); also prunes events older than 30 days.
- Tests:
  - scope and identity rules; anonymous reads never carry identity;
  - the dedupe;
  - the golden payload;
  - flush retry, pause and resume;
  - the daily aggregate over fixture events;
  - each hook emits exactly one event.

### Task 6: End-to-end check, docs, changelog, test scenario

- Add a tiny OTLP sink service to `tests/e2e/artifacts/docker-compose.yml` that stores POST bodies and serves them back at `GET /received`. The SSRF guard requires https to a public address, so for the local stack use or add the guard's existing test/dev allowance. Never weaken production behaviour, and document it.
- `docs/artifacts.md` gets the sections "Expiry reminders" and "Workspace usage telemetry". Also update `config/instance.yaml.example` and the changelog fragment.
- Write `docs/superpowers/plans/2026-09-26-artifact-expiry-reminders-usage-telemetry-test-scenario.md`, a step-by-step manual test for the product owner on the local stack.
