# Product events: usage reported from every instance

Request: Linear TEAG-453 (2026-10-16). Generalises the artifact usage
telemetry of
[`2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md`](2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md)
§2 to the whole product. Decision notes from the author are folded in; where
this document departs from them it says so.

## Goals

1. **One table of what people and agents do in Agnes, as metadata**, on every
   instance (`product_events`) and, where the operator turns reporting on, in
   one Keboola Storage table (`agnes_event`): weekly active people, chat,
   artifact and agent use, error rates, per company over time.
2. **One definition of "active person"**, stated as SQL, that the export and
   every later dashboard share.
3. **No manual setup per instance** for operator-run instances: the operator
   seeds the settings at provisioning; the instance reports from day one.
4. **The promise holds**: an instance sends nothing unless its operator turned
   reporting on; the content of a message, document, comment or query never
   leaves the instance.

## Non-goals

- Dashboards (Keboola side).
- Cost or token metrics (`llm_calls`, `usage_turns` keep them; events carry
  token counts in `attrs` only).
- The per-event detail of coding-agent sessions (every tool use inside a
  Claude Code or Codex session): that stays in `usage_events` /
  `usage_turns`. A session is one product event, `session.ended` (§1.2), and
  it counts toward the active person, because on a live instance the people
  who work with Agnes data from a coding agent on their own computer
  outnumber the chat users four to one (measured 2026-10-17: 434 people with
  coding-agent turns against 113 with a chat answer in one week on the
  largest instance).
- Telegram as a chat source: it is notifications only — no `Surface` value in
  `app/chat/types.py`, no `send_user_message` caller — so no chat event comes
  from it; `telegram` stays in `client_kind` only because audit rows carry it.
- Retiring the artifact usage telemetry's own OTLP export (follow-up).
- An admin page `/admin/product-events`; `/admin/server-config` and the CLI
  cover v1.
- Rewiring the admin dashboards that count users today (follow-up; §7 names
  them).

## Decisions

| Question | Decision |
|---|---|
| Name | **Product Event**; table and config section `product_events`. "Telemetry" and "usage event" are taken (GLOSSARY *Session Telemetry*, table `usage_events`). The Keboola-side table keeps the requested name `agnes_event`. |
| Source of events | One emitter, `src/product_events/emit.py::record`, called at each existing audit seam (§2). |
| Actor | `person_id` = first 16 hex of sha256 of the lower-cased, trimmed e-mail; `email_domain` beside it; `actor_kind` ∈ person / schedule / agent / system / anonymous. |
| Entry path | `client_kind`, the `src/audit_helpers.py::CLIENT_KINDS` vocabulary extended. The requested word "channel" is on the GLOSSARY *Avoid* list of *Chat Channel* ("Channel on its own"); the dashboard may still label it so. |
| MCP client | `client_name` from the `initialize` `clientInfo`, captured per credential; User-Agent as fallback; the `agnes mcp` stdio bridge posts its own tool-call summaries to `POST /api/me/product-events` (§9b). |
| Company | `crm_account_id` per instance from settings; per event from a domain map when one instance hosts several companies. |
| Sink | One admin-configured HTTPS endpoint, JSON array batches, vault-held secret, retry with backoff — the `artifact_usage_events` outbox mechanics. |
| Receiver | Keboola Stream (HTTP source → Storage table); pull through `GET /api/admin/product-events/export` stays supported. |
| Idempotency | `event_id` is deterministic from the source row; re-runs and the backfill never duplicate. |
| Active person | §7, one SQL statement over five signals (chat answer, artifact created or edited, own agent run, coding-agent session with a turn, own MCP tool call); `actor_kind='person'` only, so schedules, scripts and agent-driven calls never count. |
| Backend | Postgres-only (A3): on DuckDB the emitter is a no-op and the routes answer the typed `501 requires_postgres_backend`. |
| Switch | `product_events.enabled`, default off, `category="product"`, `effect="live"`. |

## 1. Event model

### 1.1 Columns

`product_events` on the instance; `agnes_event` on the Keboola side has the
same columns.

| column | type | meaning |
|---|---|---|
| `event_id` | text PK | `sha256(instance ‖ source_ref ‖ event)[:32]` over the canonical `source_ref` of §2, which the live seam and the backfill compute from the same thing; the same source row yields one row, ever |
| `occurred_at` | timestamptz | when it happened, UTC |
| `recorded_at` | timestamptz | when the row was written (backfill rows: much later than `occurred_at`) |
| `instance` | text | `product_events.instance_slug` (§4), default the host of `app/auth/public_url.py::public_base_url()` |
| `crm_account_id` | text null | `product_events.domain_accounts[email_domain]` when present, else `product_events.crm_account_id` |
| `person_id` | text null | `sha256(email.strip().lower())[:16]`; null when no person acted |
| `email_domain` | text null | the part after `@`, lower-cased |
| `actor_kind` | text | `person` / `schedule` / `agent` / `system` / `anonymous` |
| `section` | text | `users` / `chat` / `artifacts` / `agents` / `tools` / `sessions` / `system` |
| `event` | text | §1.2 |
| `client_kind` | text | `web` / `cli` / `mcp` / `slack` / `teams` / `telegram` / `api` / `scheduler` / `agent` / `broker` / `webhook` / `system` |
| `client_name` | text null | `claude_code` / `claude_ai` / `claude_desktop` / `cursor` / `codex` / `vscode` / `agnes_cli` / `other:<name>`; MCP and API calls only |
| `object_id` | text null | conversation id, artifact id, agent run id; for `user.*` events the subject's `person_id` hash, never the raw user id |
| `agent_slug` | text null | the agent profile involved |
| `tool_name` | text null | `tool.called` only |
| `duration_ms` | int null | |
| `ok` | bool null | live rows always set; `NULL` only on a backfill row whose source kept no outcome (an `mcp.tool_call` audit row written before 2026-09-08, when the audit gained `result`) — error rates divide by `ok IS NOT NULL` |
| `error_type` | text null | an exception class, an error code or an outcome word; never a message |
| `trigger` | text null | agents: `manual` / `chat` / `schedule` / `webhook` / `delegation` / `api` / `event` (the `agent_runs.trigger_kind` values) |
| `attrs` | jsonb | closed key list (§1.3) |
| `schema_version` | int | `1` |
| `sent_at` | timestamptz null | outbox: when the receiver acknowledged the batch |
| `attempts`, `next_attempt_at`, `last_error` | int / timestamptz / text | outbox state, as on `artifact_usage_events` |

### 1.2 Events

Every seam below is a one-call addition next to an existing audit write.
`ok` is `true` unless stated. `object_id` for chat is the `chat_sessions.id`.

| event | seam (file, function) | actor → `person_id`, `actor_kind` | `client_kind` | `object_id` | `ok` / `error_type` | `duration_ms` | `attrs` |
|---|---|---|---|---|---|---|---|
| `user.created` | `app/api/users.py::create_user` (beside the `user.create` audit); `app/auth/provisioning.py::ensure_user` on first sign-in (§9d) | the created user, `person` | request; `web` for SSO | the subject's `person_id` | — | — | `source` (`admin` / `auth.google` / `auth.microsoft` / `auth.sso` / `auth.email`) |
| `user.invited` | `app/api/users.py::create_user` (beside `user.invite`) | the invited user | request | the subject's `person_id` | — | — | `email_sent` |
| `user.activated` | where `app/auth/login_audit.py::ACCOUNT_ACTIVATED` is written (the invited-account password-setup handler) | the user | `web` | the subject's `person_id` | — | — | — |
| `user.deactivated` | `app/api/users.py::update_user` when `active` turns false (§9d) | the deactivated user; `attrs.by_admin` | request | the subject's `person_id` | — | — | `by_admin` (bool) |
| `chat.message_sent` | `app/chat/manager.py::ChatManager.send_user_message` (beside the `chat.user_message` audit) and the module-level forwarding twin at the second `chat.user_message` write | the sender | from `chat_sessions.surface`: `web`→`web`, `slack_dm`/`slack_thread`/`slack_routed`→`slack`, `teams_dm`→`teams`, `mcp`→`mcp`, `api`→`api` | chat id | — | — | `chat_surface`, `chars`, `turn_id` |
| `chat.answer_ended` | `app/chat/manager.py::ChatManager._pump_frames`, `done` branch, after `_note_turn_outcome` (§9a) | the person who asked: `_turn_actor_email(live, sender_email)` for the turn (a co-session participant is credited, not the owner), falling back to `live.user_email` | as above | chat id | `ok` = outcome `completed`; `error_type` = `live.turn_error_kind` or the outcome (`error` / `budget` / `cancelled`) | `done` time minus `LiveSession.turn_opened_at` (set by `_open_turn`) | `outcome`, `chat_surface`, `turn_id`, `first_token_ms` (time from the turn opening to its first token, when one arrived), `tokens_in`, `tokens_out`, `model` (from the turn's assistant frame when present); a `chat.message_sent` with no `chat.answer_ended` for its `turn_id` after 30 minutes gets one from the `product-events-unfinished-turns` job (behind the `product_events_unfinished_turns` rollout switch): `not_answered` when no non-interrupted assistant message exists, `error` when a model call of the turn failed, `completed` when the answer was saved but never recorded; a late real answer replaces it (upsert on the same `event_id`) |
| `chat.answer_rated` | `app/api/chat.py` feedback handler (beside the `chat.feedback` audit) | the rater | request | chat id | — | — | `verdict` (`up` / `down`), `turn_id` |
| `artifact.created` | `src/artifacts/service.py::ArtifactsService.create` — the service, not a route: the `artifact.create` audits sit in the route handlers (`app/api/artifacts.py`, `chat_session_files.py`, `collections.py`, `content_system_examples.py`) and one service-level emit covers all of them | the author; an agent author → `actor_kind='agent'`, `agent_slug` set, no person | request | artifact id | — | — | `data_mode` |
| `artifact.edited` | `ArtifactsService.submit_version` (the `artifact.version.submit` audit is in `app/api/artifacts.py`; the service emit covers every route) | the author | request | artifact id | — | — | `version_number`, `data_mode` |
| `artifact.opened` | `app/api/artifacts_reader.py::_record_read`, beside the `usage_telemetry.emit(EVENT_READ…)` call, for every artifact (§9g) | the reader, or `anonymous` with no person | `web` (reader page), `cli`/`agent` for a PAT or principal reader | artifact id | — | — | `route` (`page` / `raw` / `review`) |
| `artifact.shared` | `app/api/sharing.py::put_share_state`, beside its `artifact.share.update` audit — there is no service-level sharing method: the handler applies group grants through `set_shares` and the direct-person grants itself; the MCP `artifact_share`/`artifact_unshare` tools must reach the same function or emit beside their own audit | the sharer | request | artifact id | — | — | `share_kind` (`groups` / `people` / `public` / `password`), `groups_count`, `people_count` |
| `artifact.commented` | `ArtifactsService.create_comment` and `ArtifactsService.reply` | the author | request | artifact id | — | — | `comment_action` (`create` / `reply`) |
| `artifact.data_refreshed` | `src/artifacts/live_data.py::_emit_refresh` (gains `duration_ms` and `error_type` arguments) and the failure path of `app/worker/kinds.py::_run_artifacts_refresh` (§9f) | requester when a person, else `schedule` (`auto`) or `agent` | `scheduler` / request | artifact id | `ok` = every query succeeded; `error_type` = the exception class | measured around `refresh_shared` | `data_mode`, `auto` |
| `agent.run_ended` | the module-level `src/repositories/agent_runs_pg.py::close_run_row_on`, called with `conn` and the closed row it returns. The repository layer calls the emitter here, deliberately: it is the one funnel for every closing path, and the emitter resolves the person itself. The builder confirms the other closing paths reach it or calls the emitter beside them: `cancel_preamble_on` and `_close_reaped_run` (same file), the two `close_run_on` calls in `src/repositories/agent_job_protocol_pg.py`, and `src/personal_agent/batches.py` | `triggered_by_user_id` → `person`; else by `trigger_kind`: `schedule`→`schedule`, `delegation`→`agent`, `webhook`/`event`/other→`system` | by trigger: `chat`→the session surface, `api`→`api`, `schedule`→`scheduler`, `webhook`→`webhook`, `delegation`→`agent`, `manual`→request | run id | `ok` = status `succeeded`; `error_type` = `error_code`, or the terminal status (`failed` / `needs_attention` / `cancelled` / `expired`, `src/agent_runs.py::TERMINAL_STATUSES`) | `agent_runs.duration_ms` | `agent_id`, `status`, `tokens_in`, `tokens_out`, `cost_usd` |
| `agent.proposal_decided` | builder: `app/api/agent_builder.py::builder_turn` when `patch and payload.apply` (decision `approve`; §9e). memory: `app/api/agents_admin.py::update_agent_memory` (`PATCH …/memories/{id}`) with `action='approve'` on a `pending` note → `approve`; `delete_agent_memory` (`DELETE …/memories/{id}`) of a note whose status is `pending` → `reject`. `edit`, `restore`, `revert` and `undo` are not decisions; the writer's own auto-approve and `remove_note` in `app/api/me_memory.py` are not seams | the deciding person | request | agent id | — | — | `decision` (`approve` / `reject`), `kind` (`builder` / `memory`) |
| `tool.called` | `app/api/mcp/tools_generator.py::install_tool_call_audit._audited_call_tool`, in the `finally` beside the `mcp.tool_call` audit (both transports and the chat sandbox); stdio bridge calls through `POST /api/me/product-events` (§5, §9b) | the caller; `driven_by` set → `actor_kind='agent'`, `person_id` of the driver | `mcp` | `tool_name` | `ok` false on an exception or an error payload (§9c); `error_type` = exception class or `tool_error` | measured around the tool | `args_hash`, `driven_by` (hashed) |
| `session.ended` (section `sessions`) | the session processors, where a `usage_session_summary` row is written or updated for a coding-agent session (`services/session_processors/usage.py`; the row's `ended_at`, `user_id`/`username`) — one event per session, re-recorded under the same `event_id` when a later upload extends the session | the session's person (`user_id`, else the e-mail in `username`); a claimed owner with no account → no person, `system` | `cli`; `client_name` = `client_sessions.client` (`claude_code` / `codex`) when the session also arrived as telemetry, else `claude_code` | `session_id` | — | `active_seconds × 1000` | `turns` (`user_messages`), `tool_calls`, `tool_errors`, `mcp_calls`, `model`, `origin`, `tokens_in`, `tokens_out` |
| `product.test` (section `system`) | the `send-test` handler in `app/api/admin_product_events.py` (§5) | none, `system` | request | — | — | — | — |

Corporate-memory improvement proposals (`memory.proposal_decide`) are not
agent events and stay out. A builder proposal the person discards is not
observable on the server (the page keeps the proposal); only approvals are
recorded in v1.

### 1.3 Attribute keys

`src/product_events/schema.py` holds `EVENTS` (the table above as data: event
→ section, allowed `attrs` keys, value kinds) and `ATTR_KEYS`, their union:
`source`, `email_sent`, `by_admin`, `chat_surface`, `chars`, `outcome`, `turn_id`,
`tokens_in`, `tokens_out`, `cost_usd`, `model`, `verdict`, `data_mode`,
`version_number`, `route`, `share_kind`, `groups_count`, `people_count`,
`comment_action`, `auto`, `agent_id`, `status`, `decision`, `kind`,
`args_hash`, `driven_by`, `user_agent`, `turns`, `tool_calls`, `tool_errors`,
`mcp_calls`, `origin`, `reported_by`. `record` drops any other key and any
string value containing `@` or longer than 120 characters. A `scripts/verify_syncmap.py`
check over added lines (`check_product_event_attrs`) fails a `record(` call
whose literal `attrs` keys are outside `ATTR_KEYS`.

## 2. Emitter

`src/product_events/emit.py`:

```python
def record(event: str, *, actor=None, occurred_at=None, object_id=None, ok=True,
           error_type=None, duration_ms=None, agent_slug=None, tool_name=None,
           trigger=None, client_kind=None, client_name=None, attrs=None,
           source_ref: tuple[str, str] | None = None, conn=None) -> str | None
```

- Returns the `event_id` or `None`. Never raises: every failure is a
  `logger.warning` (copied from `src/artifacts/usage_telemetry.py::emit`).
- No-op when `switch_value("product_events")` is false or
  `src.repositories.use_pg()` is false.
- `actor` is a user dict, a `SessionPrincipal`/`AgentPrincipal`
  (`app/auth/session_principal.py`), the scheduler, an e-mail string or
  `None`: a user dict or e-mail → `person`; `is_human` (generalised from
  `usage_telemetry.is_human`) false → `agent` with the principal's agent slug;
  `SCHEDULER_USER_EMAIL` → `schedule`; `None` → `system`, or `anonymous` when
  the caller says so. A user with `kind != 'human'`, or an inactive store
  stub, never yields a person (§9h): `system`, no `person_id`.
- `client_kind` defaults to `src/audit_context.py::auto_client_kind()`, then
  `client_kind_from_user(actor)`; callers that know better pass it.
- `client_name` defaults to the MCP Client Name recorded for the current
  credential (§9b), else `None`.
- `instance` and `crm_account_id`: `get_value("product_events", …)` on every
  call.
- `source_ref=(table, key)` feeds `event_id` and is canonical per event, the
  same at the live seam and in the backfill: `chat.answer_ended`
  `("chat_turn", turn_id)`; `chat.message_sent` `("chat_message", message_id)`;
  `chat.answer_rated` `("chat_feedback", row id)` — a rating is mutable (one
  `chat_message_feedback` row per turn and rater, updated on a second
  submission), so this event upserts by `event_id` with `sent_at` reset, the
  same way `session.ended` does below; `agent.run_ended`
  `("agent_run", run_id)`; `artifact.created` `("artifact", id)`;
  `artifact.edited` `("artifact_version", f"{artifact_id}:{number}")`;
  `artifact.opened` `("artifact_read", f"{artifact_id}:{reader_key}:{15-minute bucket}")`
  with `reader_key` the `person_id` or `anon`; `artifact.commented`
  `("artifact_comment", thread or reply id)`; `artifact.shared`
  `("artifact_share", f"{artifact_id}:{share_generation}")`;
  `artifact.data_refreshed` `("artifact_refresh", f"{artifact_id}:{data_generation}:{attempt timestamp to the second}")`;
  `user.*` `("user", id)` per event; `session.ended`
  `("usage_session", session_file)` — the same key on every re-record, so a
  session extended by a later upload updates its row in place (the
  repository's `append` is an upsert on `event_id` for this event, resetting
  `sent_at` so the receiver gets the final figures, and the Keboola-side
  `DISTINCT ON (event_id)` keeps the latest by `recorded_at`); `agent.proposal_decided`
  `("agent_memory", memory_id)` or `("agent_builder", f"{agent_id}:{turn id}")`;
  `tool.called` `("tool_call", f"{person or credential_key}:{tool}:{perf-counter start ns}")`
  live and `("audit_log", id)` in the backfill, which is what the
  `live_since` rule of §8 exists for. A seam without a natural `source_ref`
  is a design error — add one; there is no fallback.
- With `conn` the row is written under a `SAVEPOINT` in the caller's
  transaction, as the artifact emitter does; without it, in its own.

`src/product_events/schema.py` (§1.3), `sink.py` (§4), `backfill.py` (§8),
`active.py` (§7) complete the package. `CLIENT_KINDS` in
`src/audit_helpers.py` gains `teams`, `api`, `webhook`.

## 3. Storage

- Alembic revision `0331_product_events` (`Revises: 0330_pa_notices`;
  `migrations/HEAD`, `migrations/shipped/0331_product_events`, run
  `python3 scripts/dev/renumber_migration.py` after a `main` sync) creates
  `product_events` (§1.1) with indexes `(sent_at, next_attempt_at)`,
  `(occurred_at)`, `(person_id, occurred_at)`, `(event, occurred_at)`, and
  `mcp_client_names(credential_key text PK, client_name, client_version,
  user_agent, first_seen_at, last_seen_at)` (§9b).
- Models in `src/models/product_events.py`, registered in
  `src/models/__init__.py` (the registry) next to `src.models.artifacts`.
- Repository `src/repositories/product_events_pg.py::ProductEventsPgRepository`,
  registered PG-only in `src/repositories/__init__.py::_REGISTRY` as
  `"product_events"` with a `product_events_repo()` factory. Its outbox
  methods (`append`, `claim`, `has_due`, `mark_sent`, `defer`, `drop`,
  `prune`, `state`, `set_state`, `record_failure`, `record_rejected`,
  `claim_probe`) are copies of `src/repositories/artifacts_pg.py`
  `append_usage_event` … `claim_usage_telemetry_probe` with the table swapped
  — copied, not shared, because the artifact outbox is to be retired, and
  the PR description says so; plus `counts_since`, `export_rows`,
  `upsert_client_name`, `client_name_for`.
- Delivery state: one row in `product_events_state`, the shape of
  `artifact_usage_telemetry_state` plus `live_since timestamptz null` (set
  when the switch is first turned on; §8) and `last_flush_at timestamptz
  null` (§5 `delivery`), same revision.
- Retention: the daily `product-events-prune` job deletes sent and unsent
  rows older than `retention_days` (unsent ones audited
  `product_events.dropped` with the count).
- Backfill rows are ordinary rows with `sent_at NULL` and flow through the
  sink.

## 4. Sink

Settings, section `product_events`, all live (`_SECTION_BASELINE_EFFECT["product_events"] = "live"` in `app/api/admin.py`; the section becomes editable through the switch, so no `_STATIC_EDITABLE_SECTIONS` entry; fields declared in `_KNOWN_FIELDS["product_events"]`; a `_validate_product_events_section` called next to `_validate_support_section` in the server-config `POST` handler):

| key | kind | default | validation |
|---|---|---|---|
| `enabled` | `bool` (the `Switch`, `app/switches.py`, `config_keys=("product_events","enabled")`, `env_var=""`, `category="product"`, `effect="live"`, `editable=True`, description says Postgres-only and what is sent) | `false` | |
| `endpoint` | `string` | `""` | `https` only, `app/chat/webhook_delivery.py::validate_and_resolve` at save and at every send |
| `instance_slug` | `string` | `""` → host of `public_base_url()`; when that is unconfigured too (it falls back to `localhost:8000`) the sink sends nothing and `status` answers `delivery: "stalled"`, `reason: "instance_slug_missing"` — the fleet seeds the slug, so no instance ever reports as `localhost` | `^[a-z0-9][a-z0-9-]{0,62}$` |
| `crm_account_id` | `string` | `""` | |
| `domain_accounts` | `map` (`key_kind="string"`, `value_kind="string"`, like `ai.vertex.model_regions`) | `{}` | keys lower-cased domains |
| `include_person` | `bool` | `true` | |
| `batch_size` | `int` | `200` | 1–1000 |
| `flush_interval_s` | `int` | `300` | 60–3600 |
| `retention_days` | `int` | `90` | 7–365 |

Secrets, vault rows read on every send:

- `product_events/auth_header` — one `Name: value` line, validated with
  `validate_headers` (generalised out of `usage_telemetry.py` into
  `src/product_events/sink.py`, the artifact module importing it from there).
- `product_events/endpoint_secret` — appended to `endpoint` as the last path
  segment when set, for receivers whose source URL carries its secret
  (Keboola Stream, §6). The status endpoint shows the host only.

Wire format: `POST <endpoint>[/<endpoint_secret>]`, `Content-Type:
application/json`, headers `X-Agnes-Instance: <slug>`,
`X-Agnes-Schema-Version: 1`, plus the vault header. Body: a JSON array of at
most `batch_size` events, each the columns of §1.1 except the outbox columns,
timestamps ISO-8601 UTC, `person_id`, `email_domain`, the `object_id` of
`user.*` events and `attrs.driven_by` nulled when `include_person` is false
(re-read immediately before the send, as the artifact flush does with
identity; `export` applies the same rule):

```json
[{"event_id":"3f9c…","occurred_at":"2026-10-16T09:12:03.412Z","recorded_at":"2026-10-16T09:12:03.420Z",
  "instance":"example-prod","crm_account_id":"001…","person_id":"9a1f0c2b7d3e4f50","email_domain":"example.com",
  "actor_kind":"person","section":"chat","event":"chat.answer_ended","client_kind":"web","client_name":null,
  "object_id":"c1d2…","agent_slug":null,"tool_name":null,"duration_ms":18340,"ok":true,"error_type":null,
  "trigger":null,"attrs":{"outcome":"completed","chat_surface":"web","turn_id":"t7…","tokens_in":4210,"tokens_out":612,"model":"claude-sonnet-5"},
  "schema_version":1}]
```

JSON rows rather than OTLP because the receiver writes rows into a table and
OTLP would need a collector between; the artifact telemetry keeps its OTLP
export. The HTTP client is `usage_telemetry._post_otlp` moved to
`sink.py::post_json` (resolve-and-pin, no redirects, bounded read, the webhook
timeout) and imported back by the artifact module.

Delivery (`sink.py::flush`, a copy of `usage_telemetry.flush` without the
daily-summary and `events` branches): first re-read the switch and do
nothing when `enabled` is off — the switch gates delivery as well as
recording, so turning reporting off stops queued rows from leaving (they stay
until `retention_days` prunes them, and `status` shows them as `queued`); the
admin's `send-test` is the only send allowed while off. Then claim a batch under a lease; 2xx →
`mark_sent`; 4xx → `drop`, audited `product_events.rejected` (count, status);
5xx or a network error → `defer` with exponential backoff and jitter
(`_backoff_seconds`, copied); five consecutive exhausted batches pause the
flush, one probe batch an hour while paused, a config save or a passing test
resumes. `product_events.flush` is audited with `{sent, deferred, dropped}`
only when something was sent or dropped.

Jobs (`app/worker/kinds.py::register_kind`, `LIGHT_LANE`; scheduler rows in
`services/scheduler/__main__.py` beside `artifacts-usage-telemetry-flush`;
`JOB_POSTURE` `job.run`): `product-events-flush` every `flush_interval_s`,
`product-events-prune` daily, `product-events-backfill` on demand (§8). No
daily summary: the receiver aggregates. All three are worker jobs the
scheduler enqueues through `/api/jobs` and never runs inline, so an instance
without the light worker lane records events but sends nothing; `status`
says so (§5 `delivery`), and the rollout verifies it (§12).

## 5. Admin API and CLI

`app/api/admin_product_events.py`, router prefix `/api/admin/product-events`,
every route `Depends(require_admin)`, the vault routes shaped after
`app/api/admin_slack_secrets.py` but auditing through `log_safe`:

| method, path | body / query → answer | audit action (`src/audit_events.py` `CATALOG`) | posture (`src/audit_posture.py`) |
|---|---|---|---|
| `GET …/status` | `{enabled, endpoint_host, auth_header_set, endpoint_secret_set, instance, crm_account_id, queued, oldest_pending_at, last_flush_at, last_success_at, last_error, paused, rejected, delivery, reason, counts_24h: {event: n}}`; `delivery` is `"ok"`, or `"stalled"` with `reason: "no_worker"` when the oldest pending event is older than 2 × `flush_interval_s` and no flush ran since it was queued | `product_events.status.read` | `READ_POSTURE` |
| `POST …/send-test` | `sink.send_test()` builds one synthetic `product.test` payload (`actor_kind='system'`, `event_id = sha256(instance ‖ "product.test" ‖ uuid4)[:32]`, no person) and posts it straight to the receiver — it never goes through `record` and never touches the outbox, which is why it works while `enabled` is off; answers `{status_code, ok, error, duration_ms}`; 20 per admin per hour (`QuotaExceeded`, as the artifact test) | `product_events.test` | `POSTURE` |
| `GET …/export?since&until&format=csv\|ndjson` | streams rows (same columns as the wire format), `format` default `ndjson`; `include_person` applied | `product_events.export` | `READ_POSTURE` (returns another user's data) |
| `POST …/backfill?since&until` | enqueues `product-events-backfill` (§8), answers `202 {job_id}`; `409 backfill_running` while one is queued or running; `422` when `until` is later than `live_since` | `product_events.backfill` | `POSTURE` |
| `GET …/auth-header` | `{has_value}` | `product_events.auth_header.read` | `READ_POSTURE` |
| `PUT …/auth-header` | `{value}` → `204`; `400` empty, `422` not a safe header line, `409 vault_key_not_configured` | `product_events.auth_header.set` | `POSTURE` |
| `DELETE …/auth-header` | `204` | `product_events.auth_header.clear` | `POSTURE` |
| `GET\|PUT\|DELETE …/endpoint-secret` | as the auth header; `422` when the value is not a single URL path segment | `product_events.endpoint_secret.read\|set\|clear` | as above |
| `POST /api/me/product-events` (gate `app/auth/dependencies.py::get_current_user`: the signed-in user or a PAT) | `{event: "tool.called", tool_name, ok, error_type, duration_ms, client_name, client_version}` → `204`; the server stamps `occurred_at = recorded_at = now()` (a client-supplied time is ignored, so a report cannot be placed in another week), caps `duration_ms` at one hour, fixes the person, `client_kind='mcp'`, `section` and `attrs.reported_by='client'`; nothing free-form leaves the instance: `tool_name` must be a tool the server's MCP registry (`app/api/mcp/`) serves or one of the stdio bridge's own local tools (`pull`, `query_local`, `snapshot_create`, … — the list in `cli/mcp/server.py`, which the server imports since the CLI ships in the same image) else `422 unknown_tool`, `error_type` must be one of `tool_error` / `timeout` / `cancelled` / `transport_error` / `other` else it becomes `other`, `client_name` and `client_version` go through `schema.py::normalise_client` (the closed name map, version `^[0-9A-Za-z.+-]{1,32}$`, anything else dropped), `ok` is a boolean; any other `event` → `422`; 2000 per user per hour (`QuotaExceeded`, `429`); the stdio bridge's own channel (§9b). There is deliberately no "recent server activity" check: several bridge tools (`query_local`, `snapshot_list`, `disk_info`) never contact the server, so such a gate would drop their reports after a quarter hour of local work — and it is not needed, because a client-reported call is only ever usage detail: it never counts toward the active person (§7), carries no free text, and cannot be dated into another week | `product_events.client_record` (cataloged) | `POSTURE` `exempt:noise`, as the artifact reader views — no row per call |

`POST /api/admin/server-config` keeps its `instance_config.update` action; a
save that touches the section calls `sink.resume()`.

CLI, `cli/commands/admin_product_events.py`, mounted as `agnes admin
product-events`: `status [--json]`, `send-test`, `export [--since --until
--format --json]`, `backfill --since [--until]`, `auth-header set|clear|status`,
`endpoint-secret set|clear|status` (`--json` per the command-UX standard,
precedent `cli/commands/admin_artifacts.py`). Secrets are read with the hidden-prompt-or-stdin helper of
`cli/commands/admin_artifacts.py::_read_headers_value`, never from argv.

Sync-map obligations (CONTRIBUTING.md): a section in `docs/api-reference.md`
in that file's format (``### `/api/admin/product-events` — Product events``
with one bullet per route); `_EXEMPT` entries in
`tests/test_documentation_api_triple_surface.py` — the vault `PUT`/`DELETE`
routes under the "admin credential-provisioning writes" standing exemption,
the presence `GET`s and `status` under "operator security-posture
diagnostics", `send-test` and `backfill` under "admin credential-provisioning
writes" with the reasoning the file gives for
`/api/admin/artifacts/usage-telemetry/test` and `store-probe` (an operator
action exercising the provisioned credential; `backfill` re-emits in bulk),
and `export` MCP-exempt by design as a bulk, admin-only pull of other users'
data, the reasoning the file gives for `/api/admin/conversations/corpus` and
the usage export (no MCP tool for any route); the OpenAPI snapshot;
`_PG_ONLY_ROUTE_EXEMPTIONS` naming `product_events_repo()` as PG-only, in
`tests/db_pg/test_get_status_parity_sweep.py` for the `GET`s and in
`tests/db_pg/test_mutation_status_parity_sweep.py` for `POST …/send-test` and
`POST …/backfill` (precedent `POST /api/admin/artifacts/usage-telemetry/test`);
`POST /api/me/product-events` in `_EXEMPT` on both counts — no CLI command,
because it is the bridge's own call from `cli/mcp/server.py`, and no MCP
tool, because it is the agent-facing write channel of the bridge itself;
a `changelog.d/product-events.md` fragment; the user page (§11).

## 6. Receiver and the instance list

**Keboola Stream.** Keboola's Data Streams
(<https://developers.keboola.com/integrate/data-streams/overview/> and
<https://help.keboola.com/storage/data-streams/tutorial/>, checked
2026-10-16) take event data straight into Storage: an HTTP source is a
generic webhook endpoint accepting any JSON body by `POST`; every request is
one record; a sink (up to 20 per source) writes a Storage table through
column mappings of kind `id`, `datetime`, `ip`, `headers`, `body` (the whole
body), `path` (one JSON field) or `template` (Jsonnet); import to the table
runs when a condition is met — time 30 s to 24 h (default 1 min), size
100 B to 500 MB (default 50 MB), or count 1 to 10 million (default 50 000).
The pages state no request body limit, so the sink defaults to 200 events per
request and splits a body over 1 MiB. The source URL carries its secret as
the last path segment, hence `product_events/endpoint_secret`; a header
credential is not documented — when one is accepted, the admin sets
`auth_header` instead. The exact limits are on the Stream API reference
(<https://stream.keboola.com/v1/documentation/>); the builder checks them on
the real source before the fleet seeds it.

One request is one Stream record: a sink with columns `id`, `datetime`,
`headers` (for `X-Agnes-Instance`) and `body` lands the JSON array in a
staging table. A Keboola-side transformation flattens it into
`in.c-agnes.agnes_event`, one row per element, `DISTINCT ON (event_id)`,
which also absorbs at-least-once delivery and backfill replays; it runs
daily, which is the requested refresh. The alternative — one event per
request, mapped straight to columns by `path` with no transformation — was
rejected: a backfill of a few hundred thousand events would be as many
requests, and a generic receiver gets a batch either way. The request's
owner registers `agnes_event` in the Keboola Agnes instance beside
`kbc_mcp_event` (`server_only`, `materialized`). The requested column names
map as: `channel` → `client_kind`, `client` → `client_name`, `user id` →
`person_id`, `agent name` → `agent_slug`, `duration` → `duration_ms`,
`ok / error` → `ok`, `time` → `occurred_at`.

**Fallback (path B).** A scheduled Keboola job (Generic Extractor) pulls
`GET /api/admin/product-events/export?since=` from each instance with an
admin PAT. Secondary, not primary: a PAT per instance to issue and rotate,
instances behind customer networks are unreachable from Keboola, and the PAT
can read everything.

**`agnes_instance`**, a hand-maintained Storage table owned by the request's
owner, seeded by Keboola: `instance`, `display_name`, `operator`
(`keboola-fleet` / `keboola-internal` / `customer`), `crm_account_id`,
`crm_account_name`, `segment` (`free` / `internal` / `trial` / `paying`),
`go_live_date`, `status` (`active` / `retired`), `notes`. The full seed,
customer rows included, is delivered with the request as the
`agnes_instance.csv` handed to its owner and is not kept in this repository;
the rows below are the Keboola-operated ones plus the shape of a customer
row:

| instance | operator | crm_account_id | account | segment |
|---|---|---|---|---|
| keboola-prod | keboola-internal | 0011t00000Gs6BSAAZ | Keboola Czech s.r.o. | internal (go-live 2026-05-26, earlier history exists) |
| keboola-dev | keboola-internal | 0011t00000Gs6BSAAZ | Keboola Czech s.r.o. | internal |
| `<customer-instance>` | customer or keboola-fleet | `<crm account id>` | `<account>` | trial / paying |
| csu-demo, edelbrock-demo, kaide, najlos-02, monika-apps, evgeniia-agents, l1-support, pentest-01, qa-baseline, rc-qa, zs-test | keboola-fleet | — | — | internal or free |

Long run: the fleet repository carries `crm_account_id` and `segment` per
instance file and seeds `product_events.crm_account_id`; `agnes_instance` is
generated from it plus a hand list for non-fleet instances.

## 7. Active person

One rule, in `src/product_events/active.py::is_active_week(events)` for the
instance and as the view the Keboola side builds:

```sql
SELECT instance,
       to_char(occurred_at AT TIME ZONE 'UTC', 'IYYY-IW') AS iso_week,
       COUNT(DISTINCT person_id)                          AS active_people
FROM agnes_event
WHERE actor_kind = 'person' AND person_id IS NOT NULL
  AND (   (event = 'chat.answer_ended' AND ok)
       OR  event IN ('artifact.created', 'artifact.edited')
       OR (event = 'agent.run_ended' AND ok AND trigger IN ('manual', 'chat', 'api'))
       OR (event = 'session.ended' AND (attrs->>'turns')::int >= 1)
       OR (event = 'tool.called' AND coalesce(attrs->>'reported_by', 'server') = 'server'))
GROUP BY 1, 2;
```

A person is active in a week when they got an answer in chat, created or
edited an artifact, had an agent run they started finish without error,
worked with Agnes in a coding agent on their own computer (a session with at
least one turn), or called an Agnes MCP tool themselves as the server saw it
(a call the stdio bridge reported about itself is counted as usage but never
makes anyone active, since a client can say anything). The request's
wording named the first three only; the last two were added after the
one-off export measured the gap on the largest instance (113 people by the
first three against 468 by all five in the same week — the coding-agent
sessions alone covered 434). The first three remain derivable as a stricter
reading. `actor_kind <> 'person'` never counts, which is what keeps
schedules, scripts, service accounts and agent-driven tool calls out;
`chat.message_sent` alone never counts (no answer); a schedule run started by
hand (`trigger='schedule'` with a person) does not count.

It supersedes (rewired in a follow-up): DAU as distinct `usage_events.username`
per day (`src/repositories/usage_pg.py::summary_dau`); adoption as distinct
`COALESCE(user_id, username)` over `usage_session_summary` (same file);
reports as "≥ 1 `usage_events` row" (`app/api/admin_reports.py`); activity
today as distinct `audit_log.user_id` since midnight
(`src/repositories/audit_pg.py::active_users_since`, scheduler included); the
observability KPI's people excluding scheduler/system (`audit_pg.py::kpis`);
and the `source='server'` rows `usage_repo().emit_server_event` writes into
`usage_events` (`chat.message`, `chat.next_action.accept`,
`sync.pull_started`, `sync.pull_completed`, `memory_domain.view`, the stack
events) — an earlier partial attempt at the same thing. Those writers stay in
this change; the export is the reference from now on.

## 8. Backfill

`src/product_events/backfill.py::run(since, until)` runs the same event
builders as the live seams over history, in paged windows, writing through
the repository with the deterministic `event_id` over the canonical
`source_ref` (§2), so a re-run is a no-op. Two rules keep live and backfill
rows apart: the shared `source_ref`, and `product_events_state.live_since`,
set the first time the switch turns on — the backfill writes only rows with
`occurred_at < live_since`; an admin's `until` may lower that bound, never
raise it (`422`). `POST /api/admin/product-events/backfill` enqueues it; the
job holds a lease.

| source table | events | derivable | not derivable |
|---|---|---|---|
| `users` (`kind='human'`) | `user.created` (`created_at`), `user.invited` (`setup_token_created`), `user.deactivated` (`deactivated_at`, `by_admin` from `deactivated_by`) | person, domain | `client_kind` (`web`), `user.activated` before the audit row exists |
| `audit_log` `account_activated` | `user.activated` | person via `user_id` | as far as `audit.retention_days` kept |
| `chat_messages` + `llm_calls` (+ `chat_turns` where present) | `chat.message_sent` per user message; `chat.answer_ended` per `turn_id`: ok when an assistant message exists and no `llm_calls` row of the turn has `status='error'`, `error_type` from `llm_calls.error_type`; `duration_ms` = assistant `created_at` − user `created_at`; `tokens_*`, `model` from the assistant row | person from the turn's user message `sender_email` (the participant in a co-session), else `chat_sessions.user_email`; `client_kind` from `surface` | interrupted/stopped outcomes before `chat_turns` |
| `chat_message_feedback` | `chat.answer_rated` | person via `user_id` | — |
| `artifacts` | `artifact.created` (`created_at`, `owner_user_id` / `created_by_agent_id`) | person or agent | — |
| `artifact_versions` (`number > 1`, `finalized_at`) | `artifact.edited` | author | — |
| `artifact_events` (`kind` share) | `artifact.shared` | actor | `share_kind` detail |
| `artifact_comment_threads`, `_replies` | `artifact.commented` | author | — |
| `artifact_reads`, `artifact_usage_events` (reads) | `artifact.opened` | reader where recorded | opens before readership or telemetry was on |
| `agent_runs` | `agent.run_ended` (every column) | all | — |
| `usage_session_summary` (+ `client_sessions.client` by `session_id`) | `session.ended` per `session_file` (`ended_at`, `user_id` or the e-mail in `username`, `active_seconds`, `user_messages`, `tool_calls`, `tool_errors`, `mcp_calls`, `primary_model`, `origin`) | all | `client_name` for sessions that arrived only as an upload (defaults to `claude_code`) |
| `audit_log` `mcp.tool_call` | `tool.called` (`params.tool`, `result`, `duration_ms`, `driven_by`), `source_ref=("audit_log", id)` — distinct from the live key, hence the `live_since` bound; `ok` is `NULL` for rows with no `result` and no `params.status` (written before the audit carried a result, 2026-09-08) | person, `client_kind='mcp'` | `client_name`, error payloads (§9c) |
| not backfillable | `agent.proposal_decided`, `artifact.data_refreshed` failures and durations, `client_name` | | |

The one-off export delivered to the request's owner is this logic as SQL
against one instance's Postgres.

## 9. Cleanup included in the change

a. **Chat outcome on every turn.** `chat.answer_ended` is emitted from
   `ChatManager._pump_frames` (`done` branch), independent of the
   `chat_durable_turns` switch (`app/chat/durable_turns.py`), which keeps
   gating `chat_turns` only.
b. **MCP Client Name.** `clientInfo` is captured nowhere today, and the
   streamable transport runs `stateless_http=True` (`app/api/mcp_streamable.py`),
   so the SDK's `ServerSession.client_params` is empty at tool-call time. A
   small ASGI middleware around both MCP sub-apps (`mcp_streamable.py`,
   `app/api/mcp_http.py`) reads a `POST` body of at most 64 KiB and, when the
   JSON-RPC `method` is `initialize`, upserts `mcp_client_names` keyed by
   `credential_key` with `clientInfo.name`/`version` and the `User-Agent`.
   The key is not the token hash: `oauth:<client_id>:<user_id>` for an
   Agnes-issued OAuth access token (`oauth_access_tokens.client_id` and
   `subject`; tokens live eight hours and refresh,
   `app/auth/mcp_oauth.py::_ACCESS_TOKEN_TTL`, the `client_id` survives) and
   `pat:<sha256(token)>` for a PAT. `record` derives the same key from the
   current credential (`mcp_http._current_token` or `get_access_token()`);
   the `mcp.tool_call` audit gains `params.client`.
   `schema.py::normalise_client` maps names (`claude-code`→`claude_code`,
   Claude web→`claude_ai`, `Claude Desktop`→`claude_desktop`, `cursor`,
   `codex`, `vscode`, else `other:<name>`); the User-Agent is used when
   `clientInfo` is absent, and `tool.called` always carries the raw
   `User-Agent` (first 120 characters) in `attrs.user_agent`, as
   `kbc_mcp_event.http_user_agent` does, so a client the map does not know
   can still be told apart later. The stdio bridge `cli/mcp/server.py` reads the
   host's `clientInfo` from its own session (`ctx.session.client_params`) and,
   after each tool returns, posts one summary to `POST /api/me/product-events`
   (§5) fire-and-forget: it never blocks the tool and retries at most once.
   The existing `X-Agnes-Client` header stays untouched — it carries the
   literal `mcp` that `app/api/issues.py::_surface` depends on — and
   `AuditFallbackMiddleware` is not involved (it acts only when a request
   wrote no audit row, `app/middleware/audit_fallback.py`).
c. **Error payloads are errors.** `_audited_call_tool` sets
   `result='error:tool_error'` when the tool returned a mapping with an
   `error` key or a result with `isError`; the event follows.
d. **Users.** `ensure_user` writes `user.create` through `log_safe` (new
   `params.source`); `update_user` writes `user.deactivate` / `user.activate`
   instead of `user.update` for the `active` change — `user.` is in
   `src/audit_events.py::DYNAMIC_ACTION_PREFIXES`, so no `CATALOG` entry, but
   the posture declarations are still made.
e. **Proposal decisions.** `builder_turn` writes `agent.builder.proposal_decided`
   (new `CATALOG` entry, `params.decision='approve'`) when it applies a patch;
   the memory decisions of §1.2 ride the existing audits of
   `update_agent_memory` and `delete_agent_memory`.
f. **Data refresh.** `_emit_refresh` is also called from the failure path of
   `_run_artifacts_refresh`, with `ok=false`, the exception class and the
   measured duration; the artifact telemetry record gets the same.
g. **Opens for every artifact** through `_record_read`, anonymous reads with no
   person, the existing 15-minute `(artifact, reader)` dedupe folded into
   `event_id`.
h. **Stubs never act.** `record` treats `users.kind != 'human'` and inactive
   store stubs as `system`, and so does the backfill wherever it resolves a
   person by e-mail (`chat_sessions.user_email`, `chat_messages.sender_email`):
   the system accounts (`scheduler`, `semantic-drafter`, the memory runners)
   own hundreds of API chat sessions on a live instance and would otherwise
   count as one very active person.

## 10. Privacy

- Hashed, never raw: `person_id` is a 64-bit prefix of a salt-less hash of the
  e-mail, so one person is one id across instances. A known e-mail can be
  hashed and matched: accepted, because the receiver is the operator's own
  warehouse and `include_person=false` removes `person_id` and `email_domain`
  from what leaves (and from `export`).
- No content: no prompt, message, title, comment, query, file name or raw
  user id. `attrs` keys are closed (§1.3) and guarded in CI.
- `https` only, SSRF-guarded, no redirects; secrets in the vault, never in a
  setting, a log or an audit row; the status answers hosts and presence only.
- Audit actions, all cataloged and declared: `product_events.flush`,
  `product_events.rejected`, `product_events.dropped`, `product_events.test`,
  `product_events.export`, `product_events.backfill`,
  `product_events.status.read`, `product_events.auth_header.read|set|clear`,
  `product_events.endpoint_secret.read|set|clear`,
  `product_events.client_record`, plus `agent.builder.proposal_decided` and,
  under the `user.` dynamic prefix, `user.deactivate` and `user.activate`.

## 11. Documentation, glossary and model changes

**Shipped promises.** `app/agnes_features/pages/governance.md` *Runs where
you decide*: replace "with no usage beacon." with "and sends no usage data
unless the operator turns usage reporting on, to a destination they choose."
`docs/on-prem-deployment.md`, the paragraph "**No telemetry, no phone-home, no
licence check.**": replace "the only optional outbound telemetry is OTLP
traces, off unless you set an endpoint." with "the only optional outbound
telemetry is OTLP traces and product-event reporting (`product_events`), both
off unless you set an endpoint." Appendix A gains the row:

| Product-event receiver (`product_events.endpoint`) | only when `product_events.enabled` is on: batches of usage metadata (no content; person ids hashed, or none with `include_person: false`) every `flush_interval_s` from the worker, plus an admin's *Send test* from the API | Leave the switch off (the default). An on-prem instance can instead let its own warehouse pull `GET /api/admin/product-events/export`. |

**User documentation.** New page `app/user_docs/usage-reporting.md` with
front matter `requires: product_events` (a `product_events` gate added to
`app/documentation.py::FEATURE_GATES`, reading the switch) and
`section: Help and privacy` (one of `SECTIONS` in that file): what a product event is,
the event list, that person ids are hashed and content never leaves, where an
admin sees the status, and the `include_person` setting.
`docs/feature-flags.md` gains the switch's row.

**Glossary changes** — `GLOSSARY.md`, new area after *## Usage*:

```
## Usage Reporting

What an instance reports about how it is used, when its operator turns reporting on.

**Product Event**:
One thing a person or an agent did in Agnes, kept as metadata: what, when, by whom (a hashed id and an e-mail domain), through which client, on what object, how long it took and whether it succeeded. Never the content of a message, document, comment or query.
_Avoid_: telemetry (that is how coding-agent sessions arrive), usage event (the session telemetry table), analytics event, beacon, tracking

**Active Person**:
A person who, in one ISO week, got at least one answer in chat, created or edited an artifact, had an agent run they started finish without error, worked with Agnes in a coding agent on their own computer, or called an Agnes MCP tool themselves. A schedule, a script, a service account or an agent acting on its own never makes anyone active.
_Avoid_: active user, DAU/WAU (as a definition), engaged user

**Instance (as reported)**:
The name an instance gives itself in every product event (`product_events.instance_slug`): the fleet slug, or the public host name when none is set. One instance belongs to one CRM account unless a domain map says otherwise.
_Avoid_: deployment, environment, tenant

**Usage Receiver**:
The HTTPS destination an operator configures for product events, such as a Keboola Stream source. The instance sends nothing to it until reporting is turned on.
_Avoid_: collector (that is the OTLP endpoint), sink (the outbox's own word)

**MCP Client Name**:
The name and version an MCP client declares in its `initialize` request, kept per credential so the tool calls that follow can say which client made them; the HTTP User-Agent stands in when a client declares none.
_Avoid_: client identity (that is a coding-agent client's account id in session telemetry), user agent (one source of it, not the term)
```

**C4 model** (`docs/c4/README.md`; then `python3 scripts/c4.py generate`):
component `apiProductEvents` (emitter library, admin routes, MCP
client-name capture) in `docs/c4/l3/api/components.dsl`;
`wkProductEventsJobs` (flush, prune, backfill) in
`docs/c4/l3/worker/components.dsl`; outside system `usageReceiver` (tag
`Vendor`) in `docs/c4/model/external-systems.dsl`; relationships
`apiProductEvents -> appState … "SQL"`, `apiProductEvents -> usageReceiver
"Test send" "HTTPS"`, `wkProductEventsJobs -> usageReceiver "Product events
as JSON batches" "HTTPS"`, `wkProductEventsJobs -> appState … "SQL"`, the
chat, artifacts, agents, MCP and identity components `-> apiProductEvents
"Records product events" "in-process"`, and L1 `agnes -> usageReceiver`.

## 12. Rollout

1. Merge; the switch is off everywhere.
2. Keboola side: Stream source and sink, the flattening transformation,
   `agnes_event` and `agnes_instance`; register `agnes_event` in the Keboola
   Agnes instance.
3. Fleet instances: the fleet repository seeds `product_events.{enabled,
   endpoint, instance_slug, crm_account_id}` into each instance's
   `instance.yaml` and the vault rows through the admin API at provisioning,
   so a new instance reports from first boot; existing ones on the next fleet
   apply, then `POST …/backfill`.
4. Keboola's own instances: the same through their private infra repository,
   then backfill.
5. A customer instance: turned on only by agreement with the customer, by its
   admin or by Keboola where it operates the instance and the agreement
   allows, `include_person` as the customer decides; backfill likewise.
6. Verify per instance: `agnes admin product-events send-test`, then `status`
   shows `delivery: ok`, `last_success_at` and a falling `queued` (`stalled`
   with `no_worker` means the light worker lane is not running — every fleet
   instance runs it); on the Keboola side the §7 query returns the current
   week.

## 13. Testing

Verified by running it: `send-test` against a local HTTP sink, one chat turn,
one artifact publish and one MCP call on a dev instance, then `export` and the
§7 query. New tests, each with its CLAUDE.md exception:

- `tests/db_pg/test_product_events_api.py` — basic coverage of the new
  feature: status, the vault `PUT`/`GET`/`DELETE` presence contract, `send-test`
  against a fake receiver, `export` applying `include_person`, `backfill`
  answering `202` then `409`.
- `tests/test_product_events_schema.py` — security property: an `attrs` key
  outside `ATTR_KEYS` and a value containing an e-mail are dropped by `record`
  and never reach the row, and the wire payload carries no `person_id` with
  `include_person` off. The refusal at review time is `verify_syncmap.py`'s
  check (§1.3), not the emitter.
- `tests/test_product_events_backfill.py` — non-obvious logic: the builders over
  a seeded history produce the §8 rows and a second run adds none
  (`event_id` idempotency).
- `tests/test_product_events_active.py` — non-obvious logic: `is_active_week`
  against the §7 rule at its boundaries (an answer with `ok=false`, a schedule
  run by hand, a tool call alone, an anonymous read).
- `tests/test_mcp_client_name.py` — basic coverage: an `initialize` through
  the streamable transport stores the MCP Client Name and the next
  `tools/call` event carries `client_name`.

Existing whole-surface guards cover the rest: audit catalog and posture,
triple-surface and API-docs coverage, the parity sweeps, the C4 check, the
changelog fragment, `verify_syncmap.py`.

## Open points

Each with the chosen default:

- Turning reporting on for a customer-operated instance: by agreement with the
  customer, asked once; default off until then.
- `chat.message_sent` beside `chat.answer_ended`: kept (cheap, requested).
- Cadence: continuous through Stream; the Keboola side may materialise daily.
- Stream credential shape: the secret path segment is designed for; a header
  works too if the service accepts one. Verify on the real source before the
  fleet seeds it.
- Column name `client_kind` instead of the requested "channel": decided for
  the glossary reason; the dashboard labels it as it likes.

## Follow-ups

- Route the five existing active-user definitions and the `source='server'`
  `usage_events` writers to `product_events`; then retire `emit_server_event`.
- Retire the artifact telemetry's OTLP export once the product-event stream
  carries the same records.
- Builder rejections: a server-side proposal record so `reject` is observable.
- Serve `product_events` through `connectors/internal/access.py` as
  `agnes_product_events` for in-instance analysis.
- Fleet repository: `crm_account_id` and `segment` per instance file; generate
  `agnes_instance` from it.

## What is left to the builder

- The `account_activated` writer: find by the audit action, emit beside it.
- The `_KNOWN_FIELDS` hints, the switch description and the user page text.
- The Stream request-size behaviour on the real source (split threshold).
- The C4 descriptions and the five relationship lines in the words of the
  model.
- The changelog fragment and the PR description naming each test's exception.

## Implementation notes

Where the implementation (PR #4799, plan
[`2026-10-18-product-events-plan.md`](../plans/2026-10-18-product-events-plan.md))
departs from the text above, and why:

- **§2 `record` signature** gains `actor_kind` (names the kind when `actor`
  is `None`: `schedule` / `agent` / `system` / `anonymous`), `upsert` (the
  `session.ended` and `chat.answer_rated` re-records) and `ok: bool | None`
  (the backfill's unknown outcome). An upsert that changes nothing returns
  `None` and leaves `sent_at` alone. A principal actor with no stamped request
  context defaults to `client_kind='agent'`.
- **§3 revision id** is `0360_product_events` (0331 and 0354 were taken on
  `main` while the branch was open). `mcp_client_names` rows are pruned with
  `retention_days` by the same job as the outbox.
- **§4 flush**: HTTP 401 and 403 from the receiver are deferred and counted
  toward the pause like a 5xx, because they mean a wrong or rotated
  credential and dropping the batch would lose valid events; 408 and 429
  likewise; every other 4xx drops as written. `product_events.endpoint`
  refuses a URL with credentials, a query string or a fragment (a receiver
  secret is the vault row). `_KNOWN_FIELDS["product_events"]` declares
  `enabled` too (a registry guard requires it). `status` answers
  `delivery: "stalled", reason: "disabled"` while the switch is off and rows
  are queued.
- **§5 `POST /api/me/product-events`** lives in `app/api/me_product_events.py`
  (router `/api/me`). A client-reported `client_name` outside the closed map
  is dropped (no `other:<name>` on that path; the server-observed capture
  keeps `other:<name>`); the normalised `client_version` is kept only on
  `mcp_client_names` for the caller's credential. `POST …/backfill` answers
  `422 not_live_yet` while `live_since` is NULL; the first flush that finds
  `live_since` NULL also sets it. The two hourly quotas count on the
  existing `artifact_counters` table. The endpoint secret must be 8 to 128
  characters so the send-error scrub always covers it. The vault
  `PUT`/`DELETE` routes and the `/api/me` route are also listed in the
  mutation parity sweep's Postgres-only exemptions, because every route
  resolves `product_events_repo()`.
- **§9b MCP Client Name capture** acts only on the MCP transport paths, takes
  the first `Authorization` header (as the SDK does), re-resolves the token
  before writing and runs only while the switch is on; the `mcp.tool_call`
  audit therefore carries `params.client` only on a reporting instance.
- **§1.2 `session.ended`** is emitted from both writers of
  `usage_session_summary`: the upload processor and
  `src/session_telemetry/projection.py` (store-held sessions), through one
  helper, `src/product_events/sessions.py`.
- **§1.2 `artifact.shared`** is recorded only when the share state changed
  and at least one group or person remains; `share_kind` is `groups` or
  `people` on this route. The backfill keys it by `artifact_id:actor:second`
  because `share_generation` cannot be recovered from history, so a live and
  a backfilled row for the same share differ in `event_id` (bounded by
  `live_since`, as `tool.called` is).
- **§1.2 `chat.answer_ended`** uses the turn's ratcheted outcome; a `done`
  with no noted outcome records nothing.
- **§13** `tests/test_product_events_backfill.py` lives under `tests/db_pg/`.
