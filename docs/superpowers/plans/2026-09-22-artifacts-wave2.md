# Artifacts Wave 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give artifacts live catalog data (shared under a technical user, or per viewer with row policies), opt-in readership with change webhooks, and guest-submitted proposals.

**Architecture:** One Alembic revision extends the wave-1 tables (artifact data settings, `artifact_data_snapshots`, `artifact_reads`, `artifact_webhooks`, `may_propose` on invitations, `artifact_audience_group_ids` on service accounts). A `queries.json` object travels in the version bundle and is validated at publish and at execution. A new `src/artifacts/live_data.py` service runs the queries through the same server-side query path as `POST /api/query` under either the artifact's service account or the viewer, honours the author-set cadence, caches viewer results in the coordination backend and stores shared snapshots in the object store. The reader host mints a per-document data token and serves three `/data` routes; a vendored helper `agnes-artifact.js` exposes `Agnes.data/refresh/freshness/onData/live`; the reader chrome shows freshness. Shared refreshes run as a deduplicated worker job. Sharing enforces the service account's audience. Readership rows are written on document serve; webhooks reuse `app/chat/webhook_delivery.py`.

**Tech Stack:** as wave 1 (FastAPI, SQLAlchemy/Alembic PG-only, `S3ObjectStore`, coordination kv/leases, worker job kinds, slowapi, Typer, FastMCP, Jinja2 + vanilla JS, Playwright e2e).

**Spec:** `docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md` (product decisions in #2502, update of 2026-09-22). Wave 1 code lives under `src/artifacts/`, `app/artifacts/`, `app/api/artifacts*.py`, `app/api/artifacts_reader.py`, `cli/commands/artifact.py`, MCP `artifact_*` tools; DB tables and audit actions keep their wave-1 names (`publications`, `publication.*`).

## Global Constraints

- Everything in wave 1's Global Constraints (`docs/superpowers/plans/2026-09-15-publications.md`) still applies: PG-only repos, gates, cohort/audit/docs entries per route, `--ds-*` tokens, command UX, `changelog.d/` fragment (`changelog.d/artifacts-wave2.md`, written once in the last task), NO `Co-Authored-By` trailer, vendor-neutral copy, "Artifact" noun.
- Branch: `claude/artifacts-wave2`, created from `claude/publications-integration` (PR #2527); builders merge that branch into their worktree first.
- Live data are for signed-in readers only; a data route never answers a caller without an Agnes identity except with `403 sign_in_required`.
- Every data call re-checks: artifact not trashed, `share_generation` unchanged, caller's current access, audience rule satisfied.
- Queries: read-only catalog SQL; reject at publish AND at execution anything outside the allowlist (`_assert_select_only` plus: no `read_*`/`glob`/`http`/`ATTACH`/`INSTALL`/`LOAD`/`COPY`/`EXPORT`, no file paths in `FROM`/`JOIN` — reuse the guards `app/api/query.py` already applies).
- Cadence: `refresh_min_interval_s` (default 3600, min 60) per artifact in `shared`, per viewer in `viewer`.
- Limits (`artifacts.limits.*`, editable in `/admin/server-config`): `max_rows_per_query` 5000 (hard 50000), `query_timeout_s` 60, `max_result_bytes` 5 MiB per query, `max_refreshes_per_day` 500 per artifact, `viewer_cache_ttl_s` = the artifact's cadence.
- Data token: HS256 via `app/auth/jwt.py`, `typ="artdata"`, claims `{art, ver, qh (queries hash), sub|null, gen (share_generation), exp (15 min)}`; sent as `Authorization: Bearer`; never in a cookie; never logged.
- CSP on content documents: `connect-src <artifacts host origin>` (was `'none'`); nothing else changes.
- Run tests with the shared interpreter `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/python -m pytest … -q`; PG tests on the default `pgserver` backend; OpenAPI snapshot via `TESTING=1 … scripts/generate_openapi.py`.

---

### Task 1: Schema, models, repositories

**Files:**
- Create: `migrations/versions/0123_artifacts_live_data.py` (down_revision = current head; append to `migrations/shipped_revision_ids.txt`)
- Modify: `src/models/publications.py` (new columns on `Publication`, `PublicationInvitation`; new models `ArtifactDataSnapshot`, `ArtifactRead`, `ArtifactWebhook`), `src/models/users*.py` or wherever the `users` model lives (`artifact_audience_group_ids` JSONB nullable), `src/repositories/publications_pg.py` (+ methods below), `src/repositories/users_pg.py` (+ audience getters/setters for service accounts)
- Create: `src/repositories/artifact_data_pg.py`, `src/repositories/artifact_reads_pg.py`, `src/repositories/artifact_webhooks_pg.py`; register PG-only in `src/repositories/__init__.py` (`artifact_data_repo`, `artifact_reads_repo`, `artifact_webhooks_repo`)
- Modify: `scripts/migrate_duckdb_to_pg/__init__.py` `_PK_COLUMNS` for composite keys
- Test: `tests/db_pg/test_artifact_data_pg.py`, `test_artifact_reads_pg.py`, `test_artifact_webhooks_pg.py`, extend `tests/db_pg/test_publications_pg.py`; `tests/db_pg/test_alembic_roundtrip.py` drift stays green

**Interfaces (Produces):**
- `publications` gains `data_mode text default 'none'`, `data_identity_user_id text null`, `refresh_min_interval_s int default 3600`, `remote_allowed bool default false`, `readership_enabled bool default false`, `share_generation int default 0`, `public_snapshot_allowed bool default false`; `publication_versions` gains `queries_key text null`, `queries_hash text null`; `publication_invitations` gains `may_propose bool default true`; `users` gains `artifact_audience_group_ids jsonb null`.
- `artifact_data_snapshots(publication_id, query_name) pk, generation int, version_number int, queries_hash text, object_key text, row_count int, bytes bigint, columns jsonb, refreshed_at timestamptz, refreshed_by text, last_error text null, truncated bool`.
- `artifact_reads(id pk 'ard_<hex>', publication_id, version_number, user_id null, guest_id null, anonymous bool, source text, read_at)` with index `(publication_id, read_at desc)`.
- `artifact_webhooks(id pk 'awh_<hex>', publication_id, url, secret_hash, events jsonb, active bool, created_by, created_at, failures int)`.
- `PublicationsPgRepository`: `set_data_settings(publication_id, **fields)`, `bump_share_generation(conn, publication_id) -> int` (called by rotate-link, trash, sharing changes), `set_version_queries(conn, publication_id, number, *, queries_key, queries_hash)`.
- `ArtifactDataPgRepository(engine)`: `get(publication_id, query_name)`, `list(publication_id)`, `upsert(conn, …all columns…)`, `latest_generation(publication_id) -> int`, `delete_for(publication_id) -> list[str]` (keys for the outbox).
- `ArtifactReadsPgRepository`: `record(*, publication_id, version_number, user_id, guest_id, anonymous, source, window_s=900) -> bool` (returns False when a row for the same reader exists inside the window), `list(publication_id, *, limit=200)`, `summary(publication_id) -> {readers, anonymous, last_read_at, by_version}`.
- `ArtifactWebhooksPgRepository`: `create(publication_id, *, url, secret_hash, events, created_by)`, `list(publication_id)`, `delete(publication_id, webhook_id)`, `record_failure(webhook_id)`.
- `UsersPgRepository`: `set_artifact_audience(user_id, group_ids: list[str] | None)`, `artifact_audience(user_id) -> list[str] | None` (None = not usable for artifacts), `list_artifact_backing_accounts() -> list[dict]`.

Steps: failing contract tests → models + migration mirroring them → repos → registry → run `tests/db_pg/test_alembic_roundtrip.py::test_no_model_migration_drift`, `tests/test_alembic_revision_ratchet.py`, the three contract tests, `tests/test_repository_registry*.py`, `tests/db_pg/test_data_migration.py` → commit `feat(artifacts): live-data, readership and webhook tables (0123)`.

---

### Task 2: Query manifest, validation, execution service

**Files:**
- Create: `src/artifacts/queries.py` (manifest model + validation), `src/artifacts/live_data.py` (execution, cadence, caching, snapshots), `src/artifacts/query_runner.py`
- Modify: `app/api/query.py` — extract the body of `execute_query` that runs one validated SQL under a user dict into `run_catalog_query(sql: str, *, user: dict, max_rows: int, timeout_s: int) -> QueryResult` (columns, rows, truncated, bytes_scanned) used by both the route (unchanged behaviour, existing tests stay green) and the artifacts runner
- Modify: `src/artifacts/service.py` — `create`/`submit_version` accept `queries: list[dict] | None`, validate through `queries.validate_manifest`, store `queries.json` next to `index.html`, set `queries_key`/`queries_hash`; new methods `data_settings(...)`, `set_data_settings(*, actor, publication_id, data_mode, data_identity_user_id, refresh_min_interval_s, remote_allowed, public_snapshot_allowed)` (owner/manage; `shared` requires an account whose audience covers the artifact's current share groups → else `409 audience_exceeded`)
- Test: `tests/artifacts/test_queries.py`, `tests/artifacts/test_live_data.py` (PG + `FakeObjectStore` + a fake runner), `tests/test_query_runner_extraction.py` (route behaviour unchanged)

**Interfaces (Produces):**
- `src.artifacts.queries.validate_manifest(raw: dict, *, remote_allowed: bool, catalog) -> Manifest` raising `PublicationError("invalid_queries", 422, …)`; `Manifest.hash -> str`; `Manifest.queries: list[Query(name, sql, description, max_rows)]`; names `^[a-z][a-z0-9_]{0,63}$`, ≤ 50 queries.
- `src.artifacts.live_data.LiveDataService(repo, data_repo, store, runner, cache, limits)` with `manifest_for(publication) -> dict` (what `/data` returns), `snapshot(publication, name) -> dict|None`, `refresh_shared(publication, *, actor_user_id) -> {"generation", "results": {...}, "next_allowed_at"}` (runs under `data_identity_user_id`, honours cadence via the snapshot's `refreshed_at`, writes objects `artifacts/{id}/data/{name}.json` then upserts rows in one transaction with a fencing check `generation > latest and version_number == head`), `refresh_viewer(publication, *, viewer: dict) -> {...}` (runs as `viewer`, caches in `coordination().kv_set(f"artdata:{id}:{user}:{qh}", …, ttl_s=cadence)`, never stores), `can_refresh(publication, viewer) -> bool`, `next_allowed_at(...)`.
- `src.artifacts.query_runner.CatalogRunner.run(sql, *, user, max_rows, timeout_s) -> QueryResult` (thin adapter over `run_catalog_query`); tests inject a fake.
- Empty result is a success (`rows=[]`), never an error.

Steps: tests for manifest validation (names, allowlist, remote refusal, hash stability) → tests for shared refresh (stores, fences, cadence refusal returns last + `next_allowed_at`), viewer refresh (cached per user, not stored, policy-bound user dict passed through), failure keeps last snapshot with `last_error` → implement → commit `feat(artifacts): query manifest and live-data service`.

---

### Task 3: Reader host — data token, `/data` routes, helper script, freshness chrome

**Files:**
- Modify: `app/artifacts/headers.py` (`connect_src` = asset origin), `app/artifacts/reader_auth.py` (`mint_data_token`, `verify_data_token`, `DataContext`), `app/api/artifacts_reader.py` (routes below; inject `data-token` + helper tag in `_menu_tail`/document tail; freshness bar in trusted chrome for `/review` and the reader menu panel), `app/web/static/artifacts/agnes-artifact.js` (new, vendored helper), `app/web/static/artifacts/reader-menu.js` (freshness + Refresh control from `Agnes.freshness()`; "Data as of …", last error, truncation), `src/audit_posture.py`, `docs/api-reference.md`
- Test: `tests/test_artifacts_data_routes.py`, `tests/test_artifacts_headers.py` (connect-src), `tests/db_pg/test_artifacts_data_reader_pg.py`

**Interfaces (Produces):**
- Reader routes (all `_require_host_scope`, bearer data token, `Cache-Control: private, no-store`): `GET /p/{s}/data` → manifest (`queries`, `mode`, `freshness`, `can_refresh`, `next_allowed_at`), `GET /p/{s}/data/{name}` → `{columns, rows, refreshed_at, stale_seconds, truncated, generation}` (`viewer` mode: the caller's cached result or `409 refresh_required`), `POST /p/{s}/data/refresh` → `shared`: `202 {job_id, generation, next_allowed_at}` after enqueueing `artifacts-refresh` (Task 4) or `200` with the last snapshot when inside the cadence; `viewer`: `200` with results; anonymous/guest → `403 sign_in_required`; `GET /p/{s}/data/jobs/{job_id}` → status.
- Token minted in `_document_response` for signed-in readers only (claims per Global Constraints), placed on the helper tag as `data-token`; `verify_data_token(request, share_id)` re-resolves the publication, checks `gen == share_generation`, status not trashed, caller's `effective_level ≥ read`, audience rule.
- Helper API exactly as the spec §2.3; `Agnes.live(seconds)` polls `/data` (not refresh) and never below the cadence; pauses when `document.hidden`.
- `/context` gains a `live_data` section (routes, helper, modes, sign-in rule).

Steps: header/CSP test → token tests (wrong artifact, stale generation, anonymous, expired) → route tests with a fake `LiveDataService` → helper served from `/_static/agnes-artifact.js` allowlist → Playwright check that a Markdown artifact using `Agnes.data` renders a table from a stored snapshot → commit `feat(artifacts): data token, /data routes and the reader helper`.

---

### Task 4: Worker refresh job, audience rule, admin service-account setting, settings API

**Files:**
- Modify: `app/worker/kinds.py` (`artifacts-refresh` kind, `LIGHT_LANE`, lease `artifacts-refresh:{publication_id}`, idempotent on `generation`), `app/api/sharing.py` + `app/services/library_sharing.py` (audience check on `PUT /api/sharing/publication/{id}`: every requested group must be in the backing account's audience when `data_mode=shared`; bump `share_generation`), `app/api/admin_service_accounts.py` (`PUT /api/admin/service-accounts/{id}/artifact-audience {group_ids|null}`, `require_admin`, audit `user.updated`-family action or new `artifact.audience.update` in `src/audit_events.py`), `app/api/artifacts.py` (`GET/PUT /api/artifacts/{id}/data-settings`, `POST /api/artifacts/{id}/data/refresh` for scripts, `GET /api/artifacts/{id}/data`), `src/audit_posture.py`, `docs/api-reference.md`, `tests/test_documentation_api_triple_surface.py::_COHORT`
- Test: `tests/artifacts/test_refresh_job.py`, `tests/test_artifacts_audience_rule.py`, `tests/test_admin_service_account_audience.py`, `tests/test_artifacts_data_settings_api.py`

**Interfaces (Produces):** job payload `{"publication_id", "requested_by", "generation"}`; `enqueue_refresh(publication_id, actor_user_id) -> job_id` in `src/artifacts/live_data.py` (dedup: an existing queued/running job for the id is returned instead of a new one); audience helper `app.artifacts.access.audience_ok(publication, group_ids) -> bool`; admin route above; settings routes above (owner/manage; `409 audience_exceeded` when switching to `shared` with an account whose audience does not cover current shares).

Steps: tests first (dedup, fencing, audience refusal on share and on settings, admin route gate) → implement → commit `feat(artifacts): shared refresh job, audience rule, data settings`.

---

### Task 5: Readership and webhooks

**Files:**
- Modify: `app/api/artifacts_reader.py` (record a read on head/version/review responses when `readership_enabled`; `X-Robots`… unchanged; page shows "Reads are recorded" in the reader menu About panel), `app/api/artifacts.py` (`GET /api/artifacts/{id}/reads`, `GET/POST/DELETE /api/artifacts/{id}/webhooks`), `src/artifacts/service.py` (`notify_changed(publication_id, kind)` called after version submit/promote, comment create/reply, read recorded, proposal — enqueues `webhook-deliver` via `app/chat/webhook_delivery.py` for each active `artifact_webhooks` row with payload `{event: "artifact.changed", artifact_id, url, kinds: [kind], ts}`), `src/audit_events.py` (`artifact.read` read-category, `artifact.webhook.create/delete`), `src/audit_posture.py`, `docs/api-reference.md`, `_COHORT`
- Test: `tests/test_artifacts_readership.py` (one row per 15 min, anonymous for public, off by default), `tests/test_artifacts_webhooks.py` (registration validation via `validate_and_resolve`, payload shape, delivery enqueued once per event)

Commit `feat(artifacts): readership and change webhooks`.

---

### Task 6: Guest proposals

**Files:**
- Modify: `src/artifacts/service.py` (`submit_version` accepts a guest actor `{guest_id}` when the invitation has `may_propose`; state `proposed`, `author_guest_id`; queries in a guest proposal are validated but the proposal never executes or changes data settings), `app/api/artifacts_reader.py` (`POST /p/{s}/versions` with `X-Publication-Guest`), `app/api/artifacts.py` (invitation create/update accepts `may_propose`), review page shows the queries diff next to the content diff, `/context` documents it
- Test: `tests/test_artifacts_guest_proposals.py`, PG variant

Commit `feat(artifacts): guests may submit proposed versions`.

---

### Task 7: CLI, MCP, skill

**Files:**
- Modify: `cli/commands/artifact.py` (`agnes artifact data ID [--refresh] [--json]`, `agnes artifact data-settings ID --mode … --identity … --cadence … --remote/--no-remote`, `agnes artifact reads ID`, `agnes artifact webhook add|list|remove`, `agnes artifact create/update --queries FILE.json`), `cli/commands/admin_artifacts.py` (`agnes admin artifacts audience ACCOUNT --groups …|--clear`), `app/api/mcp/foundation_tools.py` (`artifact_data`, `artifact_refresh`, `artifact_data_settings`, `artifact_reads`, `artifact_webhook_add`; `artifact_create`/`artifact_update`/`artifact_propose` gain `queries`), new built-in skill `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-live-data/SKILL.md` (how to write `queries.json`, show "Data as of …", Refresh control, shared vs viewer, sign-in rule), `tests/test_mcp_http.py` pinned set, `_COHORT`
- Test: `tests/cli/test_artifact_cli.py` (+cases), `tests/test_artifacts_mcp.py` (+cases), `tests/test_builtin_marketplace.py`

Commit `feat(artifacts): CLI/MCP for live data, readership, webhooks; live-data skill`.

---

### Task 8: Web UI

**Files:**
- Modify: `app/web/templates/artifact_detail.html` + `app/web/static/js/artifacts.js` (panels: **Data** — mode, backing account picker limited to accounts with an audience covering current shares, cadence, remote toggle, last refresh/generation/error, "Refresh now"; **Readers** — summary + list when enabled, the enable switch; **Webhooks** — add/list/remove; invitation rows show "may propose"), `app/web/router.py` (contexts), admin service-account page (`artifact audience` field), rail unchanged
- Test: `tests/test_artifacts_web.py` (+cases), `tests/test_design_system_contract.py` stays green; Playwright screenshots of the three panels

Commit `ui(artifacts): data, readers and webhooks panels`.

---

### Task 9: Docs, C4, e2e, changelog

**Files:**
- Modify: `docs/artifacts.md` (Live data, Readership, Webhooks, Guest proposals, admin audience), `docs/api-reference.md`, `docs/feature-flags.md` (no new flag; limits table), `docs/c4/l3/api.dsl` (`apiArtifacts -> analytics "runs artifact queries"`), `l3/worker.dsl` (`wkArtifactsRefresh`), re-render; `tests/e2e/publications/test_publications_e2e.py` (+ shared refresh stores and serves, viewer refresh respects a row policy and is not stored, public reader refused, reload without re-query, read recorded once per window, guest proposal promotable, audience rule refuses over-sharing); `changelog.d/artifacts-wave2.md`
- Verification: `scripts/verify_syncmap.py` 0 blocking, `--lane fast`, e2e stack run

Commit `docs(artifacts): wave 2 docs, C4, e2e, changelog`.

## Dependency graph

```
T1 schema ─► T2 service ─► T3 reader ─┬─► T7 CLI/MCP/skill ─┐
                          └► T4 job/audience ─┤                  ├─► T9
                          └► T5 readership ───┤─► T8 web UI ─────┘
                          └► T6 guests ───────┘
```

T1 first (migration); T2 next; T3–T6 in parallel worktrees; T7/T8 after T3–T6; T9 last; integrator serialises the migration and writes the fragment.
