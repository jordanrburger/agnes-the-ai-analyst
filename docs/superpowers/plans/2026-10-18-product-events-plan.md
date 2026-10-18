# Product Events Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. In this repository the plan is executed by `/agnes-build` (decompose → `agnes-builder` per task in its own worktree → `agnes-integrator` → `/agnes-review`).

**Goal:** Every instance keeps one `product_events` table of what people and agents do (metadata only), and, when its operator turns reporting on, sends it in JSON batches to one HTTPS receiver; one SQL definition of "active person"; a backfill from existing tables.

**Architecture:** One emitter (`src/product_events/emit.py::record`) called at the existing audit seams writes rows with a deterministic `event_id` into a Postgres-only outbox; a worker job flushes batches to an admin-configured endpoint with the artifact usage-telemetry outbox mechanics (claim, backoff, pause, probe); an admin API, a CLI and a user page expose status, test, export, backfill and two vault secrets. A small ASGI middleware captures the MCP client name at `initialize`.

**Tech Stack:** FastAPI, SQLAlchemy Core + Alembic (Postgres only), Typer CLI, httpx, the existing `app/switches.py` / `/admin/server-config` / vault seams.

**Spec:** [`docs/superpowers/specs/2026-10-16-agnes-usage-events-design.md`](../specs/2026-10-16-agnes-usage-events-design.md) at commit `092da60a98` (2026-10-18, after the review of PR #4705) — the source of truth; section numbers below (§) refer to it. Read it whole before any task. Where this plan and the spec disagree, the spec wins unless the *Deviations* section below names the point.

## Global Constraints

- Postgres-only app state (A3): no `src/db.py` step, no DuckDB sibling; on DuckDB the emitter is a no-op and every route answers the typed `501 requires_postgres_backend` through `product_events_repo()`.
- No comments in added or changed lines (any language); the why goes in the PR description.
- Configuration only as `instance.yaml` keys of section `product_events` read on every call through `get_value("product_events", key, default=...)`; secrets only as vault rows `product_events/auth_header` and `product_events/endpoint_secret` read on every send. No environment variable, Terraform variable or `.env` line.
- Nothing that identifies a customer or instance in shipped files (`app/`, `src/`, `cli/`, `config/`, `changelog.d/`); placeholders only (`example.com`, `<instance>`).
- Exactly one changelog fragment, `changelog.d/product-events.md` (Task 8); no edit to `CHANGELOG.md`.
- New tests: only the five of §13, each named with its CLAUDE.md exception in the PR body. No other test file is created; an existing test broken by an intended change is updated or deleted, never duplicated.
- Values pinned by the spec: `event_id = sha256(instance ‖ table ‖ key ‖ event)[:32]` (join with `\x1f`); `person_id = sha256(email.strip().lower())[:16]`; `schema_version = 1`; `attrs` keys closed to `ATTR_KEYS` (§1.3, 32 keys incl. `reported_by`), a string value with `@` or longer than 120 characters is dropped; the `object_id` of every `user.*` event is the subject's `person_id`, never the raw user id; the switch gates delivery as well as recording (a flush while it is off sends nothing; `send-test` is the only send allowed while off and never touches the outbox); with `include_person=false` the flush and the export null `person_id`, `email_domain`, the `object_id` of `user.*` events and `attrs.driven_by`; an instance with no `instance_slug` and an unconfigured public URL (the `localhost:8000` fallback) sends nothing and reports `delivery: "stalled", reason: "instance_slug_missing"`; a client-reported `tool.called` (`attrs.reported_by = "client"`) never counts toward the active person; switch `product_events` default `false`, `category="product"`, `effect="live"`, `env_var=""`, `editable=True`; `endpoint` https only through `app/chat/webhook_delivery.py::validate_and_resolve`; `instance_slug` `^[a-z0-9][a-z0-9-]{0,62}$`, default the host of `public_base_url()`; `batch_size` 1–1000 default 200; `flush_interval_s` 60–3600 default 300; `retention_days` 7–365 default 90; `include_person` default `true`; wire headers `X-Agnes-Instance`, `X-Agnes-Schema-Version: 1`; body split over 1 MiB; 20 send-tests per admin per hour; 2000 client records per user per hour; 15-minute read bucket; pause after 5 exhausted batches, one probe per hour while paused.
- The artifact usage telemetry keeps working: `src/artifacts/usage_telemetry.py` keeps every public name (`validate_headers`, `InvalidHeaders`, `_post_otlp`, `send_batch`, `flush`, `run_daily`) and its tests stay green; the two helpers it now imports from `src/product_events/sink.py` are re-exported under the old names.
- Local verification per task: `python3 scripts/verify_syncmap.py`, the guards and test files the diff touches, `.venv/bin/pytest tests/ connectors/ --lane impacted -n 4 -q` at most; never the whole suite (CI runs it).

## Review Focus

Inputs the spec implies but §13 does not name; each gets its test in the owning task:

1. The receiver answers 4xx → the batch is dropped and audited `product_events.rejected`; 5xx → deferred with backoff; the fifth consecutive exhausted batch pauses the flush. (Task 4's API test, `test_flush_drops_on_4xx_and_defers_on_5xx`.)
2. `status` reports `delivery: "stalled", reason: "no_worker"` when the oldest pending event is older than 2 × `flush_interval_s` and no flush ran since it was queued — the only signal an instance without the light worker lane gives. (Task 4, `test_status_reports_stalled_without_worker`.)
3. `endpoint_secret` is appended as the last path segment and never appears in `status`, logs or audit rows; `status` shows the host only. (Task 4, `test_status_hides_endpoint_secret_and_shows_host`.)
4. A `session.ended` re-record for the same `session_file` with more turns updates the row in place and resets `sent_at`, so the receiver gets the final figures once more. (Task 7, `test_session_ended_rerecord_updates_in_place`.)
5. An MCP tool that returns an error payload (`{"error": ...}` or `isError`) without raising is recorded `ok=false`, `error_type="tool_error"`. (Task 6, `test_tool_error_payload_is_not_ok`.)

## Deviations from the spec (decided here, reported in the PR)

- `record` gains three parameters the spec's signature lacks: `actor_kind: str | None = None` (names the kind when `actor` is `None`: `schedule` / `agent` / `system` / `anonymous`; default `system`), `upsert: bool = False` (the `session.ended` re-record), and `ok` is `bool | None` (the backfill's unknown outcome, §1.1).
- `POST /api/me/product-events` lives in its own module `app/api/me_product_events.py` (router prefix `/api/me`), not in the admin module whose prefix is `/api/admin/product-events`.
- `tests/test_product_events_backfill.py` lives under `tests/db_pg/` because its builders run SQL against real tables; the four other test paths are as the spec names them.
- The two hourly quotas count on the existing `artifact_counters` table through `artifacts_repo().bump_counter` (scopes `product_events_test`, `product_events_client_record`) rather than a new table.
- `POST …/backfill` answers `422 {"error": "not_live_yet"}` while `product_events_state.live_since` is NULL (the spec defines the bound only once reporting was turned on).
- `live_since` is also set by the first flush that finds it NULL, so an instance enabled from the base `instance.yaml` (no admin save) still gets the bound.

## Task dependency graph (for the decomposer)

```
1 storage ──► 2 emitter+schema ──► 3 sink+settings+jobs ──► 4 admin API+me+CLI
                          │                              └► 8 docs (needs the switch name)
                          ├► 5 seams A (chat, users, artifacts)
                          ├► 6 seams B (agents, MCP, sessions)
                          └► 7 active + backfill
```

Task 1 is the one migration task. Shared files and who owns each line: `src/audit_events.py` (Task 2 only — every new `CATALOG` entry, one labelled section), `src/audit_posture.py` (`JOB_POSTURE` Task 3; `POSTURE`/`READ_POSTURE` Task 4), `app/worker/kinds.py` (Task 3 registers kinds and handlers; Task 5 edits only `_run_artifacts_refresh`), `app/main.py` (Task 4 only), `app/api/admin.py` (Task 3 only), `app/documentation.py` (Task 8 only), `tests/snapshots/openapi.json` + `web/src/api/schema.d.ts` (Task 4 only).

---

### Task 1: Storage — revision, models, PG-only repository

**Files:**
- Create: `migrations/versions/<NNNN>_product_events.py`, `migrations/shipped/<NNNN>_product_events` (empty), `src/models/product_events.py`, `src/repositories/product_events_pg.py`
- Modify: `migrations/HEAD` (→ `<NNNN>_product_events`), `src/models/__init__.py` (import the three models next to `src.models.artifacts`), `src/repositories/__init__.py` (`_REGISTRY["product_events"]`, `product_events_repo()`, `__all__`)

**Interfaces:**
- Consumes: `src/repositories/artifacts_pg.py` lines 2322–2850 (the outbox methods to copy with the table swapped), `migrations/versions/0330_pa_notices.py` (file shape), `src/models/artifacts.py::ArtifactUsageEvent` / `ArtifactUsageTelemetryState` (column shape).
- Produces: `ProductEventsPgRepository(engine)` with:
  - `append(row: dict, *, conn=None, upsert: bool = False) -> str | None` — `INSERT … ON CONFLICT (event_id) DO NOTHING RETURNING event_id` (returns `None` when the row existed); with `upsert=True` `DO UPDATE SET` every non-outbox column plus `recorded_at = current_timestamp, sent_at = NULL, attempts = 0, next_attempt_at = NULL, last_error = NULL`. `row` keys are the §1.1 columns except the outbox ones; `attrs` is JSON-encoded by the repository.
  - `claim(*, limit: int, now: datetime, lease_s: int) -> list[dict]`, `has_due(*, now) -> bool`, `mark_sent(ids) -> None`, `defer(ids, *, error: str, next_at: datetime) -> None`, `drop(ids, *, error: str) -> None` — copies of `claim_usage_events` … `drop_usage_events` over `product_events`, ordered by `(occurred_at, event_id)`.
  - `prune(*, before: datetime) -> dict` → `{"sent": n, "unsent": m}` (two `DELETE … RETURNING` counts over `occurred_at < before`).
  - `backlog() -> dict` → `{"count": int, "oldest_pending_at": datetime | None}` (`MIN(recorded_at) WHERE sent_at IS NULL`).
  - `state() -> dict` with keys `last_success_at, last_error, paused, consecutive_exhausted_batches, rejected_records, live_since, last_flush_at` (defaults when the row is missing), `set_state(*, last_success_at=None, last_error=None, paused=None, consecutive_exhausted_batches=None, clear_error=False, live_since=None, last_flush_at=None) -> dict` — upsert on `id='default'`; `live_since` is written as `COALESCE(product_events_state.live_since, EXCLUDED.live_since)` (never overwritten once set); `record_failure(*, error, pause_after) -> dict`, `record_rejected(*, count, error) -> dict`, `claim_probe(*, now, interval_s) -> bool` — copies of the artifact state methods.
  - `counts_since(since: datetime) -> dict[str, int]` (event → rows with `recorded_at >= since`).
  - `export_rows(*, since: datetime, until: datetime) -> Iterator[dict]` — server-side cursor (`execution_options(stream_results=True)`, `yield_per(500)`), `occurred_at >= since AND occurred_at < until`, ordered by `(occurred_at, event_id)`, every non-outbox column, `attrs` decoded.
  - `upsert_client_name(*, credential_key: str, client_name: str | None, client_version: str | None, user_agent: str | None, now: datetime) -> None` (`first_seen_at` kept, `last_seen_at = now`), `client_name_for(credential_key: str) -> dict | None` (`{client_name, client_version, user_agent}`).
  - `engine` attribute (the quota counter in Task 4 opens a transaction on `artifacts_repo().engine`, not this one; `engine` is exposed for tests).
  - Factory `src.repositories.product_events_repo() -> Any` (PG-only; `RequiresPostgresBackend` on DuckDB).

- [ ] **Step 1: Write the revision `<NNNN>_product_events`** — `down_revision` = the synced base head (`0353_channel_msg_mentions` today), idempotent like 0330 (`if "product_events" in table names: return`). Tables:
  - `product_events`: `event_id String PK`; `occurred_at TS(tz) NOT NULL`; `recorded_at TS(tz) NOT NULL DEFAULT CURRENT_TIMESTAMP`; `instance String NOT NULL`; `crm_account_id String`; `person_id String`; `email_domain String`; `actor_kind String NOT NULL`; `section String NOT NULL`; `event String NOT NULL`; `client_kind String NOT NULL`; `client_name String`; `object_id String`; `agent_slug String`; `tool_name String`; `duration_ms BigInteger`; `ok Boolean`; `error_type String`; `trigger String`; `attrs JSONB NOT NULL DEFAULT '{}'`; `schema_version Integer NOT NULL DEFAULT 1`; `sent_at TS(tz)`; `attempts Integer NOT NULL DEFAULT 0`; `next_attempt_at TS(tz)`; `last_error Text`. Indexes `ix_product_events_sent_next (sent_at, next_attempt_at)`, `ix_product_events_occurred (occurred_at)`, `ix_product_events_person_occurred (person_id, occurred_at)`, `ix_product_events_event_occurred (event, occurred_at)`.
  - `product_events_state`: `id String PK`, `last_success_at TS(tz)`, `last_error Text`, `paused Boolean NOT NULL DEFAULT false`, `consecutive_exhausted_batches Integer NOT NULL DEFAULT 0`, `rejected_records BigInteger NOT NULL DEFAULT 0`, `live_since TS(tz)`, `last_flush_at TS(tz)`, `updated_at TS(tz) NOT NULL DEFAULT CURRENT_TIMESTAMP`; seed one row `id='default'`.
  - `mcp_client_names`: `credential_key String PK`, `client_name String`, `client_version String`, `user_agent String`, `first_seen_at TS(tz) NOT NULL`, `last_seen_at TS(tz) NOT NULL`.
  - `downgrade` drops the three tables. Write `migrations/HEAD` and the empty shipped marker.
- [ ] **Step 2: Write the models** `ProductEvent`, `ProductEventsState`, `McpClientName` in `src/models/product_events.py` (same columns, `JSONB` for `attrs`) and import them in `src/models/__init__.py`.
- [ ] **Step 3: Write `src/repositories/product_events_pg.py`** with the interface above; register `"product_events": {PG: ("src.repositories.product_events_pg", "ProductEventsPgRepository")}` in `_REGISTRY` next to `"artifacts"`, add `def product_events_repo() -> Any: return _build("product_events")` and the name to `__all__`.
- [ ] **Step 4: Verify** — `python3 scripts/verify_syncmap.py` (clean: HEAD and the shipped marker move together); `.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py tests/test_db_schema_version_frozen.py -q` → all pass; then `.venv/bin/pytest tests/ connectors/ --lane impacted -n 4 -q` → pass (the Alembic-head and models-match guards are in that lane).
- [ ] **Step 5: Commit** — `git add migrations/ src/models/product_events.py src/models/__init__.py src/repositories/product_events_pg.py src/repositories/__init__.py && git commit -m "feat(product-events): outbox tables, models and PG-only repository (0331)"`.

---

### Task 2: Emitter, event schema, client-name helpers, audit catalog, `verify_syncmap` check

**Files:**
- Create: `src/product_events/__init__.py`, `src/product_events/schema.py`, `src/product_events/emit.py`, `src/product_events/client_names.py`
- Modify: `src/audit_helpers.py:32` (`CLIENT_KINDS` += `"teams", "api", "webhook"`), `src/audit_events.py` (`CATALOG`, one new section at the bottom), `scripts/verify_syncmap.py` (`check_product_event_attrs`, wired in `collect_findings` beside `check_scope_flags`)
- Test: `tests/test_product_events_schema.py` (§13 — security property)

**Interfaces:**
- Consumes: Task 1's repository; `src/artifacts/usage_telemetry.py::is_human` (generalise, do not import); `src/audit_context.py::auto_client_kind`, `src/audit_helpers.py::client_kind_from_user`; `app/auth/session_principal.py` (`SessionPrincipal`, `AgentPrincipal`, `DataAppViewerPrincipal`, `PRINCIPAL_TYPES`); `app/artifacts/access.py::human_id`; `app/auth/scheduler_token.py::SCHEDULER_USER_EMAIL`; `app/switches.py::switch_value`; `app/instance_config.py::get_value`; `app/auth/public_url.py::public_base_url`; `app/auth/mcp_oauth.py::AGNES_PAT_CLIENT_ID`; `src/repositories.oauth_clients_repo().get_access_token(token)`; `app/api/mcp_http.py::_current_token`; `mcp.server.auth.middleware.auth_context.get_access_token`.
- Produces (every later task uses these names):
  - `schema.py`: `SCHEMA_VERSION = 1`; `SECTIONS`, `ACTOR_KINDS`, `CLIENT_KINDS` tuples (§1.1 values); `EventSpec(section: str, attrs: frozenset[str])`; `EVENTS: dict[str, EventSpec]` — the §1.2 table as data (every event of the table incl. `session.ended` → `sessions`, `product.test` → `system`; `tool.called` allows `reported_by`); `ATTR_KEYS = frozenset({...})` written as a **literal set of string constants** (the `verify_syncmap` check reads it with `ast`, not by import), the 32 keys of §1.3; `MAX_ATTR_CHARS = 120`; `CLIENT_ERROR_TYPES = ("tool_error", "timeout", "cancelled", "transport_error", "other")`; `normalise_client_version(version: str | None) -> str | None` (`^[0-9A-Za-z.+-]{1,32}$`, else `None`); `clean_attrs(event: str, attrs: Mapping | None) -> dict` (keeps only the event's allowed keys; drops a value that is a `str` containing `@` or longer than 120; keeps `str | int | float | bool | None`, anything else dropped); `normalise_client(name: str | None, user_agent: str | None = None) -> str | None` (`claude-code`/`claude_code`/`Claude Code` → `claude_code`; names containing `claude.ai`/`claude-web`/`claude_ai` → `claude_ai`; `Claude Desktop` → `claude_desktop`; `cursor`, `codex`, `vscode`/`Visual Studio Code` → `vscode`; `agnes`/`agnes-cli` → `agnes_cli`; any other name → `other:<name lower, ≤60 chars, no @>`; `None` name → the same mapping over `user_agent`, else `None`); `client_kind_for_surface(surface: str) -> str` (`web→web`, `slack_dm|slack_thread|slack_routed→slack`, `teams_dm→teams`, `mcp→mcp`, `api→api`, else `web`).
  - `emit.py`: `record(event: str, *, actor: Any = None, actor_kind: str | None = None, occurred_at: datetime | None = None, object_id: str | None = None, ok: bool | None = True, error_type: str | None = None, duration_ms: int | None = None, agent_slug: str | None = None, tool_name: str | None = None, trigger: str | None = None, client_kind: str | None = None, client_name: str | None = None, attrs: Mapping | None = None, source_ref: tuple[str, str] | None = None, conn: Any = None, upsert: bool = False) -> str | None`; `enabled() -> bool` (`switch_value("product_events")` and `use_pg()`); `person_id_for(email: str) -> str`; `email_domain_for(email: str) -> str | None`; `event_id_for(instance: str, source_ref: tuple[str, str], event: str) -> str`; `ResolvedActor(actor_kind: str, person_id: str | None, email_domain: str | None, agent_slug: str | None)` and `resolve_actor(actor: Any, *, actor_kind: str | None = None) -> ResolvedActor`; `is_person(user: Mapping) -> bool` (`user.get("kind", "human") == "human"`); `instance_slug() -> str`; `crm_account_for(email_domain: str | None) -> str | None` (`domain_accounts[email_domain]` else `crm_account_id`, `None` when empty); `current_client_name() -> str | None`; `_repo()` (module-level indirection so tests can replace it).
  - `client_names.py`: `credential_key_for_token(raw: str) -> str` (`oauth_clients_repo().get_access_token(raw)` row → `f"oauth:{row['client_id']}:{row['subject']}"`, else `f"pat:{sha256(raw).hexdigest()}"`); `current_credential_key() -> str | None` (streamable: `get_access_token()` → PAT when `client_id == AGNES_PAT_CLIENT_ID` → `pat:sha256(token)`, else `oauth:{client_id}:{subject}`; SSE: `_current_token.get()` → `credential_key_for_token`; neither → `None`; every import lazy, never raises); `remember(*, credential_key: str, client_name: str | None, client_version: str | None, user_agent: str | None) -> None` (normalises through `normalise_client`, upserts, never raises, no-op unless `use_pg()`); `lookup(credential_key: str) -> dict | None`.
  - Audit actions cataloged here (`AuditEvent(name, kind, description)`, kinds as the neighbouring entries use): `product_events.flush`, `product_events.rejected`, `product_events.dropped`, `product_events.test`, `product_events.export`, `product_events.backfill`, `product_events.status.read`, `product_events.auth_header.read|set|clear`, `product_events.endpoint_secret.read|set|clear`, `product_events.client_record`, `agent.builder.proposal_decided`.

- [ ] **Step 1: Write the failing test `tests/test_product_events_schema.py`** (no app, a fake repository object with `append(row, *, conn=None, upsert=False)` that stores rows; monkeypatch `emit._repo` to return it and `emit.enabled` to `lambda: True`):

```python
def test_record_drops_unknown_attr_keys_and_email_values(fake_repo):
    record("chat.answer_ended", actor="ana@example.com", object_id="c1",
           source_ref=("chat_turn", "t1"),
           attrs={"outcome": "completed", "evil": "x", "model": "a@b.com", "tokens_in": 5, "chars": "x" * 121})
    (row,) = fake_repo.rows
    assert row["attrs"] == {"outcome": "completed", "tokens_in": 5}
    assert row["person_id"] == hashlib.sha256(b"ana@example.com").hexdigest()[:16]
    assert row["email_domain"] == "example.com" and row["actor_kind"] == "person"
    assert "ana" not in json.dumps(row)

def test_record_is_noop_without_postgres(fake_repo, monkeypatch):
    monkeypatch.setattr(emit, "enabled", lambda: False)
    assert record("product.test", source_ref=("product_test", "x")) is None
    assert fake_repo.rows == []

def test_wire_rows_without_person(fake_repo):
    row = {...a full §1.1 row with person_id and email_domain set...}
    wire = sink.wire_row(row, include_person=False)
    assert wire["person_id"] is None and wire["email_domain"] is None
    assert "sent_at" not in wire and wire["schema_version"] == 1

def test_event_id_is_deterministic():
    a = event_id_for("inst", ("chat_turn", "t1"), "chat.answer_ended")
    assert a == event_id_for("inst", ("chat_turn", "t1"), "chat.answer_ended") and len(a) == 32
    assert a != event_id_for("inst", ("chat_turn", "t1"), "chat.message_sent")
```

  (`sink.wire_row` is Task 3's; write the third test against that name — the file passes once Task 3 is integrated; in this worktree mark it `pytest.importorskip("src.product_events.sink")`.)
- [ ] **Step 2: Run it** — `.venv/bin/pytest tests/test_product_events_schema.py -q` → FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Write `schema.py`, `client_names.py`, `emit.py`** with the interfaces above. `record`: wrap everything in `try/except Exception: logger.warning(...); return None`; return `None` early when `not enabled()`; `source_ref is None` → `logger.warning("product events: %s has no source_ref", event)` and return `None` (a design error, never a fallback id); unknown `event` → same; `client_kind = client_kind or auto_client_kind() or (client_kind_from_user(actor) if isinstance(actor, Mapping) else None) or "system"`; `client_name = client_name or current_client_name()`; `resolve_actor`: `Mapping` with `kind != "human"` → `system` with no person; `Mapping` → person by its `email`; `str` → person by e-mail; e-mail equal to `SCHEDULER_USER_EMAIL` → `schedule`; `AgentPrincipal` → `agent`, `person_id` from `human_id(principal)`'s user e-mail, `agent_slug` from `agents_repo()` by `agent_id` (slug, else the id); `SessionPrincipal`/`DataAppViewerPrincipal` → `agent` with the person of `human_id`; `None` → `actor_kind or "system"`. With `conn`: `with conn.begin_nested(): repo.append(row, conn=conn, upsert=upsert)`.
- [ ] **Step 4: Run it** — `.venv/bin/pytest tests/test_product_events_schema.py -q` → PASS (the wire test skipped until Task 3).
- [ ] **Step 5: Extend `CLIENT_KINDS`, append the catalog section, add `check_product_event_attrs`** — the check: for every added `.py` line (the diff's added set) that belongs to an `ast.Call` whose callee name is `record` with a keyword `attrs=` holding an `ast.Dict` of constant string keys, any key not in the `ATTR_KEYS` literal of `src/product_events/schema.py` (parsed with `ast`, stdlib only) is a BLOCKING `Finding` naming the key and the file:line. A non-literal `attrs` is not checked.
- [ ] **Step 6: Verify** — `python3 scripts/verify_syncmap.py` (clean); `.venv/bin/pytest tests/test_audit_catalog.py tests/test_product_events_schema.py -q` → pass; `.venv/bin/pytest tests/ connectors/ --lane impacted -n 4 -q` → pass.
- [ ] **Step 7: Commit** — `git add src/product_events src/audit_helpers.py src/audit_events.py scripts/verify_syncmap.py tests/test_product_events_schema.py && git commit -m "feat(product-events): emitter, event schema, MCP client-name helpers, audit catalog"`.

---

### Task 3: Sink, settings, switch, worker jobs, scheduler rows

**Files:**
- Create: `src/product_events/sink.py`
- Modify: `src/artifacts/usage_telemetry.py` (import `InvalidHeaders`, `validate_headers`, `post_json` from the sink; keep `_post_otlp(url, headers, payload)` as a one-line delegate, keep the old names exported), `app/switches.py` (one `Switch`), `app/api/admin.py` (`_KNOWN_FIELDS["product_events"]`, `_SECTION_BASELINE_EFFECT["product_events"] = "live"`, `_validate_product_events_section`, called right after `_validate_support_section(scrubbed_sections)` at ~8120; after the overlay write, when `"product_events" in scrubbed_sections`: `sink.resume()` and, when the patch sets `enabled` true, `sink.mark_live()`), `app/worker/kinds.py` (three handlers + `register_kind`), `services/scheduler/__main__.py` (`_product_events_schedules`, two `_ENQUEUE_BODIES` rows, two `build_jobs` rows), `src/audit_posture.py` (`JOB_POSTURE`: `product-events-flush`, `product-events-prune`, `product-events-backfill` → `"job.run"`)

**Interfaces:**
- Consumes: Task 1 repo, Task 2 `schema`/`emit`, `app/chat/webhook_delivery.py` (`validate_and_resolve`, `_pinned_url`, `_host_header`, `_delivery_timeout_s`), `src/repositories.system_secrets_repo()` (`get`, `has`), `src/audit_helpers.py::log_safe`.
- Produces (`src/product_events/sink.py`):
  - `InvalidHeaders`, `validate_headers(headers: dict[str, str]) -> None` (moved verbatim), `parse_header_line(value: str) -> dict[str, str]` (one `Name: value` line; raises `InvalidHeaders` otherwise), `post_json(url: str, headers: dict[str, str], payload: Any) -> tuple[int, bytes]` (the moved `_post_otlp`, body `json.dumps(payload, separators=(",", ":"))`).
  - `AUTH_HEADER_SECRET = "product_events/auth_header"`, `ENDPOINT_SECRET = "product_events/endpoint_secret"`, `FLUSH_LEASE_S = 300`, `BACKOFF_BASE_S = 60`, `BACKOFF_MAX_S = 3600`, `PAUSE_AFTER_EXHAUSTED = 5`, `PAUSED_PROBE_INTERVAL_S = 3600`, `MAX_BODY_BYTES = 1 << 20`.
  - `settings() -> dict` (every §4 key with its default, read fresh); `instance_slug_configured() -> bool` (a non-empty `instance_slug`, or a `public_base_url()` whose host is not the `localhost` fallback); `resolve_endpoint() -> tuple[str, dict[str, str]] | None` (`endpoint.rstrip("/") + "/" + quote(secret, safe="")` when the secret row is set; headers from `parse_header_line(auth_header row)` plus `X-Agnes-Instance`, `X-Agnes-Schema-Version`); `wire_row(row: Mapping, *, include_person: bool) -> dict` (the §1.1 columns minus `sent_at`, `attempts`, `next_attempt_at`, `last_error`; timestamps `isoformat()` in UTC with `Z`; when `include_person` is false: `person_id`, `email_domain`, `object_id` of a `user.*` event and `attrs["driven_by"]` nulled); `split_batch(rows: list[dict], max_bytes: int = MAX_BODY_BYTES) -> list[list[dict]]`; `send_rows(rows: list[dict]) -> dict` → `{status_code, ok, error, duration_ms}` (never raises; endpoint unset → `ok False`, `error "product_events endpoint not configured"`; slug missing → `ok False`, `error "instance_slug missing"`); `send_test() -> dict` — builds ONE synthetic `product.test` wire row in memory (`actor_kind="system"`, no person, `event_id = sha256(instance ‖ "product.test" ‖ uuid4().hex)[:32]`, `occurred_at = recorded_at = now`) and posts it with `send_rows`; it never calls `record` and never touches the outbox, so it works while the switch is off; `backoff_seconds(attempts: int, rand: float) -> float`; `mark_live(now: datetime | None = None) -> None` (`set_state(live_since=now)`); `resume() -> None`; `flush(*, now=None, rand=random.random) -> dict`; `prune(*, now=None) -> dict`; `delivery_status(state: Mapping, backlog: Mapping, flush_interval_s: int, now: datetime) -> tuple[str, str | None]` → `("stalled", "instance_slug_missing")` when `not instance_slug_configured()`, else `("stalled", "no_worker")` when `backlog["oldest_pending_at"] < now - 2*flush_interval_s` and (`last_flush_at` is None or `< oldest_pending_at`), else `("ok", None)`.
  - `flush` order: switch off (re-read first, every tick) → `{"status": "skipped", "reason": "disabled"}` and nothing is sent, queued rows stay until prune; not PG → `requires_postgres_backend`; `set_state(last_flush_at=now)`; `state.live_since is None` → `mark_live(now)`; slug missing → `{"status": "skipped", "reason": "instance_slug_missing"}`; paused and not (`has_due` and `claim_probe`) → `paused`; no endpoint → `endpoint_not_configured`; `claim(limit=batch_size, …)`; `include_person` re-read right before each send; per `split_batch` sub-batch: 2xx → `mark_sent`, `set_state(last_success_at=now, clear_error=True, consecutive_exhausted_batches=0, paused=False)`; 4xx → `drop(ids, error=f"receiver answered HTTP {code}")`, `record_rejected`, `log_safe(user_id=None, action="product_events.rejected", resource="product_events", params={"count": n, "status_code": code}, client_kind="scheduler")`; 5xx or `error` → `defer(ids, error, next_at=now + backoff)`, `record_failure`, stop the loop; at the end `log_safe(... "product_events.flush", params={"sent", "deferred", "dropped"})` only when `sent or dropped`. Returns `{"status": "ok"|"failed", "sent", "deferred", "dropped", "paused"}`.
  - `prune`: `repo.prune(before=now - retention_days)`; `unsent > 0` → `log_safe(... "product_events.dropped", params={"count": unsent})`; runs even when the switch is off.
  - Worker handlers: `_run_product_events_flush(payload) -> dict`, `_run_product_events_prune(payload) -> dict`, `_run_product_events_backfill(payload) -> dict` (payload `{"since": iso, "until": iso}`; lazy `from src.product_events.backfill import run`; coordination lease `product-events-backfill`, held → `{"skipped": "lock_held"}`); kinds registered in `LIGHT_LANE`: flush and prune `lease_seconds=_DEFAULT_LIGHT_LEASE_S, retry_in_seconds=None`, backfill `lease_seconds=3600, retry_in_seconds=None`.
  - Scheduler: `_product_events_schedules() -> tuple[str, str] | None` → `None` unless `use_pg()`, else `(f"every {max(1, flush_interval_s // 60)}m", "daily 02:10")`; rows `product-events-flush`, `product-events-prune` appended in `build_jobs()` like the telemetry rows (the reconcile tick re-derives the cadence).
  - Switch `product_events`, description: Postgres-only; sends usage metadata (hashed person ids, no content) to the configured receiver; off: nothing leaves the instance.
  - `_KNOWN_FIELDS["product_events"]`: `endpoint` (string, `""`), `instance_slug` (string, `""`), `crm_account_id` (string, `""`), `domain_accounts` (`map`, `key_kind="string"`, `value_kind="string"`, `{}`), `include_person` (bool, `True`), `batch_size` (int, 200), `flush_interval_s` (int, 300), `retention_days` (int, 90) — hints in the words of the `usage_telemetry` fields. `_validate_product_events_section` (422 with the reason): `endpoint` non-empty must pass `validate_and_resolve` (https, public host); `instance_slug` must match `^[a-z0-9][a-z0-9-]{0,62}$` or be empty; `domain_accounts` must be a dict of lower-case domain → string (lower-case the keys in place); the three ints in their ranges; unknown keys refused.

- [ ] **Step 1: Write `sink.py`**, move the two helpers out of `usage_telemetry.py` (re-import under the old names; `_post_otlp` delegates to `post_json`).
- [ ] **Step 2: Run the artifact telemetry tests unchanged** — `.venv/bin/pytest tests/test_artifacts_usage_telemetry.py tests/test_admin_artifacts_usage_telemetry.py tests/db_pg/test_artifacts_usage_telemetry_hooks_pg.py -q` → pass.
- [ ] **Step 3: Add the switch, the server-config fields and validator, the resume/mark_live hook on save.**
- [ ] **Step 4: Register the three job kinds, the handlers, the scheduler rows and the `JOB_POSTURE` entries.**
- [ ] **Step 5: Run the wire test of Task 2** — `.venv/bin/pytest tests/test_product_events_schema.py -q` → the `wire_rows` case now passes.
- [ ] **Step 6: Verify by running it** — start a local receiver `python3 -m http.server`-style script that prints request headers and the JSON body (keep it in the scratchpad, not the repo); with `PYTHONPATH=.` run `python3 -c "from src.product_events import sink; print(sink.send_rows([sink.wire_row({...one row...}, include_person=True)]))"` against `https://`… — the SSRF guard refuses `http://localhost`, so verify `send_rows` against a refused URL returns `ok False` with the guard's message, and verify `post_json` against the local receiver by monkeypatching `validate_and_resolve` in a `python3 -c` one-liner; confirm the receiver printed `X-Agnes-Instance` and `X-Agnes-Schema-Version: 1`. Then `.venv/bin/pytest tests/test_switches.py tests/test_scheduler_artifact_usage_telemetry_rows.py tests/test_audit_route_posture.py -q` (and the server-config tests `--lane impacted` selects) → pass; `python3 scripts/verify_syncmap.py` clean.
- [ ] **Step 7: Commit** — `git add src/product_events/sink.py src/artifacts/usage_telemetry.py app/switches.py app/api/admin.py app/worker/kinds.py services/scheduler/__main__.py src/audit_posture.py && git commit -m "feat(product-events): sink, settings, switch, flush/prune/backfill jobs"`.

---

### Task 4: Admin API, `/api/me/product-events`, CLI, sync-map obligations

**Files:**
- Create: `app/api/admin_product_events.py`, `app/api/me_product_events.py`, `cli/commands/admin_product_events.py`
- Modify: `app/main.py` (two `include_router` beside `artifacts_usage_telemetry_admin_router`), `cli/commands/admin.py` (`admin_app.add_typer(admin_product_events_app, name="product-events", help="Admin: product-event reporting")`), `src/audit_posture.py` (`POSTURE`, `READ_POSTURE`), `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`), `tests/db_pg/test_get_status_parity_sweep.py` and `tests/db_pg/test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`), `docs/api-reference.md` (new `### \`/api/admin/product-events\` — Product events` section right after the `/api/artifacts` section's admin bullets, one bullet per route in the file's format, plus `/api/me/product-events`), `tests/snapshots/openapi.json` + `web/src/api/schema.d.ts` (`make update-openapi-snapshot`), `tests/snapshots/untyped_api_routes.txt` only if a new route is untyped (none should be)
- Test: `tests/db_pg/test_product_events_api.py` (§13 — basic coverage of the new feature; plus Review Focus 1–3)

**Interfaces:**
- Consumes: Task 1 repo, Task 2 `emit.record` / `schema.normalise_client`, Task 3 `sink` (`send_rows`, `wire_row`, `resolve_endpoint`, `parse_header_line`, `validate_headers`, `delivery_status`, `resume`, `settings`), `app/api/artifacts_usage_telemetry_admin.py` (route shape, quota, `_utc_hour`), `app/api/admin_slack_secrets.py` (vault route shape, `VaultKeyNotConfiguredError` → 409), `src/artifacts/errors.py::QuotaExceeded`, `artifacts_repo().bump_counter(conn, scope, key, bucket)`, `jobs_repo().enqueue(kind, payload, idempotency_key=...)` and `jobs_repo().counts_by_kind([kind])`, `app/auth/dependencies.py::get_current_user`, `cli/commands/admin_artifacts.py` (`_fail`, `_read_headers_value`, `api_get/api_post/api_put/api_delete`).
- Produces:
  - Router `/api/admin/product-events` (`tags=["product-events"]`, every route `Depends(require_admin)`, `repo: Any = Depends(_repo)` where `_repo` returns `product_events_repo()`): `GET /status` → `ProductEventsStatus{enabled, endpoint_host, auth_header_set, endpoint_secret_set, instance, crm_account_id, queued, oldest_pending_at, last_flush_at, last_success_at, last_error, paused, rejected, delivery, reason, counts_24h: dict[str, int]}`; `POST /send-test` → `SendTestResult{status_code, ok, error, duration_ms}` (quota `product_events_test`, 429 `{"error": str(QuotaExceeded(...)), "hint"}`; `result = sink.send_test()` — never `record`, never the outbox; `ok` → `set_state(last_success_at=now, clear_error=True, paused=False, consecutive_exhausted_batches=0)` else `set_state(last_error=error)`; audit `product_events.test` `{ok, status_code}`); `GET /export?since&until&format=ndjson|csv` → `StreamingResponse` (`since` default now − 30 days, `until` default now, both ISO-8601; `wire_row(..., include_person=settings()["include_person"])` per row; csv header = the wire columns, `attrs` JSON-encoded; audit `product_events.export` `{since, until, format}`); `POST /backfill?since&until` → `202 BackfillAccepted{job_id}` (`state.live_since is None` → 422 `{"error": "not_live_yet"}`; `until` default `live_since`; `until > live_since` → 422 `{"error": "until_after_live_since", "live_since"}`; `counts_by_kind(["product-events-backfill"])` with queued or running > 0 → 409 `{"error": "backfill_running"}`; enqueue `{"since", "until"}` with `idempotency_key="product-events-backfill"`; audit `product_events.backfill` `{since, until, job_id}`); `GET|PUT|DELETE /auth-header` and `/endpoint-secret` → `SecretPresence{has_value}` / `204` / `204` (`400` empty, `422 {"error": "invalid_header_line"}` when `parse_header_line` + `validate_headers` refuse, `422 {"error": "invalid_path_segment"}` when the secret does not match `^[A-Za-z0-9._~-]{1,128}$`, `409 vault_key_not_configured`; after a `PUT`: `sink.resume()`; audits through `log_safe` with empty params).
  - Router `/api/me` in `me_product_events.py`: `POST /product-events` body `ClientRecordBody{event: Literal["tool.called"], tool_name: constr(max_length=120), ok: bool = True, error_type: str | None = None, duration_ms: int | None = None, client_name: str | None = None, client_version: str | None = None}` (no `occurred_at`; an unknown body field is ignored) → `204`; gate `Depends(get_current_user)` (plain; no recent-activity check); quota `product_events_client_record` per `user["id"]` → 429 `{"error": "quota_exceeded"}`; `tool_name` must be in `known_tool_names()` — `app/api/mcp/foundation_tools.py::FOUNDATION_TOOL_NAMES` plus the names the server's MCP instance currently serves (`app.state.mcp_streamable_instance`, the passthrough tools included) ∪ the stdio bridge's own tool names imported from `cli/mcp/server.py` (the keys of its `TOOL_DOCS`, which every `@tool` registration fills; the CLI ships in the image) — else 422 `{"error": "unknown_tool"}`; `error_type` kept only when in `CLIENT_ERROR_TYPES`, any other non-empty value becomes `"other"`; `client_name = normalise_client(client_name)`, `client_version = normalise_client_version(client_version)`, and when the name is known the pair is kept for the caller's credential with `client_names.remember(credential_key=credential_key_for_token(bearer), ...)` so later server-observed calls from the same PAT carry it (the version is stored nowhere else); `now = datetime.now(UTC)`; `record("tool.called", actor=user, tool_name=..., ok=bool(ok), error_type=..., duration_ms=min(duration_ms, 3_600_000) when given, occurred_at=now, client_kind="mcp", client_name=client_name, attrs={"reported_by": "client"}, source_ref=("tool_call", f"{user_id}:{tool_name}:{time.time_ns()}"))`; `recorded_at` is the row default (also now); no audit row.
  - CLI `agnes admin product-events`: `status [--json]`, `send-test [--json]`, `export [--since] [--until] [--format ndjson|csv]` (streams the body to stdout; `--json` is implied by `ndjson`), `backfill --since [--until] [--json]`, `auth-header <set|clear|status>`, `endpoint-secret <set|clear|status>` (values read with `_read_secret_value(prompt: str) -> str`, a copy of `_read_headers_value` — hidden prompt on a tty, one stdin line otherwise; never argv).
  - Posture: `POSTURE`: `POST /api/admin/product-events/send-test → product_events.test`, `POST …/backfill → product_events.backfill`, `PUT|DELETE …/auth-header → product_events.auth_header.set|clear`, `PUT|DELETE …/endpoint-secret → product_events.endpoint_secret.set|clear`, `POST /api/me/product-events → exempt:noise`; `READ_POSTURE`: `GET …/status → product_events.status.read`, `GET …/export → product_events.export`, `GET …/auth-header → product_events.auth_header.read`, `GET …/endpoint-secret → product_events.endpoint_secret.read`.
  - `_EXEMPT` (triple-surface) entries, each with the reasoning §5 gives: `/api/admin/product-events/auth-header`, `/endpoint-secret` (admin credential-provisioning writes; GET presence under operator security-posture diagnostics), `/status` (operator security-posture diagnostics), `/send-test` and `/backfill` (admin credential-provisioning writes — an operator action exercising the provisioned credential; backfill re-emits in bulk), `/export` (bulk admin-only pull of other users' data, like `/api/admin/conversations/corpus`), `/api/me/product-events` (the bridge's own channel: no CLI command, no MCP tool). `_PG_ONLY_ROUTE_EXEMPTIONS`: the four `GET`s in the GET sweep, `POST …/send-test` and `POST …/backfill` in the mutation sweep, reason `product_events_repo() is PG-only (<NNNN>_product_events, A3 ratchet); see src/repositories/product_events_pg.py`.

- [ ] **Step 1: Write the failing test `tests/db_pg/test_product_events_api.py`** (`pytestmark = pytest.mark.pg_only`; fixtures `state_backend`, `seeded_app_both` → `client`, `admin_token`; `_stable_vault_key` autouse as in `tests/test_admin_artifacts_usage_telemetry.py`; the switch on via `monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)` and settings via `monkeypatch.setattr("src.product_events.sink.settings", lambda: {...})`; the receiver faked with `monkeypatch.setattr("src.product_events.sink.post_json", fake)` returning a programmable `(status, body)` and recording `(url, headers, payload)`):

```python
def test_status_shape_and_vault_presence(env):
    r = env.c.get("/api/admin/product-events/status", headers=env.admin); assert r.status_code == 200
    assert set(r.json()) >= {"enabled", "endpoint_host", "auth_header_set", "endpoint_secret_set", "queued", "delivery", "counts_24h"}
    assert env.c.get(".../auth-header", headers=env.admin).json() == {"has_value": False}
    assert env.c.put(".../auth-header", json={"value": "X-Token: abc"}, headers=env.admin).status_code == 204
    assert env.c.put(".../auth-header", json={"value": "no colon"}, headers=env.admin).status_code == 422
    assert env.c.get(".../auth-header", headers=env.admin).json() == {"has_value": True}
    assert env.c.delete(".../auth-header", headers=env.admin).status_code == 204
    assert env.c.put(".../endpoint-secret", json={"value": "a/b"}, headers=env.admin).status_code == 422

def test_send_test_against_fake_receiver(env, receiver):
    receiver.answer = (200, b"")
    r = env.c.post(".../send-test", headers=env.admin); body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["status_code"] == 200
    url, headers, payload = receiver.calls[-1]
    assert headers["X-Agnes-Schema-Version"] == "1" and payload[0]["event"] == "product.test" and payload[0]["actor_kind"] == "system"
    receiver.answer = (500, b"")
    assert env.c.post(".../send-test", headers=env.admin).json()["ok"] is False
    assert env.c.get(".../status", headers=env.admin).json()["last_error"]

def test_status_hides_endpoint_secret_and_shows_host(env, receiver):
    env.c.put(".../endpoint-secret", json={"value": "s3cr3t"}, headers=env.admin)
    s = env.c.get(".../status", headers=env.admin).json()
    assert s["endpoint_host"] == "receiver.example.com" and s["endpoint_secret_set"] is True
    assert "s3cr3t" not in json.dumps(s)
    env.c.post(".../send-test", headers=env.admin)
    assert receiver.calls[-1][0].endswith("/s3cr3t")

def test_export_applies_include_person(env, seeded_rows):
    env.settings["include_person"] = True
    rows = [json.loads(l) for l in env.c.get(".../export?format=ndjson", headers=env.admin).text.splitlines()]
    assert rows and rows[0]["person_id"]
    env.settings["include_person"] = False
    rows = [json.loads(l) for l in env.c.get(".../export?format=ndjson", headers=env.admin).text.splitlines()]
    assert all(r["person_id"] is None and r["email_domain"] is None for r in rows)

def test_backfill_accepts_then_conflicts(env):
    assert env.c.post(".../backfill?since=2026-01-01T00:00:00Z", headers=env.admin).status_code == 422
    product_events_repo().set_state(live_since=datetime(2026, 6, 1, tzinfo=UTC))
    assert env.c.post(".../backfill?since=2026-01-01T00:00:00Z", headers=env.admin).status_code == 202
    assert env.c.post(".../backfill?since=2026-01-01T00:00:00Z", headers=env.admin).status_code == 409
    assert env.c.post(".../backfill?since=2026-01-01T00:00:00Z&until=2026-07-01T00:00:00Z", headers=env.admin).status_code == 422

def test_status_reports_stalled_without_worker(env, seeded_rows):
    env.settings["flush_interval_s"] = 60
    # seeded_rows wrote an unsent row with recorded_at 10 minutes ago and last_flush_at NULL
    s = env.c.get(".../status", headers=env.admin).json()
    assert (s["delivery"], s["reason"]) == ("stalled", "no_worker")

def test_flush_drops_on_4xx_and_defers_on_5xx(env, seeded_rows, receiver):
    receiver.answer = (400, b"")
    out = sink.flush(now=NOW); assert out["dropped"] >= 1 and product_events_repo().backlog()["count"] == 0
    seeded_rows.add_one(); receiver.answer = (503, b"")
    out = sink.flush(now=NOW, rand=lambda: 0.0); assert out["deferred"] == 1 and out["status"] == "failed"
    for _ in range(4): sink.flush(now=NOW + timedelta(hours=2), rand=lambda: 0.0)
    assert product_events_repo().state()["paused"] is True

def test_me_product_events_records_tool_call(env):
    r = env.c.post("/api/me/product-events", json={"event": "tool.called", "tool_name": "catalog", "ok": True, "client_name": "claude-code", "error_type": "weird text", "duration_ms": 10_000_000}, headers=env.analyst)
    assert r.status_code == 204
    (row,) = product_events_repo().export_rows(since=NOW - timedelta(days=1), until=NOW + timedelta(days=1))
    assert row["event"] == "tool.called" and row["client_name"] == "claude_code" and row["client_kind"] == "mcp"
    assert row["attrs"]["reported_by"] == "client" and row["error_type"] == "other" and row["duration_ms"] == 3_600_000
    assert env.c.post("/api/me/product-events", json={"event": "tool.called", "tool_name": "query_local"}, headers=env.analyst).status_code == 204
    assert env.c.post("/api/me/product-events", json={"event": "tool.called", "tool_name": "not_a_tool"}, headers=env.analyst).status_code == 422
    assert env.c.post("/api/me/product-events", json={"event": "chat.message_sent"}, headers=env.analyst).status_code == 422
```

- [ ] **Step 2: Run it** — `.venv/bin/pytest tests/db_pg/test_product_events_api.py -q` → FAIL (404s).
- [ ] **Step 3: Write the two routers, register them, write the CLI module and mount it.**
- [ ] **Step 4: Run it** — `.venv/bin/pytest tests/db_pg/test_product_events_api.py -q` → PASS.
- [ ] **Step 5: Sync-map obligations** — posture entries; `_EXEMPT`; the two sweep exemptions; `docs/api-reference.md` section; `make update-openapi-snapshot` (both files move together); `python3 scripts/list_untyped_api_routes.py` (no new untyped route).
- [ ] **Step 6: Verify** — `python3 scripts/verify_syncmap.py` clean; `.venv/bin/pytest tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_openapi_snapshot.py tests/test_api_response_typing_ratchet.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py -q` → pass; `agnes admin product-events --help` lists the six commands.
- [ ] **Step 7: Commit** — `git add app/api/admin_product_events.py app/api/me_product_events.py app/main.py cli/commands/admin_product_events.py cli/commands/admin.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts tests/db_pg/test_product_events_api.py && git commit -m "feat(product-events): admin API, client record route, CLI"`.

---

### Task 5: Seams A — chat, users, artifacts (§1.2 rows, §9a/d/f/g/h)

**Files:**
- Modify: `app/chat/manager.py` (`LiveSession` fields, `_note_turn_outcome`, the `assistant_message` branch, the `done` branch of `_pump_frames`, both `chat.user_message` writes at ~9301 and ~11418), `app/api/chat.py` (~1653, the feedback handler), `app/api/users.py` (`create_user` ~412/427, `update_user` ~472), `app/auth/provisioning.py::ensure_user`, `app/auth/login_audit.py::audit_auth_event`, `src/artifacts/service.py` (`create`, `submit_version`, `create_comment`, `reply`), `app/api/sharing.py` (~1249, beside `artifact.share.update`), `app/api/artifacts_reader.py::_record_read`, `src/artifacts/live_data.py::_emit_refresh` and its two callers (~707, ~794), `app/worker/kinds.py::_run_artifacts_refresh` (the failure path only)

**Interfaces:**
- Consumes: Task 2 `record`, `schema.client_kind_for_surface`, `emit.person_id_for`; `src/artifacts/usage_telemetry.py` (keep its calls untouched).
- Produces: no new names outside the seams, except `LiveSession.turn_outcome: str | None`, `LiveSession.turn_last_assistant: dict | None` and `_emit_refresh(artifact, mode, results, *, actor, duration_ms: int | None = None, error_type: str | None = None, auto: bool = False)`.

- [ ] **Step 1: Chat.** `_note_turn_outcome` also sets `live.turn_outcome = outcome`; the `assistant_message` branch sets `live.turn_last_assistant = {"tokens_in": frame.get("tokens_in"), "tokens_out": frame.get("tokens_out"), "model": frame.get("model")}`; in the `done` branch right after the `_note_turn_outcome` call, with `finished_turn_id` not `None`: `record("chat.answer_ended", actor=(_turn_actor_email(live, sender_email) or live.user_email) — the person who asked, a co-session participant included; keep the turn's `sender_email` on `LiveSession` (`turn_sender_email`, set where the turn opens, cleared at done) if `_turn_actor_email` needs it —, object_id=live.chat_id, ok=(live.turn_outcome == "completed"), error_type=(live.turn_error_kind or (live.turn_outcome if live.turn_outcome != "completed" else None)), duration_ms=int((time.perf_counter() - live.turn_opened_at) * 1000) if live.turn_opened_at else None, client_kind=client_kind_for_surface(live.surface), source_ref=("chat_turn", finished_turn_id), attrs={"outcome": live.turn_outcome, "chat_surface": live.surface, "turn_id": finished_turn_id, **(live.turn_last_assistant or {})})`, then clear `turn_outcome` and `turn_last_assistant`; a `done` with no turn id records nothing. Beside both `chat.user_message` audits: `record("chat.message_sent", actor=sender, object_id=chat_id, client_kind=client_kind_for_surface(surface), source_ref=("chat_message", str(message_id)), attrs={"chat_surface": surface, "chars": len(text)})` (skip when `message_id` is `None`). Feedback handler: `record("chat.answer_rated", actor=user, object_id=chat_id, source_ref=("chat_feedback", str(row["id"])), upsert=True, attrs={"verdict": body.verdict, "turn_id": body.turn_id})` — a rating is mutable, so a second submission updates the row and resets `sent_at`.
- [ ] **Step 2: Users.** Every `user.*` event's `object_id` is `person_id_for(subject["email"])`, never the raw id (the `source_ref` stays `("user", user_id)`). `create_user`: after the `user.create` audit, `record("user.created", actor=created_row, object_id=person_id_for(email), source_ref=("user", user_id), attrs={"source": "admin"})`; beside `user.invite`: `record("user.invited", actor=created_row, object_id=person_id_for(email), source_ref=("user", user_id), attrs={"email_sent": bool(invite_email_sent)})`. `update_user`: when `"active" in updates` write the audit as `user.deactivate` / `user.activate` (other updates keep `user.update`), and on `False`: `record("user.deactivated", actor=target, object_id=person_id_for(target["email"]), source_ref=("user", user_id), attrs={"by_admin": True})`. `ensure_user`: after `repo.create`, `log_safe(user_id=user_id, action="user.create", resource=f"user:{user_id}", params={"source": source})` and `record("user.created", actor=user_row, object_id=person_id_for(email), client_kind="web", source_ref=("user", user_id), attrs={"source": source.split(":")[0]})` (`auth.google:first-signin` → `auth.google`). `audit_auth_event`: when `action == ACCOUNT_ACTIVATED` and `user_id`: `subject = users_repo().get_by_id(user_id)`; `record("user.activated", actor=subject, object_id=person_id_for(subject["email"]), client_kind=client_kind, source_ref=("user", user_id))`.
- [ ] **Step 3: Artifacts.** `create` → `record("artifact.created", actor=actor, object_id=row["id"], source_ref=("artifact", row["id"]), attrs={"data_mode": row.get("data_mode") or "none"})` after the row exists; `submit_version` → `record("artifact.edited", actor=actor, object_id=artifact_id, source_ref=("artifact_version", f"{artifact_id}:{number}"), attrs={"version_number": number, "data_mode": ...})`; `create_comment` → `record("artifact.commented", ..., source_ref=("artifact_comment", thread["id"]), attrs={"comment_action": "create"})`; `reply` → `("artifact_comment", added["id"])`, `"reply"`. `app/api/sharing.py::put_share_state`, beside its `artifact.share.update` audit (there is no service-level sharing method): `record("artifact.shared", actor=user, object_id=artifact_id, source_ref=("artifact_share", f"{artifact_id}:{artifacts_repo().get(artifact_id)['share_generation']}"), attrs={"share_kind": kind, "groups_count": len(groups), "people_count": len(people)})` where `kind` is `public` when the patch makes the artifact public, `password` when it sets a password, `groups` when it names groups, else `people` (from the route's own payload). Confirm the MCP `artifact_share` / `artifact_unshare` foundation tools reach `put_share_state` (they self-call the route, or call the function); if one writes its own `artifact.share.update` audit instead, emit beside that audit too. `_record_read`: inside the `if not ctx.read_only:` block, `reader_key = person_id_for(ctx.actor["email"]) if ctx.actor else "anon"`; `record("artifact.opened", actor=ctx.actor, actor_kind="anonymous" if ctx.actor is None else None, object_id=ctx.artifact_id, client_kind="web" if ctx.actor is None else None, source_ref=("artifact_read", f"{ctx.artifact_id}:{reader_key}:{int(time.time() // 900)}"), attrs={"route": source})`. `_emit_refresh` gains `duration_ms`, `error_type`, `auto`; both callers time `refresh_shared`/the viewer refresh with `time.perf_counter()` and pass `auto=`; its existing artifact telemetry record computes `ok = error_type is None and all(...)` so a failure reaches `agnes.data.ok` too; it also calls `record("artifact.data_refreshed", actor=actor, actor_kind="schedule" if auto and actor is None else None, object_id=artifact["id"], ok=(error_type is None and all ok), error_type=error_type, duration_ms=duration_ms, client_kind="scheduler" if auto else None, source_ref=("artifact_refresh", f"{artifact['id']}:{artifact.get('data_generation')}:{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"), attrs={"data_mode": mode, "auto": auto})`. `_run_artifacts_refresh`: wrap the `refresh_shared` call in `try/except Exception as exc:` → `_emit_refresh(artifact, "shared", {}, actor=None, duration_ms=elapsed, error_type=type(exc).__name__, auto=bool(payload.get("auto")))` and re-raise.
- [ ] **Step 4: Verify by running it** — `.venv/bin/pytest tests/test_chat_manager*.py tests/test_users_api*.py tests/test_artifacts_api.py tests/db_pg/test_artifacts_usage_telemetry_hooks_pg.py tests/test_artifacts_usage_telemetry_read_hook.py -q` (the files the impacted lane selects for these paths) → pass; `python3 scripts/verify_syncmap.py` clean (the attrs check passes); start the server per the `local-chat-ui` skill with the switch on and `DATABASE_URL` set, send one chat message, publish one artifact, open it: `SELECT event, actor_kind, client_kind, ok FROM product_events ORDER BY recorded_at` shows `chat.message_sent`, `chat.answer_ended`, `artifact.created`, `artifact.opened`.
- [ ] **Step 5: Commit** — `git add app/chat/manager.py app/api/chat.py app/api/users.py app/auth/provisioning.py app/auth/login_audit.py src/artifacts/service.py app/api/sharing.py app/api/artifacts_reader.py src/artifacts/live_data.py app/worker/kinds.py && git commit -m "feat(product-events): chat, user and artifact seams"`.

---

### Task 6: Seams B — agents, MCP client name and tool calls, coding-agent sessions (§1.2 rows, §9b/c/e)

**Files:**
- Create: `app/api/mcp/client_name_capture.py`
- Modify: `src/repositories/agent_runs_pg.py::close_run_row_on` (RETURNING + emit), `app/api/agent_builder.py::builder_turn`, `app/api/agents_admin.py` (`update_agent_memory`, `delete_agent_memory`), `app/api/mcp/tools_generator.py::install_tool_call_audit`, `app/api/mcp_streamable.py::_make_streamable_app` and `app/api/mcp_http.py::make_sse_app` (wrap with the capture middleware), `cli/mcp/server.py` (`install_client_record`), `services/session_processors/usage.py::process_session`
- Test: `tests/test_mcp_client_name.py` (§13 — basic coverage; plus Review Focus 5)

**Interfaces:**
- Consumes: Task 2 `record`, `client_names.credential_key_for_token/remember/lookup/current_credential_key`, `schema.normalise_client`, `schema.client_kind_for_surface`; `src/agent_runs.py::TERMINAL_STATUSES`; `src/repositories.agents_repo()`, `chat_repo()`-style session lookup for `chat_sessions.surface`; `app/api/mcp/tools_generator.py` line 554 (`context.request_context.request.headers` for the User-Agent); `cli/client.py::api_post`; `tests/test_mcp_oauth_handshake.py::_initialize_call` (how to POST JSON-RPC to the streamable mount under a lifespan).
- Produces:
  - `src/product_events/emit.py::record_agent_run(row: Mapping, *, conn) -> str | None` (added in this task): actor `users_repo().get_by_id(triggered_by_user_id)` when set, else `actor_kind` by `trigger_kind` (`schedule→schedule`, `delegation→agent`, else `system`); `client_kind` by trigger (`chat` → `client_kind_for_surface` of the run's `chat_sessions.surface` when `session_id` resolves, else `web`; `api→api`; `schedule→scheduler`; `webhook→webhook`; `delegation→agent`; `manual→None` (auto)); `agent_slug` from `agents_repo()` by `agent_id`; `trigger=trigger_kind`; `ok = status == "succeeded"`; `error_type = error_code or (None if ok else status)`; `duration_ms`; `occurred_at=finished_at`; `object_id=id`; `source_ref=("agent_run", id)`; `attrs={"agent_id", "status", "tokens_in": tokens_input, "tokens_out": tokens_output, "cost_usd"}`.
  - `McpClientNameCapture(app)` ASGI middleware: `http` + `POST` only; buffers the request body up to 64 KiB by wrapping `receive` and replays the buffered messages to the inner app; when the JSON-RPC `method` is `initialize`, computes `credential_key_for_token(bearer)` from the `Authorization` header and calls `remember(credential_key=..., client_name=params.clientInfo.name, client_version=params.clientInfo.version, user_agent=headers["user-agent"])` via `asyncio.to_thread`; any failure is logged and the request proceeds. Outermost layer of both transports, keeping the `.state` attribute the streamable builder exposes.
  - `cli/mcp/server.py::install_client_record(mcp) -> None`: wraps `mcp.call_tool` (the pattern of `install_tool_call_audit`); after each tool returns or raises it starts a daemon `threading.Thread` posting `{"event": "tool.called", "tool_name", "ok", "error_type", "duration_ms", "client_name", "client_version", "occurred_at"}` to `POST /api/me/product-events` with `api_post`, `client_name`/`client_version` from `mcp._mcp_server.request_context.session.client_params.clientInfo` when reachable (else `None`), one retry on `httpx.TransportError`, 5 s timeout, never raises; called once where the server is started (`main()` before `mcp.run()`).

- [ ] **Step 1: Write the failing test `tests/test_mcp_client_name.py`** (`seeded_app_fresh`-style app with the lifespan as `tests/test_mcp_oauth_handshake.py` does; an in-memory fake for the client-name store by monkeypatching `src.product_events.client_names.remember`/`lookup` to a dict, and `src.product_events.emit._repo` to a recording fake; the switch on):

```python
def test_initialize_stores_client_name_and_tool_call_carries_it(mcp_client, pat_token, store, events):
    r = _initialize_call(mcp_client, pat_token, client_info={"name": "claude-code", "version": "2.1.0"})
    assert r.status_code == 200
    assert store[f"pat:{hashlib.sha256(pat_token.encode()).hexdigest()}"]["client_name"] == "claude_code"
    r = _tools_call(mcp_client, pat_token, "server_info", {})
    assert r.status_code == 200
    (row,) = [e for e in events.rows if e["event"] == "tool.called"]
    assert row["client_name"] == "claude_code" and row["client_kind"] == "mcp" and row["tool_name"] == "server_info"
    assert row["attrs"]["user_agent"] and "args_hash" in row["attrs"]

def test_tool_error_payload_is_not_ok(mcp_client, pat_token, events, erroring_tool):
    _tools_call(mcp_client, pat_token, "erroring_tool", {})
    (row,) = [e for e in events.rows if e["tool_name"] == "erroring_tool"]
    assert row["ok"] is False and row["error_type"] == "tool_error"
```

- [ ] **Step 2: Run it** — `.venv/bin/pytest tests/test_mcp_client_name.py -q` → FAIL.
- [ ] **Step 3: MCP.** `_audited_call_tool`: keep `started`; after the call, `result_marker = "error:tool_error"` when `isinstance(result, Mapping) and "error" in result` or `getattr(result, "isError", False)`; add `"client": current_client_name()` to the audit params; in `finally`: `record("tool.called", actor=caller, tool_name=name, ok=result_marker == "success", error_type=(None if ok else result_marker.split(":", 1)[1]), duration_ms=..., client_kind="mcp", source_ref=("tool_call", f"{caller_user_id}:{name}:{started_ns}"), attrs={"args_hash": hash_args(arguments), "driven_by": sha256(driven_by)[:16] if driven_by else None, "user_agent": (ua or "")[:120] or None})` with `started_ns = time.perf_counter_ns()` taken before the call and `ua` from `context.request_context.request.headers.get("user-agent")` when available. Write `client_name_capture.py` and wrap both transports.
- [ ] **Step 4: Run it** — `.venv/bin/pytest tests/test_mcp_client_name.py -q` → PASS.
- [ ] **Step 5: Agents.** `close_run_row_on`: extend `RETURNING` to `id, agent_id, trigger_kind, trigger_ref, triggered_by_user_id, owner_user_id, session_id, started_at, finished_at, status, error_code, duration_ms, tokens_input, tokens_output, cost_usd`; after `closed = res.first()`, when `closed is not None`: `record_agent_run(closed._mapping, conn=conn)`; confirm with `grep -n "UPDATE agent_runs" src/ app/` that every terminal-status write goes through this function, and emit beside any that does not. `builder_turn`: inside `if patch and payload.apply:` after `update_agent`: `log_safe(user_id=user["id"], action="agent.builder.proposal_decided", resource=f"agent:{agent_id}", params={"decision": "approve"})` and `record("agent.proposal_decided", actor=user, object_id=agent_id, source_ref=("agent_builder", f"{agent_id}:{turn_key}"), attrs={"decision": "approve", "kind": "builder"})` with `turn_key` the request's own turn or session id when `BuilderTurnRequest` carries one, else `uuid4().hex`. `update_agent_memory`: when `payload.action == "approve"` and the note was `pending` → `record("agent.proposal_decided", actor=user, object_id=agent_id, source_ref=("agent_memory", memory_id), attrs={"decision": "approve", "kind": "memory"})`; `delete_agent_memory`: when the loaded note's `status == "pending"` → the same with `"reject"`.
- [ ] **Step 6: Sessions.** In `process_session` after `repo.upsert_summary(...)`, unless `is_chat_export(session_key, str(session_id))`: `actor = users_repo().get_by_id(user_id) if user_id else username` (a `username` that is not an e-mail, or an unresolvable owner → `actor=None, actor_kind="system"`); `client = client_sessions client for session_id when the session also arrived as telemetry, else "claude_code"`; `record("session.ended", actor=actor, actor_kind=..., occurred_at=summary.get("ended_at"), object_id=str(session_id), client_kind="cli", client_name=client, duration_ms=(summary.get("active_seconds") or 0) * 1000, source_ref=("usage_session", session_key), upsert=True, attrs={"turns": summary.get("user_messages"), "tool_calls": ..., "tool_errors": ..., "mcp_calls": ..., "model": summary.get("primary_model"), "origin": summary.get("origin"), "tokens_in": <the summary's input-token total when it has one>, "tokens_out": <output-token total>})`.
- [ ] **Step 7: Bridge.** `install_client_record(mcp)` in `cli/mcp/server.py`, called at start-up.
- [ ] **Step 8: Verify by running it** — `.venv/bin/pytest tests/test_mcp_server.py tests/test_mcp_http.py tests/test_mcp_streamable_caller_id.py tests/test_mcp_oauth_handshake.py tests/db_pg/test_agent_runs*.py tests/test_agent_builder*.py tests/test_session_processors*.py -q` (what the impacted lane selects) → pass; `python3 scripts/verify_syncmap.py` clean; with the local server running, one `tools/call` through `/api/mcp/http` with a PAT shows a `tool.called` row with `client_name` set.
- [ ] **Step 9: Commit** — `git add src/repositories/agent_runs_pg.py src/product_events/emit.py app/api/agent_builder.py app/api/agents_admin.py app/api/mcp/tools_generator.py app/api/mcp/client_name_capture.py app/api/mcp_streamable.py app/api/mcp_http.py cli/mcp/server.py services/session_processors/usage.py tests/test_mcp_client_name.py && git commit -m "feat(product-events): agent, MCP and coding-agent session seams; MCP client name capture"`.

---

### Task 7: Active person and backfill (§7, §8)

**Files:**
- Create: `src/product_events/active.py`, `src/product_events/backfill.py`
- Test: `tests/test_product_events_active.py` (§13 — non-obvious logic), `tests/db_pg/test_product_events_backfill.py` (§13 — non-obvious logic; plus Review Focus 4)

**Interfaces:**
- Consumes: Task 1 repo (`append`, `state`, `set_state`), Task 2 `record`, `emit.is_person`, `schema.client_kind_for_surface`; the source tables of §8 (`users`, `audit_log`, `chat_sessions`, `chat_messages`, `chat_turns`, `llm_calls`, `chat_message_feedback`, `artifacts`, `artifact_versions`, `artifact_events`, `artifact_comment_threads`, `artifact_comment_replies`, `artifact_reads`, `artifact_usage_events`, `agent_runs`, `usage_session_summary`, `client_sessions`).
- Produces:
  - `active.py`: `ACTIVE_WEEK_SQL: str` — the §7 statement verbatim with `{table}` for the table name (its `tool.called` arm reads `coalesce(attrs->>'reported_by', 'server') = 'server'`); `is_active_event(row: Mapping) -> bool` — the predicate of the `WHERE` for one row (`actor_kind == "person"`, `person_id`, then the five signals, `attrs["turns"] >= 1` for `session.ended`, `attrs.get("reported_by", "server") == "server"` for `tool.called`); `is_active_week(events: Iterable[Mapping]) -> bool` — `any(is_active_event(e) for e in events)`; `active_people_by_week(events: Iterable[Mapping]) -> dict[tuple[str, str], int]` keyed `(instance, iso_week)` with `iso_week = occurred_at.astimezone(UTC).strftime("%G-%V")`.
  - `backfill.py`: `class BackfillRefused(ValueError)` (`code` attribute: `not_live_yet`, `until_after_live_since`); `run(since: datetime, until: datetime | None = None, *, now: datetime | None = None, day: timedelta = timedelta(days=1)) -> dict` → `{"since", "until", "written": int, "skipped": int, "by_event": {event: written}}`; `BUILDERS: tuple[Callable[[Connection, datetime, datetime], Iterator[dict]], ...]` — one generator per §8 source row (`users_builder`, `account_activated_builder`, `chat_builder` (both `chat.message_sent` and `chat.answer_ended`), `chat_feedback_builder`, `artifacts_created_builder`, `artifact_versions_builder`, `artifact_shares_builder`, `artifact_comments_builder`, `artifact_reads_builder`, `agent_runs_builder`, `sessions_builder`, `mcp_tool_calls_builder`), each yielding the keyword arguments of `record` (incl. `occurred_at`, `source_ref`, `ok`, `upsert` for `session.ended`) for rows with `occurred_at` in `[window_start, window_end)`; `run` iterates day windows from `since` to `until`, calls `record(**kwargs)` for every yield, counts `written` when it returns an id and `skipped` when `None` (the row existed).
  - Person resolution in the builders follows §9h: an e-mail whose `users` row has `kind != 'human'` → `actor=None, actor_kind="system"`; an e-mail with no row → the e-mail string; `session.ended` with neither `user_id` nor an e-mail in `username` → `system`. The chat builders take the person from the turn's user message `sender_email` (the participant in a co-session), else `chat_sessions.user_email`; `chat.answer_rated` is yielded with `upsert=True`; `user.*` rows carry `object_id = person_id_for(email)`.

- [ ] **Step 1: Write the failing test `tests/test_product_events_active.py`** (pure, no app):

```python
def _ev(**kw): return {"actor_kind": "person", "person_id": "p1", "ok": True, "trigger": None, "attrs": {}, **kw}

def test_boundaries():
    assert is_active_week([_ev(event="chat.answer_ended")])
    assert not is_active_week([_ev(event="chat.answer_ended", ok=False)])
    assert not is_active_week([_ev(event="chat.message_sent")])
    assert is_active_week([_ev(event="agent.run_ended", trigger="manual")])
    assert not is_active_week([_ev(event="agent.run_ended", trigger="schedule")])
    assert is_active_week([_ev(event="tool.called")])
    assert not is_active_week([_ev(event="tool.called", actor_kind="agent")])
    assert not is_active_week([_ev(event="tool.called", attrs={"reported_by": "client"})])
    assert is_active_week([_ev(event="session.ended", attrs={"turns": 1})])
    assert not is_active_week([_ev(event="session.ended", attrs={"turns": 0})])
    assert not is_active_week([_ev(event="artifact.opened", actor_kind="anonymous", person_id=None)])
    assert is_active_week([_ev(event="artifact.edited")])

def test_sql_and_predicate_agree_on_the_signal_list():
    for event in ("chat.answer_ended", "artifact.created", "artifact.edited", "agent.run_ended", "session.ended", "tool.called"):
        assert f"'{event}'" in ACTIVE_WEEK_SQL
```

- [ ] **Step 2: Run it** — FAIL; **Step 3: write `active.py`**; **Step 4: run it** — PASS.
- [ ] **Step 5: Write the failing test `tests/db_pg/test_product_events_backfill.py`** (`pg_only`; `pg_engine` with the schema at head; seed through SQL: one human user `u1` (`ana@example.com`), one `kind='system'` user `sys` (`scheduler@system.local`), two chat sessions (one for each) with a user and an assistant message each, one `chat_message_feedback`, one artifact with versions 1 and 2, one `agent_runs` row (`succeeded`, `trigger_kind='manual'`, `triggered_by_user_id='u1'`), one `usage_session_summary` (`user_messages=3`), one `audit_log` `mcp.tool_call` row with `result='success'` and one with `result NULL`; `live_since = now`; switch on through `monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)`):

```python
def test_backfill_builds_the_rows_once(seeded):
    out = backfill.run(SINCE, now=NOW)
    assert out["by_event"] == {"user.created": 1, "chat.message_sent": 2, "chat.answer_ended": 2, "chat.answer_rated": 1,
                               "artifact.created": 1, "artifact.edited": 1, "agent.run_ended": 1, "session.ended": 1, "tool.called": 2}
    rows = {r["event_id"]: r for r in product_events_repo().export_rows(since=SINCE, until=NOW + timedelta(days=1))}
    system_chat = [r for r in rows.values() if r["event"] == "chat.answer_ended" and r["actor_kind"] == "system"]
    assert len(system_chat) == 1 and system_chat[0]["person_id"] is None
    unknown = [r for r in rows.values() if r["event"] == "tool.called" and r["ok"] is None]
    assert len(unknown) == 1
    again = backfill.run(SINCE, now=NOW)
    assert again["written"] == 0 and again["skipped"] == out["written"]

def test_session_ended_rerecord_updates_in_place(seeded):
    backfill.run(SINCE, now=NOW)
    product_events_repo().mark_sent([SESSION_EVENT_ID])
    seeded.bump_session_turns(to=7)
    backfill.run(SINCE, now=NOW)
    (row,) = [r for r in product_events_repo().export_rows(...) if r["event"] == "session.ended"]
    assert row["attrs"]["turns"] == 7 and product_events_repo().backlog()["count"] == 1

def test_backfill_refuses_past_live_since(seeded):
    with pytest.raises(BackfillRefused) as exc: backfill.run(SINCE, until=NOW + timedelta(days=2), now=NOW)
    assert exc.value.code == "until_after_live_since"
```

- [ ] **Step 6: Run it** — FAIL; **Step 7: write `backfill.py`**; **Step 8: run it** — PASS.
- [ ] **Step 9: Verify** — `python3 scripts/verify_syncmap.py` clean (every literal `attrs` key in the builders is in `ATTR_KEYS`); `.venv/bin/pytest tests/test_product_events_active.py tests/db_pg/test_product_events_backfill.py -q` → pass.
- [ ] **Step 10: Commit** — `git add src/product_events/active.py src/product_events/backfill.py tests/test_product_events_active.py tests/db_pg/test_product_events_backfill.py && git commit -m "feat(product-events): active-person rule and backfill"`.

---

### Task 8: Documentation, glossary, C4, user page, changelog (§11)

**Files:**
- Create: `app/user_docs/usage-reporting.md`, `changelog.d/product-events.md`
- Modify: `app/documentation.py` (`_gate_product_events`, `FEATURE_GATES["product_events"]`), `docs/feature-flags.md` (one row), `GLOSSARY.md` (new `## Usage Reporting` area after `## Usage`, before `## CLI`, the §11 text verbatim), `app/agnes_features/pages/governance.md:48` and `docs/on-prem-deployment.md:1551` + Appendix A (the §11 replacements verbatim), `docs/c4/l3/api/components.dsl`, `docs/c4/l3/worker/components.dsl`, `docs/c4/model/external-systems.dsl`, `docs/c4/l3/api/relationships.dsl`, `docs/c4/l3/worker/relationships.dsl`, `docs/c4/model/relationships.dsl`, then `docs/c4/MODEL.md` + `docs/c4/DIAGRAMS.md` (generated)

**Interfaces:**
- Consumes: the switch name `product_events` (Task 3), `app/switches.py::switch_value`, the route and CLI names of Task 4, the section vocabulary `app/documentation.py::SECTIONS` (`Help and privacy`), the C4 element ids `apiArtifacts`, `apiChat`/`apiAgents`/`apiMcp`/identity components, `appState`, `wkRuntime` (read `docs/c4/MODEL.md` for the exact ids), `python3 scripts/c4.py generate` and `check`.
- Produces: the user page (front matter `title: Usage reporting`, `summary`, `section: Help and privacy`, `order` after `privacy-and-your-data.md`, `requires: product_events`) with sections *What a product event is*, *What is recorded* (the §1.2 event names in plain words), *What never leaves the instance*, *Where an admin sees the status* (the `/admin/server-config` section `product_events`, `agnes admin product-events status`), *The include_person setting*; C4 components `apiProductEvents` ("Product events" — emitter library, admin routes, MCP client-name capture, "Python"), `wkProductEventsJobs` ("Product-event jobs" — flush, prune, backfill), software system `usageReceiver` ("Usage receiver" — the operator-configured HTTPS endpoint, tag `Vendor`), relationships `apiProductEvents -> appState "Product events outbox, delivery state and MCP client names" "SQL"`, `apiProductEvents -> usageReceiver "Test send" "HTTPS"`, `wkProductEventsJobs -> usageReceiver "Product events as JSON batches" "HTTPS"`, `wkProductEventsJobs -> appState "Claims, sends and prunes the outbox" "SQL"`, `wkRuntime -> wkProductEventsJobs "product-events flush, prune and backfill jobs" "in-process"`, and from the chat, artifacts, agents, MCP and identity API components `-> apiProductEvents "Records product events" "in-process"`, L1 `agnes -> usageReceiver "Product events as JSON batches" "HTTPS"`; the changelog fragment (`### Added`: product events table + reporting + admin API/CLI + user page; `### Changed`: MCP tool-call audit carries the client; error payloads count as errors; SSO first sign-in writes `user.create`; user activation audits; builder approvals audited; data-refresh failures recorded; `### Internal`: the two helpers moved into `src/product_events/sink.py`).

- [ ] **Step 1: Write the user page and the gate**; `.venv/bin/pytest tests/test_user_documentation.py -q` (or the documentation test the impacted lane selects) → pass, and `GET /api/documentation` lists the page only with the switch on.
- [ ] **Step 2: Glossary, feature-flags row, the two shipped-promise edits and the Appendix A row** (verbatim from §11).
- [ ] **Step 3: C4 DSL, then `python3 scripts/c4.py generate && python3 scripts/c4.py check`** → clean.
- [ ] **Step 4: Write `changelog.d/product-events.md`**; `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_c4_model.py -q` → pass; `python3 scripts/verify_syncmap.py` clean.
- [ ] **Step 5: Commit** — `git add app/user_docs/usage-reporting.md app/documentation.py docs/feature-flags.md GLOSSARY.md app/agnes_features/pages/governance.md docs/on-prem-deployment.md docs/c4 changelog.d/product-events.md && git commit -m "docs(product-events): user page, glossary, C4, on-prem promise, changelog fragment"`.

---

## After integration (the session running `/agnes-build`)

1. `python3 scripts/verify_syncmap.py`; the five new test files; `.venv/bin/pytest tests/ connectors/ --lane smoke -n 4 -q`.
2. §13 live run on a local Postgres-backed server (`local-chat-ui` skill; `DATABASE_URL` set, switch on, `endpoint` pointing at a local receiver script through a patched `validate_and_resolve` or an `https` tunnel): `agnes admin product-events send-test`, one chat turn, one artifact publish, one MCP tool call, then `agnes admin product-events export` and the §7 query over the export.
3. PR body: each new test with its CLAUDE.md exception (`test_product_events_api` — basic coverage of a new feature; `test_product_events_schema` — security property; `test_product_events_backfill`, `test_product_events_active` — non-obvious logic; `test_mcp_client_name` — basic coverage), the deviations above, and the note that the outbox methods are copied from `artifacts_pg.py` rather than shared because the artifact outbox is to be retired.
