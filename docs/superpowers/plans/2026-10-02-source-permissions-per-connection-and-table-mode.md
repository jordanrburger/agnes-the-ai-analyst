# BigQuery enforcement mode per connection and per table — rework plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development.

**Status:** implemented in PR #3150, which is still open when this plan lands. It supersedes the spec on how the mode is chosen: a connection without a mode reads as `service`, and a table may override its connection. `docs/source-permissions.md`, added by PR #3150 and absent from `main` until it merges, describes that behaviour.

**Goal:** Replace the single instance-wide BigQuery enforcement switch with a mode on each BigQuery source connection plus an optional per-table override, decided per table at every read.

**Spec:** `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md` (map ticket 04: mode per connection, exception per table). This plan amends Phase 1 (`2026-09-30-source-permissions-phase1-bigquery-passthrough.md`), Task 3, and every later task that asked a global question.

## Decisions (user, 2026-10-02)

- The mode is set on a BigQuery **source connection** in the Data tab (`/admin/data-sources`), and optionally overridden on a **table** in its edit dialog (`/admin/tables`, BigQuery modal): `inherit` (default) | `service` | `passthrough`.
- Effective mode of a registry row = table override if set, else the mode of the row's connection (`connection_id`, or the default BigQuery connection when NULL), else `service`.
- The server-config field, the `bigquery_enforcement_mode` switch and the `data_source.bigquery.enforcement_mode` instance.yaml key are removed (not an alternative source).
- A statement that references BigQuery tables of both effective modes is refused: `mixed_enforcement_unsupported` (400) with a hint to split the query or align the modes.
- Table-less decisions (Google sign-in scope, `/me/connections` card "required", the user-docs gate, data-app viewer and artifact session checks that have no table) ask "does this instance have any passthrough BigQuery table" (`any_bigquery_passthrough()`).
- Out of scope: making non-default BigQuery connections queryable (multi-project). Separate PR.

## Global constraints

Unchanged from the Phase 1 plan: no comments on added lines, runtime-resolved config (no env var / knob), PG-only new app-state (Alembic only; DuckDB app-state must fail clean — on DuckDB the table override is unavailable and reads as `inherit`, its write answers the typed 501), CHANGELOG fragment updated, REST × CLI × MCP parity per the sync-map, no customer content in shipped files.

## Tasks

### R1: Model and resolver
- Alembic revision adding nullable `table_registry.enforcement_mode` (`service`|`passthrough`; NULL = inherit), SQLAlchemy model, PG repo read/write, DuckDB repo returns NULL.
- `src/source_access/modes.py`: `connection_enforcement_mode(conn_row)`, `effective_enforcement_mode(row)`, `any_bigquery_passthrough()`; unknown/invalid stored values fail closed to `passthrough`; unreadable registry/connection fails closed.
- Remove the instance-wide resolution, the switch, the server-config field and validator, `_reject_enforcement_mode_off_default`, `enforcement_mode_default_connection_only`.
- Write-time gates move to the new granularity: setting `passthrough` on a connection or table is refused 409 when any affected row is `materialized` (`passthrough_blocked_by_materialized`) or the DuckLake catalog is a DuckDB file (`passthrough_blocked_by_ducklake_file_catalog`); registering a `materialized` row under a passthrough connection/override is refused `local_copy_forbidden`. Run-time fail-closed rules stay, per row.
- API: connection create/update accept `config.enforcement_mode` on any BigQuery connection; `PUT /api/admin/registry/{id}` and the register endpoints accept `enforcement_mode`; responses expose `enforcement_mode` and `effective_enforcement_mode`. CLI + MCP parity per sync-map.

### R2: Per-row decisions on every read path
- `/api/query`: classify the referenced BigQuery rows by effective mode; all passthrough → the existing passthrough path; all service → the existing service path; mixed → `mixed_enforcement_unsupported`. Same for the remote-select / scan / estimate / sample / download / manifest / pull / catalog profile / admin previews / MCP per-table / hybrid / attachments / artifacts live data / rich selection / data-app viewer paths: each decides from the rows it touches.
- Backstop: the service BigQuery secret/ATTACH stays on read connections while any service-mode BigQuery row exists, but no passthrough row is ever readable through it — the orchestrator does not publish a master view for a passthrough row (or publishes one the reader refuses), and the DuckLake/plain readers refuse a statement touching one. When every BigQuery row is passthrough, the previous no-ATTACH backstop applies.
- Table-less sites switch to `any_bigquery_passthrough()`.
- Update the static transport guard allowlist reasons where they change.

### R3: UI, docs, demo
- Data tab: the BigQuery connection form gets the mode select with the prerequisites hint; the tables BigQuery modal gets `inherit/service/passthrough` showing the inherited value.
- Remove the server-config row; re-record the a11y allowlist for affected pages.
- Docs (`docs/source-permissions.md`, `DEPLOYMENT.md`, `DATA_SOURCES.md`, `api-reference.md`, user docs page gate), changelog fragment, GLOSSARY.
- e2e test and the local demo seed set the mode on the connection (and one table override) instead of server-config; re-run live e2e + the BigQuery-direct comparison + a mixed-query refusal.
