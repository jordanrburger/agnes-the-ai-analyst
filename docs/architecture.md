# Architecture — Detailed Reference

Comprehensive architectural overview of the Agnes platform (v2). For the picture
first, see [`../ARCHITECTURE.md`](../ARCHITECTURE.md#visual-overview) — the layered
platform diagram, the analyst loop, and query routing, in
[`diagrams/`](diagrams/).

## Runtime shape

An Agnes instance serves the web, the API and chat from **one app process**
(`AGNES_ROLE=all`, one uvicorn worker), behind Caddy when the proxy runs
(the `tls` profile; otherwise on port 8000 directly), with the **in-memory
coordination backend and no Redis**. That is the shape to design for.
Other containers (`scheduler`, the optional `telegram-bot`) are separate
processes but serve no web traffic; a live notification the Telegram bot
publishes reaches the app's WebSocket only when coordination is `redis`.

The shipped configurations add Redis in two opt-in shapes only:

| Shape | What runs | Web/API processes behind the proxy |
|---|---|---|
| Default | `app` (+ `scheduler`, sidecars) | one |
| Extraction worker lane (`extraction_worker_enabled` in `infra/modules/customer-instance/`, which also provisions Redis; by hand, `--profile extraction-worker` in `docker-compose.yml` plus a Redis you run) | `app` plus one or more `extraction-worker` containers in the `worker` role that run extraction jobs and serve only internal health checks, and Redis so they share leases, counters and pub/sub with `app` | still one: with the shipped upstream defaults the proxy sends every request to `app` |
| Role-split profile `mtier` (`docker-compose.mtier.yml`, `deploy/caddy/Caddyfile.mtier`, `scripts/dev/mtier-smoke.sh`) | `api1`, `api2`, one `gateway`, one `worker`, Redis | two `api` processes plus the single `gateway`; the only shipped shape with more than one |

Other topologies — a hand-built role split that points `AGNES_API_UPSTREAM`
/ `AGNES_GATEWAY_UPSTREAM` at separate services, `UVICORN_WORKERS > 1`, Redis
on one process — pass the startup guards when their prerequisites hold, but
nothing in this repository ships them. A hand-built split that needs several
api processes runs them as single-process replicas listed in
`AGNES_API_UPSTREAM`, which Caddy balances per request by requests in flight
([`DEPLOYMENT.md`](DEPLOYMENT.md#several-single-process-api-replicas)), rather
than as one container with `UVICORN_WORKERS > 1`.

Text in this document about replicas, takeover or "across processes" applies
to those opt-in shapes, and cross-gateway forwarding applies only when more
than one gateway process runs, which no shipped shape does. A feature needs
cross-process fan-out (pub/sub, forwarding) only when a producer and a
consumer can run in different processes: job code the extraction worker
runs, or a feature that must also work in the role-split profile. A route
that must always reach one process goes in the `@gateway` path matcher of
both `Caddyfile` and `deploy/caddy/Caddyfile.mtier`: in the default shape
that is `app`, in the profile its single `gateway`.

## Top-Level Module Map

```
agnes-the-ai-analyst/
├── src/                  Core engine
│   ├── db.py             DuckDB schema (system.duckdb, analytics.duckdb)
│   ├── orchestrator.py   SyncOrchestrator — ATTACHes extract.duckdb files
│   ├── repositories/     App-state CRUD (sync_state, table_registry, users, …) behind the *_repo() factory
│   ├── profiler.py       Data profiling
│   └── data_apps/        Hosted data-apps registry: config.json + container spec builders
├── connectors/           Data source connectors (extract.duckdb contract)
│   ├── keboola/          extractor.py (DuckDB extension) + client.py (Storage API fallback)
│   ├── bigquery/         extractor.py (remote attach via the DuckDB BQ extension) + materialized SQL
│   ├── jira/             Webhook + incremental parquet → extract.duckdb
│   ├── databricks/       SQL-warehouse materialization, per-query remote execution, UC metric-view sync
│   ├── snowflake/        Materialized extracts + per-query remote execution (DuckDB community extension)
│   ├── sharepoint/       Document crawl + ACL sync (rows describe documents, not tables)
│   ├── mcp/              Universal MCP connector: ingests data from any external MCP server
│   ├── internal/         Agnes serving its own telemetry tables through the same query plumbing
│   └── llm/              Provider-agnostic structured-extraction LLM client (Anthropic, OpenAI-compatible, Vertex)
├── app/                  FastAPI application
│   ├── main.py           App setup, router registration
│   ├── api/              REST API routers (sync, data, catalog, admin, auth, …)
│   ├── auth/             Auth providers + access dependencies
│   └── web/              HTML dashboard routes (+ the SPA shell, app/web/spa.py)
├── web/                  React SPA pages (see frontend-spa.md)
├── cli/                  CLI tool (agnes pull, agnes query, agnes admin)
├── services/             Standalone services (scheduler, telegram_bot, slack_bot, apps_runner sidecar, …)
├── migrations/           Alembic revisions (Postgres app-state)
├── infra/                Terraform: reusable modules/customer-instance (VM, startup script, systemd units)
├── scripts/              Utility and migration scripts (ops/ = VM-side host scripts)
├── config/               Instance configuration templates (instance.yaml.example)
├── tests/                Test suite (connector tests live beside each connector)
└── docs/                 Documentation + metric YAML definitions
```

## System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│  EXTERNAL DATA SOURCES                                          │
│  Keboola Storage  │  BigQuery  │  Jira Cloud  │  CSV/files     │
└──────────┬────────┴─────┬──────┴──────┬────────┴────────────────┘
           │              │             │
           ▼              ▼             ▼
┌─────────────────────────────────────────────────────────────────┐
│  CONNECTORS  (connectors/)                                      │
│  extractor.py per source → extract.duckdb contract             │
└──────────────────────────┬──────────────────────────────────────┘
                           │  /data/extracts/{source}/extract.duckdb
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  SYNC ORCHESTRATOR  (src/orchestrator.py)                       │
│  Scans extracts/, ATTACHes each extract.duckdb,                │
│  creates master views in analytics.duckdb (atomic swap)        │
└──────────────────────────┬──────────────────────────────────────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
     ┌──────────────┐  ┌────────┐  ┌──────────────┐
     │  FastAPI app  │  │  CLI   │  │  Scheduler   │
     │  port 8000    │  │  `da`  │  │  sidecar     │
     └──────────────┘  └────────┘  └──────────────┘
              │
    ┌─────────┴──────────┐
    ▼                    ▼
system.duckdb       analytics.duckdb
(state/registry)    (master views)
```

**Deployment:** Docker Compose. The `app` service runs Uvicorn. The `scheduler` sidecar triggers
sync jobs and the LLM pipeline (session-collector, session analysis, the corporate-memory improvement agent) via
the app's REST API on offset cadences. Optional `full` profile adds telegram-bot.

```bash
docker compose up               # app + scheduler
docker compose --profile full up  # all services
docker compose --profile extract run extract  # one-shot extraction
```

---

## extract.duckdb Contract

Every connector writes to the same directory layout:

```
/data/extracts/{source_name}/
├── extract.duckdb          ← _meta table + views over parquet files
└── data/                   ← parquet files (local connectors only)
    ├── table_a.parquet
    └── table_b.parquet
```

### Source modes

The per-table `query_mode` decides how a source reaches `extract.duckdb`:

- **Batch pull** (`local`; Keboola, local files) — the DuckDB extension downloads tables
  to parquet on a schedule.
- **Remote attach** (`remote`; BigQuery, Snowflake, Databricks, Keboola) — nothing is downloaded;
  queries go to the external engine (see [Remote query engines](#remote-query-engines)).
- **Materialized SQL** (`materialized`; BigQuery, Keboola, Databricks, Snowflake) — the scheduler runs admin-registered SQL and writes
  the result to a parquet under `/data/extracts/<source>/data/`, distributed through the same
  manifest + `agnes pull` flow as local tables. BigQuery rows run through DuckDB and are
  capped by `data_source.bigquery.max_bytes_per_materialize`; Databricks rows run on the SQL
  warehouse through the Statement Execution API (including `MEASURE()` over Unity Catalog
  metric views), capped by result size with `data_source.databricks.max_bytes_per_materialize`.
- **Real-time push** (Jira) — webhooks update parquets incrementally.

### _meta table

Required in every `extract.duckdb`:

```sql
CREATE TABLE _meta (
    table_name   VARCHAR NOT NULL,
    description  TEXT,
    rows         BIGINT,
    size_bytes   BIGINT,
    extracted_at TIMESTAMP,
    query_mode   VARCHAR    -- 'local', 'remote' or 'materialized'
);
```

The orchestrator reads `_meta` to know which tables exist and creates a corresponding
view in `analytics.duckdb` for each row.

### _remote_attach table (optional)

Connectors whose views reference an external DuckDB extension (e.g. Keboola, BigQuery)
must include this table so the orchestrator can re-ATTACH the external source at rebuild time:

```sql
CREATE TABLE _remote_attach (
    alias     VARCHAR,  -- DuckDB alias for the attached source, e.g. 'kbc'
    extension VARCHAR,  -- Extension name, e.g. 'keboola'
    url       VARCHAR,  -- Connection URL
    token_env VARCHAR   -- Name of the env var holding the auth token
);
```

The orchestrator installs/loads the extension, reads the token from the environment, and
ATTACHes the external source so remote views resolve correctly. When `token_env` is empty
the extension has its own auth path instead — for BigQuery the orchestrator fetches an
access token (from the GCE metadata server on a VM) and creates a session-scoped DuckDB
`SECRET` before the ATTACH (Snowflake likewise needs a `SECRET`). This mechanism is generic —
any connector can use it. Auth credentials are never stored in `extract.duckdb`.

**`table_registry` gates the replay, not the file** (`src/remote_attach_gate.py`).
A `_remote_attach` row is only obeyed for a `source_type` that still has at least
one registered `query_mode='remote'` table. The extract directory is derived state
and outlives the registration: unregistering every table of a source (and clearing
its `data_source.<source>` connection) used to leave the row behind, and every
`rebuild()`, every read-only connection open on the legacy analytics backend, and
every app start kept logging into the external warehouse with the stored credential
and running catalog discovery (#2587). An orphan is now skipped with one warning
naming the directory; the gate fails **closed** when the registry cannot be read —
except in the startup extension prewarm, which only `INSTALL`s and sends no
credential anywhere.

**Revocation reaches an ATTACH that already exists.** The DuckLake reader holds
its attaches for the life of the process, so a check that only guarded a *new*
attach would leave a disconnected source queryable — with its credential —
until a restart (CWE-613). Every row is checked on every pass, and a refused
alias that is still attached is `DETACH`ed. To keep that off the per-request
budget the registry view is cached process-wide for
`AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS` (default 30; `0` revalidates every
query) rather than the check being skipped — the rebuild, the ownership
pre-scan and the prewarm always read fresh, so registering a table still takes
effect on the very next rebuild. `TableRegistryRepository.register` / `unregister` (both backends) invalidate
that cache, so any registry write — a registration and a `query_mode` flip as much
as a delete, `register` being an upsert — takes effect immediately in its own
process and within the TTL elsewhere; there is no cross-process invalidation
bus yet. It lives on the repository rather than on each handler because the
writers are spread across four modules and one that forgets is the coupling
failure this whole issue was about.

A remote `_meta` row no registry row backs is dropped from three more surfaces
in the same pass, because each would otherwise keep treating it as live: the
master view, the `sync_state` row (`_build_manifest_for_user` defaults a
registry-less sync_state row to `query_mode='local'`, so it would advertise a
parquet to `agnes pull` that does not exist) and the `view_ownership` claim
(which would park the view name so no live source could ever take it). A
`sync_state` row an earlier rebuild already wrote is left alone: this stops the
orphan being *republished*, it does not delete bookkeeping. Deleting it needs
provenance on the row to be safe, and that provenance now exists:
`sync_state.key_kind` (#2606) records whether `table_id` is a registry id or a
bare name, so an orphan can be told from a live table's row instead of guessed
at — see "Sync state key provenance" below. This
applies on both analytics backends — the legacy `_attach_and_create_views` and
the DuckLake `_ingest_source_ducklake`, which would otherwise re-claim the
names its own pre-scan had just released. Local and materialized rows in the
same extract are untouched. An unreadable registry releases **no** ownership —
that refusal means "unknown", not "gone", so it goes through
`_scan_meta_pairs`'s existing `clean=False` valve and skips reconcile entirely.

Note the two grains. The ATTACH decision (`RemoteAttachGate.allows`) is
per-**source**, because an ATTACH is; one live remote table is reason enough to
log in, and refusing it would take the survivors down too. Everything above is
per-**table** (`allows_table`), because `_meta` rows are. They come apart on a
*partial* unregistration: drop one of a source's two remote tables and the
source stays registered, while nothing rebuilds a Snowflake or Databricks
extract on unregistration the way `unregister_table` does a BigQuery one — so
the dropped table's row would sit there being republished. Gating per row makes
the rebuild correct on its own instead of depending on a connector having re-run.

What stops the orphan existing is the connector side: each
`rebuild_from_registry` strips the row
(`src/remote_attach_cleanup.py::disarm_remote_attach`) on the nothing-to-build
branches instead of returning `skipped` with the file untouched. The extract
*directory* is deliberately never removed by the unregister handler — that
races a concurrent registration of another table under the same source, and a
wrong delete costs an operator their parquets while a wrong keep costs disk.

---

## Remote query engines

`src/remote_engines.py` decides which external engine executes a `query_mode='remote'`
statement, and nothing else: it finds the registered remote rows a statement references
per engine (`referenced_remote_rows`) and refuses a statement that touches two engines
(`resolve_single_engine` → `CrossEngineError`, reason `remote_cross_engine_unsupported`).
Execution stays with each engine, because their cost controls cannot share an interface:

- **BigQuery** — `app/api/query.py`: a dry-run cost cap before anything runs, then
  push-down of all the statement's BigQuery rows into one `bigquery_query()` call
  (`_bq_remote_execution_plan`).
- **Databricks** — `connectors/databricks/remote.py`: the Statement Execution API has no
  dry run, so `data_source.databricks.max_bytes_per_remote_query` caps the *returned* bytes
  through the API's `byte_limit`, and a truncated result is refused rather than returned
  short. A Databricks remote statement cannot join server-side data unless the experimental
  Unity Catalog ATTACH (`data_source.databricks.attach_enabled`, off by default) gives
  DuckDB a local view.

---

## SyncOrchestrator

`src/orchestrator.py` — thread-safe via `_rebuild_lock` (and, cross-process, the
Postgres advisory lock `rebuild_lease()` — both taken together by the
`rebuild_mutex()` context manager). `rebuild()` and `rebuild_source(source_name)`
dispatch on the configured [analytics backend](#analytics-data-plane-legacy-vs-ducklake)
— `legacy` (below) or `ducklake` — before doing anything else.

### rebuild() — legacy backend

1. Sweep `collection_*` extracts: drop `_meta` rows whose parquet is gone, and remove a source left with no rows and no files once its collection is deleted. Both backends do this (`ducklake` only for the rebuilt source on a per-source rebuild). Every edit to a collection extract, this cleanup and the `_meta` row and view a tabular upload, reingest or replace writes alike, replaces the file with an edited copy (`src/extract_edit.py`, the helper data app tables use too; the caller holds `rebuild_mutex`), because DuckDB refuses to open a file for writing while any reader has it attached, in the same process (`Unique file handle conflict`) or another one (`Could not set lock`). A WAL left by an interrupted in-place write is replayed into the copy, and the copy replaces both.
2. Open a **temporary** DuckDB file (`analytics.duckdb.tmp`).
3. Scan `/data/extracts/*/extract.duckdb` (sorted, skips non-directories and missing files).
4. Validate each directory name as a safe SQL identifier (`^[a-zA-Z_][a-zA-Z0-9_]{0,63}$`).
5. For each source: `ATTACH '{db_file}' AS {source_name} (READ_ONLY)`.
6. Handle `_remote_attach` — install extension, read token from env, ATTACH external source.
   Skipped for a source with no registered `query_mode='remote'` row (see above).
7. Read `_meta`, validate each `table_name` identifier, create `CREATE OR REPLACE VIEW`.
8. Update `sync_state` in `system.duckdb` (full content MD5 of each parquet).
9. `CHECKPOINT` and close the temp connection.
10. **Atomic swap**: `shutil.move(tmp_path, target_path)` — replaces `analytics.duckdb` in-place.

### rebuild_source(source_name) — legacy backend

Convenience wrapper that calls `rebuild()` in full (partial rebuild is not possible because
`analytics.duckdb` is written fresh from scratch each time). Used after Jira webhooks.

A collection upload or reingest does not call it per file. The table file is written without a rebuild and
stays `processing` with `awaiting_rebuild` in its detail; one rebuild of the collection then covers every file
waiting on it and marks each `indexed` once its view answers (`src/ingest/collection_rebuild.py`). With a
separate worker that rebuild is the `collections-rebuild` job, keyed per collection and queued 10 s ahead so a
burst folds into one queued job; a request that lands while it runs queues one follow-up. In a single process it
runs after the request's ingests, one at a time per collection. While the burst is ingesting or its rebuild is
queued or running, a waiting file is not read as a crashed ingest however long it waits; once neither holds, the
usual 15-minute rule lets a reingest or re-upload recover the file, and any later rebuild of the collection
finishes it. A waiting file cannot be moved to another collection while its rebuild is live (409 `file_indexing`).

On the `ducklake` backend the equivalent call is genuinely incremental instead —
see below.

### Identifier validation

Both `source_name` and `table_name` are checked against `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$`
before being interpolated into SQL. Invalid names are skipped with a warning.

### Sync state key provenance

`sync_state.table_id` (and `sync_history.table_id`) holds **either** a
`table_registry.id` **or** a bare table name. `src/sync_state_key.py` is the
one place a writer decides which: the registry id when the table's name
resolves to a registered row, otherwise the name unchanged, so an unregistered
or since-renamed table keeps its bookkeeping instead of losing it.

The two meanings collide whenever one table's **name** equals another table's
**id**, and for a long time the row recorded nothing about which of them it
carried. A leftover row named `sales`, from a source that is no longer
connected, was resolved id-first onto a live table registered as `Sales`
(id `sales`) — so the manifest advertised that table with the stale row's hash
and a parquet stem that does not exist, and `/api/admin/registry`,
`agnes catalog`, the package pages, the access-policy mapping probe and the
distribution mirror all reported the same row as its status (#2606). Nothing
at the reader or in a cleanup could fix it: from the row alone, deleting it
costs a live table its manifest entry and keeping it mis-advertises.

`sync_state.key_kind` is that provenance — `'id'`, `'name'`, or `'unknown'`:

- **Writers** get it from `resolve_sync_state_key_and_kind(name, registry_row)`,
  which returns the key and the branch it took together. It cannot be
  recomputed later from the stored value, which is the whole point: both
  branches can produce the same string.
- **Readers** never index `table_registry` themselves. Row -> table goes
  through `registry_row_for_sync_state_row`, table -> row through
  `sync_state_row_for_registry_row`; both keep the historical
  id-first/name-second lookup and simply refuse a hit the row's own `key_kind`
  contradicts.
- **`'unknown'`** is a row written before the column existed, and every row on
  the frozen DuckDB app-state backend — the column is Postgres-only under the
  A3 ratchet (`docs/migrations.md` -> "Extending an EXISTING (frozen pre-A3)
  pair"). Such a row keeps the exact pre-#2606 resolution, so this is not a
  flag day; its next sync stamps it authoritatively.
- **Orphan policy.** A row that DECLARES a kind and that no registry row
  answers to is an orphan: its table is absent from the catalog, so it has no
  `query_mode`, no `source_type` and no RBAC gate of its own.
  `_build_manifest_for_user` omits it (one warning per build naming the keys)
  and the distribution mirror skips it, rather than serving a download the
  registry never authorised. Both kinds count — an id-keyed row whose id is
  gone is what a failed unregister cleanup leaves behind — and an `'unknown'`
  row is never called an orphan, having made no claim to contradict
  (`is_orphan_sync_state_row`).
- **The one shape it cannot decide.** An unstamped row keyed by the `id` of a
  differently-named table is either that table's own row or an orphan named
  after its id, and nothing on the row tells them apart. It keeps being served
  (the recoverable direction the issue chose: withholding costs a live table
  its manifest entry until a sync that a rebuild will not trigger), but the
  manifest build now names the collision in a warning so an operator can end
  it deliberately — syncing that table rewrites its row with real provenance.
  `id == name` rows are not ambiguous and are not reported.
- **Writes, not just reads.** `key_kind` moves only *upwards* on an upsert
  (`key_kind_upsert_sql`): `'id'` always wins because it is a proof (a
  resolver found the registry row), `'name'` is taken only over `'unknown'`
  because it is the absence of that proof. Both directions of one collision
  force the asymmetry — a live table's first failure can land on a key an
  orphan holds, and leaving it `'name'` makes every reader refuse it so the
  failure is invisible; letting `'name'` win the other way lets a writer whose
  lookup missed downgrade a healthy resolved row. Unregistering a table
  likewise clears a key only when no still-registered table resolves to the
  row under it — `clear_for_table` drops the whole `sync_history` trail, and
  the id and name namespaces overlap. That verdict and its DELETE run under
  the per-table registry write lock **for the key being cleared**, not the one
  the registry drop took, so a replacement registration cannot sync between
  them and lose its fresh row. A `'name'` -> `'id'` upgrade is treated as an
  identity replacement, not a status update: the row's whole snapshot
  (`last_sync`, `rows`, sizes, `columns`, `hash`, `parts`) is cleared, because
  preserving it — which is right while a row stays one table's — would hand
  the new owner the previous one's hash and timestamp. Its `sync_history`
  goes with it, since that trail carries no provenance of its own and would
  otherwise show the previous table's runs as the new owner's. The mirror
  case is refused outright: a write from the NAME branch (which is what the
  branch means — no registry row carried that name) never lands on a row
  already claimed as some table's `'id'`, because `key_kind_upsert_sql` would
  keep the `'id'` while the rest of the write replaced that table's hash,
  timestamp and status, and no reader could tell. Both decisions are taken
  under a transaction-scoped advisory lock on the key rather than a row lock:
  `FOR UPDATE` protects only a row that exists, so on a key neither writer had
  created yet both passed the verdict and Postgres serialized them at the
  primary key with no second check.
- **Every surface, not just the loud ones.** A keyed `get_table_state(id)` is
  the same collision on a quieter surface — the registry list refuses the
  orphan and then the table page renders it. So the detail views (catalog page,
  chat citation panel), the diagnostics (support bundle, `/api/v2` sample 404
  detail), the Tables lens delivery map, the incremental-sync **watermark**
  read and both **cadence gates** (`filter_due_tables` for the connector path,
  the materialized pass's own) all go through the same two helpers. The last
  three matter most: those are not display surfaces. A foreign `last_sync`
  moves `changedSince` forward and silently skips rows, or suppresses the sync
  outright so the table is never synced at all.

The migration's backfill (`0129_sync_state_key_kind`) stamps `'name'` only
where the label cannot attach the row to anything: a key matching **neither** a
`table_registry.id` **nor** a `table_registry.name`. Such a row is an orphan
under either reading, which is what the omit-an-orphan policy keys on.
Everything else stays `'unknown'` and keeps the resolution it has today,
because neither branch is provable: a key matching an id is the ambiguous case
itself, and a key matching a *name* is not provably name-keyed either — a table
registered with `id != name` writes an id-keyed row, and `unregister_table` used
to clear `sync_state` by name alone, so that row could outlive its registration.
(It no longer can: unregister clears by both keys.)

The parquet **filename** is a separate, unrelated convention: the extractor and
the materialize pass name files after `table_registry.name`, never the id, so a
reader that needs the actual bytes resolves the registry row and uses its
`name`. `key_kind` does not touch that.

---

## Analytics Data Plane: legacy vs DuckLake

`analytics.backend` (`instance.yaml` / `AGNES_ANALYTICS_BACKEND` env) — `legacy`
(default, zero-config) or `ducklake` (opt-in, wave-2G/WS E). Resolved once per
process and cached for its lifetime (`src/analytics_backend.py`) — config is
read at boot, not hot-reloaded, so flipping it requires a restart of every role
process.

**The invariant that never changes between backends:** the `extract.duckdb`
contract above — `/data/extracts/{source}/{extract.duckdb, data/*.parquet}` —
is the distribution artifact and the rollback truth for BOTH backends. Neither
backend re-extracts from the source system; both are populated purely by
reading what the connectors already wrote to that tree. Migrating between
backends is therefore always a rebuild-from-extracts, never a re-sync (see
`agnes admin analytics migrate` below).

- **`legacy`** — the rebuild-and-swap `{DATA_DIR}/analytics/server.duckdb`
  described above: a full temp-file rebuild, atomically swapped in.
- **`ducklake`** (`src/ducklake_session.py`, `src/orchestrator.py`'s
  `_do_rebuild_ducklake`) — a DuckLake catalog (Postgres-backed for
  multi-process deployments, a DuckDB-file catalog for single-process `all`
  mode) with data files DuckLake itself owns under `ducklake.data_path`.
  Three properties define this plane:
  - **Copy-ingest writer.** The worker is the only writer: after each sync,
    `CREATE OR REPLACE TABLE lake."<source>"."<table>" AS SELECT * FROM
    read_parquet(...)` copies each source's parquet into its own catalog
    schema, then master views (`lake.main."<view>"`) are (re)created —
    porting the same view-ownership claim/collision semantics the legacy
    rebuild uses. `rebuild_source(name)` only re-ingests that one source's
    schema — every other source's DuckLake tables/snapshots are untouched,
    fixing the legacy "any webhook forces a full rebuild" cost by
    construction.
  - **Read-only reader plane.** `api`/`gateway` roles hold one long-lived
    DuckLake attach per process (`get_ducklake_read()`), reused across
    requests via `.cursor()` — never `CREATE VIEW`/lake DDL, never a
    catalog-write commit, per request. This matters because a DuckLake
    catalog commits a new snapshot on every DDL statement even when nothing
    changed; a reader that wrote on every request would be unbounded write
    amplification onto the shared Postgres catalog. `query_mode='remote'`
    (BigQuery) wrapper views are therefore created by the writer once per
    rebuild, not by the reader per request.
  - **Snapshot-isolated concurrent reads.** A reader mid-request sees a
    consistent snapshot even while the writer commits a new one concurrently
    — DuckLake's MVCC, not anything Agnes builds itself.
  - **Maintenance.** A daily `ducklake-maintenance` job (see
    [Background Jobs](#background-jobs)) runs `merge_adjacent_files` →
    `ducklake_expire_snapshots` → `ducklake_cleanup_old_files` → a catalog
    `VACUUM` (Postgres-catalog only), mutually exclusive with a rebuild via
    the same `rebuild_mutex()` lock pair.

**Migrating an existing instance** (`agnes admin analytics migrate --to
ducklake|legacy`, `POST /api/admin/analytics/migrate`) never flips config
itself — config is operator-owned and boot-time-cached, as above. It (1)
validates prerequisites (`ducklake` extension loadable; for a Postgres
catalog, a real reachability probe, auto-repairing a missing catalog database
on an existing Postgres volume), (2) enqueues a full rebuild into the named
target backend from the on-disk extracts tree (`SyncOrchestrator
.migrate_to_backend`, bypassing whichever backend is currently configured),
and (3) tells the operator to flip `analytics.backend` and restart once that
job completes. Rollback (`--to legacy`) is the same shape in reverse — the
extracts tree never stopped being legacy's source of truth either.
Materialized-SQL tables are not re-materialized by either direction; they
follow their own scheduler cadence. Full operator recipe:
[`DEPLOYMENT.md`](DEPLOYMENT.md#ducklake-analytics-backend).

---

## Data Sources

### Keboola — Batch Pull

`connectors/keboola/extractor.py`

- Uses the DuckDB Keboola community extension to download tables directly to parquet.
- Fallback path: `connectors/keboola/client.py` (Keboola Storage API wrapper).
- Sync strategies: `full_refresh`, `incremental`, `partitioned`.
- Writes `extract.duckdb` + `data/*.parquet` under `/data/extracts/keboola/`.
- For tables with `query_mode='remote'`, populates `_remote_attach` so views proxy queries
  to Keboola rather than downloading data locally.

Sync trigger flow:

```
POST /api/sync/trigger (admin)
  → BackgroundTask: _run_sync()
    → Read table_registry from system.duckdb (main process)
    → Serialize configs as JSON, spawn subprocess (no DuckDB lock conflict)
    → Subprocess: connectors/keboola/extractor.run()  →  extract.duckdb
    → SyncOrchestrator().rebuild()  →  analytics.duckdb
    → Profiler: profile each synced parquet  →  table_profiles
```

### BigQuery — Remote Attach

`connectors/bigquery/extractor.py`

- Uses the DuckDB BigQuery community extension via the `BqAccess` facade in `connectors/bigquery/access.py`.
- No data download — views proxy all queries directly to BigQuery.
- Auth via `GOOGLE_APPLICATION_CREDENTIALS` (service account JSON) or ADC.
- Populates `_remote_attach` with `extension='bigquery'` and no `token_env` (env-based auth).

### BigQuery — Materialized SQL

`connectors/bigquery/extractor.py::materialize_query` (added in v0.25.0)

- Runs admin-registered SQL through the DuckDB BigQuery extension via `BqAccess.duckdb_session()` and writes the result to `/data/extracts/bigquery/data/<id>.parquet` atomically (`<id>.parquet.tmp` → `os.replace`).
- Triggered by `_run_materialized_pass` in `app/api/sync.py` between custom-connectors and orchestrator rebuild on every `/api/sync/trigger`. Per-table `sync_schedule` honored via `is_table_due()`.
- Cost guardrail: BQ dry-run via `app.api.v2_scan._bq_dry_run_bytes` (single source of truth for cost-estimate logic). `data_source.bigquery.max_bytes_per_materialize` (default 10 GiB; `0` disables). Fail-open when dry-run errors (DuckDB three-part syntax the native BQ client can't parse) — log warning + proceed.
- Distribution: result parquet rides the same manifest + `agnes pull` flow as Keboola tables. Per-user RBAC unchanged (`resource_grants(group, ResourceType.TABLE, table_id)`). That flow optionally gains a bucket-mirror + presigned-URL hop — see [Distribution: signed-URL object store mirror](#distribution-signed-url-object-store-mirror) below.

### Databricks — Materialized SQL and Remote

- `connectors/databricks/extractor.py` materializes registered SQL on a SQL warehouse
  (Statement Execution API → Arrow → parquet, no SDK). `query_mode='local'` is rejected at
  registration; a full-table pull is a materialized row.
- `connectors/databricks/remote.py` ships an analyst's statement to the warehouse per query
  for `query_mode='remote'` rows (see [Remote query engines](#remote-query-engines)).
- `connectors/databricks/attach.py` + `extract_init.py` optionally ATTACH Unity Catalog into
  DuckDB (`uc_catalog` + `delta` community extensions; opt-in, experimental) so remote rows
  can be joined locally.
- Unity Catalog metric views reach the semantic layer through the standard semantic-source
  pipeline: `connectors/databricks/semantic_ossie.py::DatabricksMetricViewAdapter` composes
  one Ossie document per view (`source='ossie_connection'`); `semantic_layer.py` resolves the
  workspace credentials and owns the semantic source row (`ensure_semantic_source`).

### Jira — Real-Time Push

`app/api/jira_webhooks.py` → `connectors/jira/service.py` → `incremental_transform.py` → `extract_init.py`

```
Jira Cloud webhook (issue created/updated/deleted)
  → POST /webhooks/jira  (HMAC-SHA256 verification, app/api/jira_webhooks.py)
  → connectors/jira/service.py  (refetch issue, persist raw JSON)
  → connectors/jira/incremental_transform.py  (update monthly parquet shards)
  → extract_init.py  (update _meta)
  → SyncOrchestrator().rebuild_source('jira')
```

Output tables (7): `issues`, `comments`, `attachments`, `changelog`, `issuelinks`,
`remote_links` (all month-partitioned), plus `organizations` — a current-state
dimension, unpartitioned, refreshed from the organization API rather than derived
from issue JSON.

Background supplements:
- `jira-sla-poll` — refreshes SLA fields for open tickets every 45 min.
- `jira-consistency` — detects and backfills missing issues every 30 min.

Files NOT to modify: `connectors/jira/file_lock.py`.

---

## Distribution: `agnes pull` and `agnes push`

`agnes pull` (`cli/lib/pull.py`) is the canonical analyst-side distribution path. It
fetches the caller's RBAC-filtered manifest from `GET /api/sync/manifest`, downloads each
parquet whose MD5 changed (skipping `query_mode='remote'` rows, which have no parquet), and
rebuilds the local DuckDB views over them. `agnes push` is the upload direction: it sends
new or grown session transcripts (`*.jsonl`) and `CLAUDE.local.md` to the server. The
workspace hooks that run both are described in
[initial-workspace-override.md](initial-workspace-override.md#what-agnes-installs-vs-what-your-repo-provides).

## Distribution: signed-URL object store mirror

Optional (off by default), wave-2H addition on top of the manifest +
`agnes pull` flow every connector above already rides. When an
S3-compatible object store is configured (`distribution.object_store.*` /
`distribution.signed_urls`, see
[`DEPLOYMENT.md`](DEPLOYMENT.md#signed-url-distribution-object-store)), three
extra hops layer on top of the existing distribution path — none of them
change what's authoritative:

1. **Bucket mirror** (`app/worker/kinds.py::_run_distribution_mirror`, a
   `distribution-mirror` LIGHT job chained off every successful
   `data-refresh`) reads the same `extracts/**/data/<table_id>.parquet`
   files `agnes pull` has always served, and uploads any whose content
   changed (md5-compared against the object's stamped metadata) to
   `{prefix}/<table_id>.parquet` in the configured bucket via
   `src.object_store.ObjectStore` (one S3-compatible implementation,
   `S3ObjectStore`, built on `boto3`). It never moves, deletes, or
   rewrites the extracts tree — that tree remains the sole source of
   truth and the rollback path regardless of whether the mirror is
   configured, current, or has ever run.
2. **Manifest v2 signed URLs** (`app/api/sync.py::_build_manifest_for_user`
   / `_apply_signed_url`) add `signed_url` + `signed_url_expires_at`
   (15-minute TTL) to a table's `tables[<id>]` manifest entry — but only
   when the mirror's marker index (`src/distribution.py`) shows that
   table's object is present *and* current. An unmirrored or stale table
   gets no `signed_url`; older CLIs that don't recognize the field ignore
   it. RBAC is unaffected — a `signed_url` only ever appears on an entry
   the caller could already reach via `get_accessible_tables`.
3. **`agnes pull` prefers the signed URL** (`cli/lib/pull.py::_download_one`
   / `_fetch_signed_url`) when present, fetching directly from the bucket
   (SSRF-guarded, no redirects). On ANY failure — network error, expired/
   403, md5 mismatch — it falls back to the existing app-served
   `/api/data/{id}/download` route, and md5-verifies again via the same
   `_verify_and_promote` step either path uses. A misconfigured or expired
   signed URL therefore degrades to "slightly slower pull," never to a
   corrupted or missing local parquet.

**Separate concern from DuckLake's `data_path`.** `ducklake.data_path`
(see [Analytics Data Plane](#analytics-data-plane-legacy-vs-ducklake) above)
is where DuckLake stores its *own* managed data files for the analytics
query engine — a different filesystem-coupling problem with its own
migration path. This mirror only ever reads the `extracts/` tree the
orchestrator already scans; the two do not share config, code, or a
migration story, and moving one to object storage says nothing about the
other.

---

## DuckDB Schema

### system.duckdb — `{DATA_DIR}/state/system.duckdb`

Current schema version: **124** (auto-migrated from any earlier version on startup — see `src/db.py`; the authoritative constant is `SCHEMA_VERSION` there).
The DuckDB app-state ladder is frozen at `FROZEN_DUCKDB_SCHEMA_VERSION`: new app-state
tables and columns are Alembic revisions on Postgres only — see
[migrations.md](migrations.md#the-pg-first-ratchet-a3).

| Table | Purpose |
|-------|---------|
| `schema_version` | Tracks applied migration version |
| `users` | Registered users: id, email, name, password_hash, setup/reset tokens, active flag, `must_change_password` (forces rotation of seeded/admin-set passwords) |
| `user_groups` | Named groups (`Admin`, `Everyone` seeded as `is_system=TRUE`; admin-managed and Google-synced groups) |
| `user_group_members` | `(user_id, group_id, source)` — `source ∈ {admin, google_sync, microsoft_sync, system_seed}` |
| `resource_grants` | Generic per-`(group, resource_type, resource_id)` grants (replaces `dataset_permissions` + `plugin_access`) |
| `sync_state` | Per-table sync status: last_sync, rows, file_size_bytes, hash, status |
| `sync_history` | Historical sync runs with duration and error |
| `user_sync_settings` | Per-user dataset enable/disable preferences |
| `table_registry` | Registered tables: source_type, bucket, source_table, query_mode, sync_schedule |
| `table_profiles` | JSON data profiles (stats, nulls, cardinality), one per registered table, keyed by `table_registry.id` and deleted with it |
| `chat_sessions` | Cloud-chat sessions (v68): per-user transcript sessions (surface, slack ids, title, message_count); dual-backend (DuckDB + Postgres via `src/models/chat.py`) |
| `chat_messages` | Cloud-chat messages (v68): role, content, tool_calls, token/model accounting, FK → `chat_sessions` |
| `user_workdirs` | Cloud-chat per-user workspace markers (v68): last init, marketplace/template SHA, agnes version at init |
| `knowledge_items` | Unused since M7 part B (#3838): the legacy corporate memory store, still created by the frozen DuckDB ladder but read by nothing; the Postgres backend dropped it. Was: knowledge entries (`confidence`, `entities`, `source_type`, `source_ref`, `valid_from`/`valid_until`, `supersedes`, `sensitivity`, `is_personal`, `is_required` — v49 dropped the scalar `domain` column; relations live in `knowledge_item_domains`) |
| `knowledge_votes` | Unused since M7 part B (#3838), like `knowledge_items`. Was: up/down votes on knowledge items |
| `knowledge_contradictions` | Unused since M7 part B (#3838), like `knowledge_items`. Was: pairs of items the LLM judge flagged as contradictory; carries `severity` and `suggested_resolution` (JSON-encoded structured action — see ADR Decision 4) |
| `verification_evidence` | Unused since M7 part B (#3838), like `knowledge_items`. Was: one row per detected verification — persists `user_quote`, `detection_type`, and `source_ref` so future Bayesian re-calibration has raw signal (ADR Decision 3) |
| `session_extraction_state` | Tracks which `/data/user_sessions/*.jsonl` files have been processed by the verification detector |
| `audit_log` | API action log: user, action, resource, duration |
| `telegram_links` | Telegram chat_id linked to user_id |
| `pending_codes` | Telegram link confirmation codes |
| `script_registry` | Deployed Python notification scripts |
| `data_packages` | Admin-curated bundles of tables (id, slug, name, icon, color). Distributed as a single "stack" unit; tables M:N via `data_package_tables`. |
| `data_package_tables` | M:N junction between `data_packages` and `table_registry`. |
| `memory_domains` | First-class memory domain rows (id, slug, name, icon, color). Replaces the scalar `knowledge_items.domain` column dropped in v49. |
| `knowledge_item_domains` | Unused since M7 part B (#3838), like `knowledge_items`. Was: the M:N junction between `knowledge_items` and `memory_domains`. |
| `user_stack_subscriptions` | Per-user LOCAL DOWNLOAD opt-in for available-tier Data Packages + Memory Domains (`(user_id, resource_type, resource_id)`) — auto-membership means both tiers are already in the stack/authorized without a row here; a row only additionally flags "keep a local copy" (`agnes pull` fetches it). Marketplace plugins keep their legacy `user_plugin_optouts` table. |

Connections: `get_system_db()` returns a cursor on a **single shared connection** per
`DATA_DIR` (protected by `threading.Lock`). Callers `close()` the cursor, not the
underlying connection. This avoids DuckDB write-lock conflicts in the multi-threaded
FastAPI process.

### analytics.duckdb — `{DATA_DIR}/analytics/server.duckdb`

Read-only views over all ATTACHed `extract.duckdb` sources. Rebuilt atomically by
`SyncOrchestrator.rebuild()`. Query endpoints open this file via `get_analytics_db_readonly()`
which ATTACHes all `extract.duckdb` files in read-only mode so remote views resolve correctly.

---

## Authentication

All auth flows issue a **JWT** (`app/auth/jwt.py`) stored as a cookie (`access_token`) or
passed as a `Bearer` token in the `Authorization` header. The `get_current_user` dependency
validates the JWT and loads the user from `users` in `system.duckdb`.

### Providers (`app/auth/providers/`)

| Provider | Available when | Flow |
|----------|---------------|------|
| `google.py` | `GOOGLE_CLIENT_ID` + `GOOGLE_CLIENT_SECRET` set | Google OAuth 2.0 / OIDC (Authlib). Domain restriction via `auth.allowed_domain` in `instance.yaml`. Workspace group memberships are pulled at sign-in (`source='google_sync'`; setup: [`auth-groups.md`](auth-groups.md)). Callback issues JWT cookie. |
| `microsoft.py` | `MICROSOFT_TENANT_ID` + `MICROSOFT_CLIENT_ID` + `MICROSOFT_CLIENT_SECRET` set, **and** the tenant is a directory GUID / verified domain | Microsoft Entra ID OIDC (Authlib), single-tenant only — `common`/`organizations`/`consumers` are refused and leave the provider unavailable. Optional Graph group sync (`GET /me/transitiveMemberOf/microsoft.graph.group`, `source='microsoft_sync'`), off by default (`auth.microsoft.group_sync_enabled`); without it users land in `Everyone`. Setup + trust model: [`auth-microsoft-oauth.md`](auth-microsoft-oauth.md). |
| `email.py` | `SMTP_HOST` set | Magic link: `POST /auth/email/send-link` generates a token stored in `users.reset_token`; the emailed link opens `GET /auth/email/verify`, a page that creates no session, and its **Sign In** posts `POST /auth/email/verify/confirm` with the `web_csrf` pair to set the session cookie; `POST /auth/email/verify` exchanges a token for a JWT for programmatic clients. SMTP relay is the only mail transport (SendGrid & co. via their relay host). |
| `keboola.py` | Keboola OAuth client + stack URL configured, bound to a project (or a multi-project discovery mode) | Keboola OAuth against the stack; the access token is verified at `/tokens/verify`, and project membership, not `allowed_domain`, is the trust boundary. Separately, `app/auth/keboola_header.py` accepts an `X-StorageApi-Token` header as API auth for existing users only, behind the `keboola_token_header` switch (`auth.keboola.allow_token_header`, off by default). |
| `sso.py` | Postgres backend + an enabled `sso_config` row with a client secret and an email-domain allowlist | Runtime-configured external Entra ID OIDC login (`/api/admin/sso/*`), read live from the database. |
| `password.py` | Always registered | Email + password with hashed credentials. `POST /auth/password/login` is the programmatic route: the CLI and the desktop client exchange credentials for a bearer JWT there. |

`auth.providers` in `instance.yaml` (or `AGNES_AUTH_PROVIDERS`) narrows which of the
available providers an instance offers (`app/auth/provider_registry.py`).

### RBAC

Two layers, no role hierarchy (see `docs/RBAC.md` for the full reference):

- **App-level access**: membership in the `Admin` system group. The
  `require_admin` FastAPI dependency in `app.auth.access` gates admin
  endpoints (admin UI, user management, settings, …).
- **Resource-level access**: per-(group, resource_type, resource_id)
  grants in `resource_grants`. The `require_resource_access(rt,
  path_template)` dependency factory gates entity-scoped endpoints.

Table access (`src/rbac.py:can_access_table`) is a thin wrapper over
`app.auth.access.can_access(user_id, "table", table_id, conn)`. Admin
group members short-circuit; everyone else needs an explicit
`resource_grants(group, "table", table_id)` row via any group they
belong to. There is no `is_public` shortcut and no implicit "Everyone
can read" fallback — the legacy `dataset_permissions` + `is_public`
mechanism was dropped in v19.

---

## API Layer

All routes are FastAPI `APIRouter` instances registered in `app/main.py`.

### REST API (`app/api/`)

| Router | Prefix | Key endpoints |
|--------|--------|---------------|
| `sync` | `/api/sync` | `GET /manifest` (hash manifest, per-user filtered), `POST /trigger` (admin), `GET/POST /settings`, `GET/POST /table-subscriptions` |
| `data` | `/api/data` | Download parquet files for synced tables |
| `query` | `/api/query` | `POST /` — execute a SELECT against `analytics.duckdb` (sandbox enforced) |
| `admin` | `/api/admin` | `GET /discover-tables`, `GET /registry`, `POST /register-table`, `PUT /registry/{id}`, `DELETE /registry/{id}` |
| `catalog` | `/api/catalog` | Data catalog: table list, profiles, metric definitions |
| `users` | `/api/users` | User CRUD (admin), self-service profile |
| `scripts` | `/api/scripts` | Deploy, list, run, delete Python notification scripts |
| `settings` | `/api/settings` | Instance and user settings |
| `memory` | `/api/memory` | Corporate memory: the domain catalog, the delivery bundle and the detection-run ledger (`app/api/memory.py`); signals, proposals and items are separate routers under the same prefix |
| `upload` | `/api/upload` | File upload (CSV, parquet) |
| `telegram` | `/api/telegram` | Telegram account link/unlink |
| `jira_webhooks` | `/webhooks` | `POST /jira` — Jira webhook receiver (HMAC-SHA256 verified), `GET /jira/health` |
| `health` | `/api/health` | Service health, sync status, disk |

### Auth routes (`app/auth/`)

`POST /auth/token`, `POST /auth/logout`,
`GET /auth/google/login`, `GET /auth/google/callback`,
`POST /auth/email/send-link`, `POST /auth/email/verify`,
`POST /auth/email/verify/confirm`,
`POST /auth/password/login`

### Web UI (`app/web/`)

Every page is React (decision D66). One catch-all `GET` (`spa_catch_all` in
`app/web/spa.py`, installed by `install_shell_catch_all` ahead of the final
`_catch_all_404` in `app/web/server_routes.py`) matches the path against the
`route` records in `web/pages/` and renders the SPA document:
`spa_document.html` for the app and admin chrome, `spa_document_bare.html` for
the bare chrome (sign-in and other public pages). A path that another server
route would claim gets the same handler registered ahead of it, unless that
route renders the shell itself (`_serves_its_own_shell`, today `/admin/chat`).
The server keeps only what the document needs before the client starts:
whether the route is public or session-only, a signed-out caller on a
non-public route sent to `/login?next=…`, the admin `requires` gate of an
admin route (`_requires_refusal`, 403 before the document is served), its
server redirect, its title and chrome, and the bootstrap JSON. Guards, other
access checks and missing-entity 404s belong to the API the page calls (D52); the
React router, rail and admin navigation take it from there with no document
reload. A first document load is labelled with the matched route's path in the
HTTP metrics (`PAGE_TEMPLATE_SCOPE_KEY`, `path_template_of` in
`app/observability/metrics.py`).

The document's Jinja context comes from `app/web/router.py` (`_chrome_ctx`,
`_build_context`) and its partials under `app/web/templates/`
(`_app_scripts.html`, `_shared_globals.html`, `_app_rail_react.html`,
`_app_rail_overlays.html`, `_issue_dialog.html`, `_footer.html`, `_theme.html`,
`_theme_resolve.html`, `_view_as_banner.html`, `_identity_watch.html`, …). The
only other template is `data_app_waking.html`, the data-app proxy's holding
page. Shared CSS lives in `app/web/static/` (`style-custom.css` + `css/*.css`);
colours come from the `--ds-*` tokens in `css/design-tokens.css`, which React
reads too. `tests/test_design_system_contract.py` guards those stylesheets.

---

## Services

Each service is a self-contained Python package (`services/<name>/__main__.py`) run as a
Docker Compose service.

| Service | Profile | Schedule / Mode | Description |
|---------|---------|-----------------|-------------|
| `scheduler` | default | Always-on; polls every N seconds | Lightweight sidecar that triggers jobs via the app's REST API: the `data-refresh` (every 15 min), `session-collector` (every 10 min) and `marketplaces-sync` (daily 03:00) job kinds are enqueued through `POST /api/jobs`, as is the hourly `corporate-memory-improve` when corporate memory is on; `GET /api/health` every 5 min (see `services/scheduler/__main__.py` for the full job table). Auth via `SCHEDULER_API_TOKEN` or auto-fetch from `/auth/token`. |
| `telegram_bot` | `full` | Always-on (long-poll) | Telegram bot: polling, `/status` command, notification script execution. |
| `session_collector` | (driven by scheduler) | Every 10 min | Copies Claude Code `.jsonl` session transcripts to central storage. Driven by scheduler-v2 since #176. |
| `apps_runner` | `apps` | Always-on sidecar | Hosted data-apps runner — the only process holding the Docker socket (`services/apps_runner/`); see *Hosted Data Apps*. |
| `computers_runner` | `computers` | Always-on sidecar | Drives the host's Incus socket to create, start, hibernate, reset and remove the owner Computers that agent runs execute in, and relays their sessions, files and screen to the app (`services/computers_runner/`); see [`computers.md`](computers.md). |
| `egress_proxy` | `chat-docker-egress` | Always-on | Allowlisting egress proxy for chat sandboxes (`services/egress_proxy/`); the app refuses to spawn a Docker sandbox without it when `chat.docker_egress_proxy_url` is set. |
| `slack_bot` | in-process | Started by the FastAPI app | Slack chat surface (Socket Mode client, events, interactivity, identity binding) — a library package imported by `app/main.py`, not a separate compose service. |
| `teams_bot` | in-process | Served by the FastAPI app | Microsoft Teams bot: Bot Framework request-signature verification (`sigverify.py`), the `teams.*` settings (`config.py`) and the vault-held app password (`secrets.py`, set through `/api/admin/teams-secrets`), and the Teams Account Link (`binding.py`: one-time hashed codes and the Postgres-only `teams_identities` / `teams_binding_codes` tables, confirmed through `/api/teams/bind` and the `/teams/bind` page), and the messaging endpoint `/api/teams/messages` (`events.py`: Bot Framework token plus `serviceurl` claim check, ack-then-async; 1:1 chats, plus @mentions in a channel or group chat enabled by a `teams_channel` grant, on a `teams_thread` session mapped in the Postgres-only `teams_threads` table; `sender.py`: client-credentials token, replies only to the Teams connector host). It sends an unlinked person a binding link; a linked person's 1:1 message runs a chat turn on a `teams_dm` session (one active session per person; `new` archives it): `events.py` opens or reuses it and sends the message, and `sink.py` (`TeamsSinkBridge`) posts the answer back to the Teams chat, in chunks, with a typing indicator. On another gateway the message carries a `reply_origin` (`app/chat/reply_origins.py`) so the owner builds the same sink. |
| `session_pipeline` / `session_processors` | (driven by scheduler / worker) | per job | Shared session-ingestion runner + per-corpus processors (verification, facets, …) behind `POST /api/admin/run-session-processor`. |

**Desktop/browser notifications** (formerly the standalone `ws_gateway` service, TCP 8765 + a Unix-socket HTTP dispatch): absorbed into the main app (wave-2F task 6). The WS endpoint (`/api/notifications/ws`, same JWT auth, per-user connection limit, heartbeat ping/pong) lives in `app/api/notifications_ws.py` and serves only on `Role.GATEWAY` processes; producers (e.g. the Telegram bot, and `app/services/agent_attention_notify.py`, which tells a schedule's owner — payload `kind: "agent_schedule_attention"` with `title`, `message` and `url` — the first time that schedule's unattended run fails, asks a question or has a tool call refused, never on a repeat or for a run someone watched; live delivery only, it adds no Inbox item because run alerts are shown on the Agents page) call `app/notifications.py::publish_notification(user, payload)`, which publishes on the coordination pub/sub channel `notify:{user}` — replacing the old in-memory `connections` dict + Unix socket, and making delivery work across replicas when `coordination.backend=redis` (opt-in shapes only; in the default one-process shape publish and subscribe meet in the same process for producers inside `app`, while the Telegram bot, a separate container, reaches the WebSocket only with `redis` — see [Runtime shape](#runtime-shape)).

**Multi-replica chat HA** (wave-2F; needs more than one gateway process, which no shipped shape runs — the default's one gateway is the `app` process and the `mtier` profile has one `gateway`, so the forwarding below does not happen there): `ChatManager` state — previously a
single process's in-memory dicts — is now coordination-backed so chat can
run on any number of `Role.GATEWAY` replicas once `coordination.backend:
redis`. A **routing lease** (`app/chat/routing.py`, key `chat:{chat_id}`)
names the one gateway currently hosting a session's live sandbox, claimed
on spawn and renewed on the idle-reaper heartbeat. Every outbound frame
carries a monotonic `seq` (`app/chat/frame_seq.py`) and is appended to a
bounded **replay stream** (`app/chat/replay.py`, `chat-out:{chat_id}`), so
a WS reconnect with `?last_seq=` gets exactly the missed frames, or a
`full_refresh` control frame if the gap can't be closed. Commands that
land on a non-owning gateway (a webhook behind a load balancer, an
`/agnes` slash command) are forwarded over an **inbound stream**
(`app/chat/inbound.py`, `chat-in:{chat_id}`) to the owning gateway instead
of racing a second runner. A reconnect that lands on a gateway which
doesn't hold the lease **claims (steals) it and takes over**
(`ChatManager._takeover_foreign_session`): destroy the old sandbox, spawn
a fresh runner, replay recent turns for continuity — not a live handoff,
so any turn in flight on the old gateway at that moment is lost (accepted
v1 trade-off). Desktop/browser notifications (above) ride the same
coordination fabric. Full operator-facing detail — the gate-lift
condition, and why N single-worker replicas beat `UVICORN_WORKERS > 1` on
a gateway — lives in [`DEPLOYMENT.md`](DEPLOYMENT.md) → *Multi-process →
Multi-replica chat HA*.

**Suggested actions.** The `next_actions` chips the web chat draws under an
answer are the model's own suggestions. They are measured: sending one
records a `chat.next_action.accept` usage event, read back at `GET
/api/admin/telemetry/next-actions`. The memory-sourced chips (a legacy
knowledge item's follow-ups) were removed with the legacy store in M7 part B
(#3838).

### Per-user session status stream

The chat WebSocket above is per-CONVERSATION: the browser holds exactly
one, to the session it has open, and closes it on every switch. A session
left behind keeps running, and an approval or question card raised on it
stays pending for the gate's whole timeout — so a second, per-USER channel
carries the one thing a browser needs to know about conversations it is
not watching: what state each of them is in.

- **Derivation** (`app/chat/session_status.py`): a live session is
  `awaiting_approval` (a pending approval card), else `awaiting_answer` (a
  pending question card), else `running` (a turn in flight), else `idle`.
  An `idle` status also names what ended the last turn — `completed`,
  `error`, `cancelled` or `budget` (a tool-call-budget stall) — and that
  `outcome` is `null` for every other state.
- **Publication**: `ChatManager._publish_status` runs at every site where
  a turn starts or ends and wherever a pending card appears or clears. It
  publishes only on a CHANGE of `(state, outcome)`, so the
  `assistant_message` and the `done` behind it — which both end the same
  turn — produce one frame, not two. Publishing is best-effort: a
  coordination outage is logged and the turn continues.
- **Transport**: pub/sub channel `chat-status:{user_email}` carries
  `{"type": "session_status", "chat_id", "state", "outcome", "turn_id",
  "at"}`; the same payload (minus the envelope type) is written to the
  coordination KV under `chat-status:{chat_id}` with a 7-day TTL as a
  snapshot. `GET /api/chat/sessions` returns that snapshot per row as
  `status` (first paint), and `POST /api/chat/status/ticket` →
  `WS /api/chat/status/stream?ticket=…` streams the live changes (the
  same one-shot, 60 s, coordination-backed ticket the chat socket uses,
  under its own key prefix; `{"type": "ping"}` → `{"type": "pong"}` keeps
  proxies from reaping an idle socket). Delivery is bounced onto the
  socket's own event loop, because the redis backend's listener runs on
  its own thread.

### iPhone push and human decisions

A chat turn that needs a person (an approval card or a question card) can be
answered from the web chat, from the Agnes iPhone app or from any other surface
that answers chat cards. The server takes the first answer per card, tells the
phone when such a card waits, and asks the phone to remove the notification
once the card is closed. The `push_notifications` switch (`push.apns.enabled`,
off by default) gates only the push part, which needs Postgres app state;
answering cards and the first-answer rule work with the switch off.

**Flow.**

1. *Card pending.* When the runner raises an approval or question card,
   `ChatManager` calls `ChatPushNotifier.card_pending`
   (`app/chat/push_notify.py`). Nothing is queued for a channel seat, for a
   session whose surface is not `web`, or while the person who drives the turn
   has the chat open on a screen that can answer it. Cards still open when that
   person leaves are queued then (`cards_if_recipient_absent`).
2. *Push.* `src/push/service.py::enqueue` writes a pending-card marker to the
   coordination KV and one `push_deliveries` ledger row per registered device
   whose environment has credentials, unique per event and device, and queues a
   `push-deliver` job after a 5-second grace. The delivery's expiry, and the
   marker's lifetime, are computed when it is queued: the card frame's
   `timeout_seconds` from that moment, or 30 minutes when the frame has none.
   It is not the runner's own deadline, and a card queued again when the person
   leaves gets a fresh expiry. The worker (`src/push/delivery.py`) re-checks the
   device binding, the registering PAT, the user, the person's access to the
   session, the delivery's expiry, the pending-card marker and the person's
   presence before it sends an alert through Apple's push service
   (`src/push/apns.py`). The alert carries the agent's name, a fixed line and
   the conversation title, never the agent's answers, questions or commands:
   the body is the fixed line, then ` · ` and the session's current title
   with whitespace collapsed and clipped to 80 characters at a word boundary
   (a grapheme boundary when there is none) with an ellipsis, or the fixed
   line alone when the session has no title, still has the untitled default,
   clips to nothing, cannot be read, or carries the repository mark
   (`knowledge_repository_touched_at`, withheld as agent posting withholds it
   from Slack). When no title was generated the
   stored title is the start of the person's first message
   (`app/chat/auto_title.py`), so the alert can show part of what they asked.
   A failed agent-name lookup only turns the alert title into `Agnes`; the
   body keeps the conversation title. Answer alerts (`answer`) and the Computer take-over
   alert (`hand`) use the same path. Every alert sets `aps.badge` to the
   recipient's `needs_you_badge` (open Needs you rows that are new since the
   person last looked, without the roll-up rows of admin queues), read at send time through the same count as
   `GET /api/notifications/unread-count`; when that read fails the alert goes
   out without a badge. Every alert also sets `aps.mutable-content: 1` and
   carries the same count at the top level as `agnes_badge`, with
   `agnes_badge_as_of`, the database statement time in epoch milliseconds of
   the query that counted it (`statement_timestamp()` in the same `SELECT`), so
   an app signed in to several servers can keep the newest count per server and
   show their sum; when the count read fails, both fields are left out.
   `GET /api/notifications/unread-count` returns the same value as
   `needs_you_new_as_of`. The retract carries no badge fields:
   its send is queued independently of the Inbox resolution and could read the
   count before that resolution is written, so the app reconciles the count
   when it becomes active.
3. *Answer from any surface.* A person's answer reaches
   `ChatManager.deliver_approval_decision` or `deliver_question_answer`, from
   the chat WebSocket or from `POST /api/v1/sessions/{session_id}/approvals/{request_id}`
   and `/questions/{request_id}` (`app/api/agent_sessions.py`).
4. *First answer wins.* On the gateway that runs the chat, `CardAnswers`
   (`app/chat/card_answers.py`) lets one answer per card through to the runner.
   A later answer while the card is open is not sent and reports
   `reason: "already_answered"`. With an `Idempotency-Key` header, a resend of
   the same answer by the same person returns the first result, and the same key
   with a different answer is `409 idempotency_key_reused`, as long as that
   gateway still remembers the first answer. An answer whose write started but
   was not confirmed keeps the card taken until the card or the session closes.
   *Across gateways:* an answer that lands on a gateway that does not run the
   chat is forwarded over the inbound control stream with its key and
   fingerprint, and that gateway answers `published` at once. The owning
   gateway applies the same first-answer and same-key rules
   (`_answer_forwarded`) and suppresses a duplicate or a changed answer, but
   its verdict is not sent back, so a forwarded caller never sees
   `already_answered`, a replayed result or a `409`.
5. *Retract.* When the runner's `approval_resolved` or `question_resolved` frame
   arrives, or the session is killed with cards still open,
   `src/push/service.py::card_resolved` writes a resolved tombstone (24 hours)
   and queues a `retract` delivery for every device that was sent that card's
   alert. The retract is a background push (`apns-push-type: background`,
   priority 5) whose payload carries `agnes_kind: "retract"`, `request_id` and
   `chat_id`; the app removes the matching notification. A card alert that is
   sent after its card closed is followed by a retract as well.

6. *Needs you.* Independently of push (no switch, no device, no presence
   check), `ChatCardInbox` (`app/chat/card_inbox.py`) mirrors each open card
   into the Inbox of the person who drives the turn, resolved the same way as
   push (`_turn_actor_email`, an active human user) and frozen when the card
   arrives. Channel seats and `api`-surface sessions get none. The row is kind
   `chat_approval` or `chat_question`, `target_type` `chat_card`,
   `target_id` `{chat_id}:{approval|question}:{request_id}`, event key
   `chatcard:` plus the target id, and links to `/chat?session={chat_id}`. It
   is written at once with an absolute `visible_after` (card arrival + 5 s) and
   `expires_at` (card arrival + `timeout_seconds`, or 30 minutes), and closed by
   `resolve_target_notifications` on the same resolved frames and kill retirement
   that retract push, and on the teardown after this gateway lost the chat to a
   takeover (`Conversation ended`). The hooks only schedule work: insert and
   close of one card run in order on one task chain, off the event loop. A
   closure is recorded in memory at once, with the time it was seen, which is
   the `resolved_at` the row gets however late the write lands; an insert that
   has not reached its write is skipped, and a closed card is never written
   again while its tombstone lasts: until the card's own `expires_at`, at least
   30 minutes, after which it could not be shown anyway. Tombstones past that
   time are dropped in expiry order; a hard cap of 65536 is only a safety valve
   and drops the soonest-expiring first. The inbox list and every count leave
   out a row before `visible_after` and after `expires_at`, judged at the time it
   was resolved for a handled row, so a card answered in the grace never shows
   and an expired one never becomes an unread update; a handled card stays in
   Updates.
   After a gateway crash an open row stays until `expires_at`; nothing reconciles
   it sooner. A background push cannot change the app's badge, so a retract
   leaves the badge as it was until the app refreshes.

7. *Every other Inbox notification.* A row of `notifications` carries
   `push_state` (`NULL`, `pending`, `done`) and `push_generation`. The repository
   writers (`add_on`, `upsert_rolling`, `upsert_rolling_many_on`, `reopen`, and the
   reopen in `workflow_approvals_pg.sync_notices`) set `pending` and raise the
   generation in the same statement when the row is new, was handled, or was read
   and is made unread again, judged on the row before the update; updating an
   unread row does not alert again. Chat cards, `computer_hand_request` (their own
   paths above) and `agent_schedule_attention` (never in the Inbox) never become
   pending, rows from before migration `0642_inbox_push` stay `NULL`, and
   `issue_triage_pg.reopen_items_closed_while_off` reopens rows without an alert,
   because it brings back a whole backlog at once. While the switch is on, a
   change asks for a `push-inbox-drain` job two seconds after it is committed
   (`src/push/inbox_signal.py`; at most one waiting request per process and mode,
   `pending` or `closed`), and the scheduler enqueues a full one every minute. The
   drain (`src/push/inbox.py`) takes at most 1,000 rows per job in batches of 100
   with `FOR UPDATE SKIP LOCKED`, writes the ledger rows (kind `inbox`, event key
   `inbox:{id}:{generation}`, no session) and marks the rows done in one
   transaction, and queues the `push-deliver` jobs after the commit at a lower
   priority than chat; a delivery left without a job is picked up by the
   stranded-delivery check. A row that is read, handled, expired, hidden or older
   than `push.inbox_max_age_minutes` is marked done without a delivery; one whose
   `visible_after` lies ahead stays pending and can be pushed up to a minute late.
   With the switch off the minute job only marks at most 1,000 pending rows done in
   one `UPDATE`. A bulk write (`upsert_rolling_many_on`) marks only the rows of
   people who have a phone with the capability. Beyond `push.inbox_burst_limit`
   deliveries per phone and minute a row is kept as `suppressed_burst` with
   `summarized = false`. The minute job arms one `inbox_summary` alert (a count, no
   notification id, one collapse id per phone) for a phone with such rows that are
   still open and unexpired; sending it marks the rows it counted in the same
   transaction. The roll-up row of an admin queue (`src/inbox_roll_up.py`) is backlog news: its push is an update (passive,
   silent, not sent at `alert_level` `needs_you`), and one that came back is not
   pushed while the ledger holds a delivery of it younger than 24 hours. Needs-you deliveries expire after 24 hours
   and updates after 4, never later than the row's own deadline.
   Only phones that registered the `structured_v1` capability get these, and `alert_level` `needs_you` leaves out
   updates and finished answers.
   The send re-checks everything in step 2 except the session, and that the row
   is still the person's, of the same generation, unread, unhandled and shown.
   A delivery is checked and rendered before it takes the device lock. Under the
   lock, on the same connection, the row and the phone's settings are checked
   again; after a wait of over a second for the lock the render is thrown away and made
   again, at most twice; the third is sent when the recheck passes. A send never
   takes a second connection. No
   notification row is locked during the call.
   The alert is rendered then, from an allowlist (`src/push/inbox_projection.py`,
   `src/push/inbox_phrases.py`): title the agent (when the person may run it) or
   the area, subtitle a fixed phrase per kind, body the current title of an
   artifact or workflow the person can open now, else a fixed sentence. The row's
   own title and body, step names, findings and questions are never read into it;
   a kind without a phrase gets `New notification`. When access to the target is
   refused, a kind that only means something with access is dropped and any other
   gets the fixed sentence. Needs-you alerts are `active` with a sound and
   category `AGNES_NEEDS_YOU`, updates `passive` without one and `AGNES_UPDATE`;
   the collapse id is per notification, the thread per phone registration and
   agent or area. When a pushed row is read, handled or deleted, a
   trigger on `notifications` writes a `push_inbox_closures` row in the same
   transaction; the drain turns it into a background push with `kind: "retract"`,
   `notification_id` and `notification_generation` for the phones whose alert is
   still in the ledger, waits while a delivery is in flight, and arms a retract
   again that was dropped because the row was open in between. Apple may deliver a push twice
   when a worker dies after Apple accepted it.
   A phone with `structured_v1` also gets chat alerts in this layout (subtitle the
   fixed line, body the conversation title or a fixed sentence, and the card's
   fixed `deadline`, the Inbox row's `expires_at`, in epoch seconds); other phones
   get the chat payload as before. A phone that also registered `approval_actions_v1`
   gets, for an approval, the body `card_summary`, written by the server from known
   fields only (`approval_summary`: a fixed phrase per allowlisted tool, else the
   tool's name; never an argument, the card's reason, headline or other agent-written
   text, which only the app shows) and,
   when the ledger row has `decide` true, category `AGNES_APPROVAL` with
   `actions: "decide"`. `decide` is computed in the chat process before the card fans
   out, from the full arguments, with `approval_level.decidable_from_notification`: a
   positive allowlist (`NOTIFICATION_DECIDABLE`) of first-party tools whose effect stays
   inside Agnes and can be undone (a data app draft, a personal
   note, following, snoozing, marking a notification read), each with an argument
   check, and then `is_critical` and `opens_sharing` both false, independent of the
   `approval_levels` switch. Any other tool, a third-party MCP tool, an unknown name, a
   plan or a classifier error is not decidable. The result is stamped on the
   `approval_request` frame as `decidable` before it fans out, whether push is on or
   not; that field is the one record of it: the pending-card replay to a reconnecting
   client, a parked card restored after a restart and a push re-armed when the person
   leaves all read it from the frame, and `PushIntent` carries it into the ledger row.
   It is not part of the agent API's `APPROVAL_REQUEST` event. Questions and every other card
   keep `AGNES_NEEDS_YOU`.
8. *Measurement.* Independently of push and of the Inbox, `ChatCardFacts`
   (`app/chat/card_facts.py`) keeps one `chat_card_facts` row per card a person
   could answer: chat, request, kind, when it was raised, its deadline, outcome,
   when it closed and the client that answered. No prompt, title, command or
   answer. A card closed because nobody could answer it (an unattended
   `api`-surface session, a channel seat) or a call answered without a card is
   left out. The outcome, its time and the answering client are taken when the
   runner reports them, before the frame goes out to any client. Writes are best
   effort, in event order on one thread per gateway process, and are dropped
   once 256 wait. The first outcome stays, except that a person's answer
   replaces `ended`; a conversation that ends after an answer was handed over
   but before its result came back records nothing. An outcome nobody saw (a
   restart, a takeover, a lost write) stays unset and is reported as `unknown`
   once the deadline passed. The answering client comes from the `X-Agnes-Client`
   header (`iphone`, `macos`, `web`, `cli`, anything else `unknown`) on the REST
   answer or on the request that minted the WebSocket ticket; it travels with a
   forwarded answer and is kept with the answer `CardAnswers` let through once
   that answer is handed over (written to the runner, including the message that
   resumes a parked approval, or published to the owning gateway), so a failed or
   losing attempt never sets it. It decides nothing. Every alert carries its `delivery_id`; `POST /api/v1/me/push-deliveries/opened`
   sets `push_deliveries.first_opened_at` once. `GET /api/admin/cards/report`
   (`agnes admin cards report`, MCP `admin_cards_report`) reads both. For a
   question answered on an engine that reports it resolved only after its own
   response, the recorded time includes that acknowledgement. Push counts take
   the alerts sent in the window and the opened ones among them, and cover only
   phones still registered: deleting a device deletes its ledger rows.

**Where state lives.**

| State | Where | Lifetime |
|---|---|---|
| Device bindings with `capabilities` and `alert_level`, the delivery ledger (`push_devices`, `push_deliveries`) | Postgres | ledger rows pruned after 30 days by `push-maintenance` |
| Whether an Inbox notification still has to be pushed (`notifications.push_state`, `push_generation`) | Postgres | the row's |
| Pushed Inbox notifications that were closed and not yet retracted (`push_inbox_closures`) | Postgres | until the drain handled them |
| APNs signing keys | vault rows `push/apns/sandbox/signing_key`, `push/apns/production/signing_key` | until an admin clears them |
| Presence, pending-card markers, resolved tombstones | coordination KV (`push:presence:*`, `push:card:*`, `push:resolved:*`) | 45 seconds, the delivery's expiry, 24 hours |
| First answer per chat card (`CardAnswers`) | memory of the gateway that runs the chat | settled answers capped at 4096 (oldest evicted first) and answers in flight at 1024; answers whose write was not confirmed are kept, without a cap, until the card or session closes; all lost on restart |
| Card facts (`chat_card_facts`) | Postgres | `audit.retention_days`, pruned by `audit-prune` |
| An open chat card in Needs you (`notifications` rows of kind `chat_approval` / `chat_question`, columns `visible_after`, `expires_at` from migration `0629_notification_visibility`) | Postgres; the per-card order and closure tombstones in the memory of the gateway that runs the chat (each kept until its card's expiry, at least 30 minutes; safety cap 65536) | the inbox retention; hidden after `expires_at` |
| Idempotency of a workflow approval or human task decision | `idempotency_key` and `idempotency_fingerprint` on the `workflow_approvals` / `workflow_human_tasks` row (migration `0628_decision_idempotency`) | the row's |

Workflow approvals and human tasks are decided on their row in one transaction,
so the row is the decider. `POST /api/workflow-approvals/{approval_id}/decision`
and `POST /api/workflow-tasks/{task_id}/answer` take the same `Idempotency-Key`
header: a resend by the same person with the same answer returns the recorded
decision, a different answer under the same key is refused
(`src/workflows/approvals.py::replayed_decision`). Their Inbox
notifications are pushed like any other (step 7).

**Best effort.** Push delivery and retract are best effort: Apple may delay or
drop a push, a phone that is offline or runs an older app keeps the
notification, and an answer from it is then refused because the card is
closed. `CardAnswers` lives in one process, so a gateway restart, or the
eviction of an old settled answer, forgets which answer won and which key it
carried; the runner's approval gate still takes only one decision per card.
During a coordination outage the pending-card marker cannot be written, so no
card push is queued, and presence reads as absent; both are logged.

**Keys and instances.** An APNs auth key (`.p8`) is created in the Apple
Developer account of the team that signs the app. Two shapes work, because
`production_key_id` and `sandbox_key_id` and their vault rows are independent:

- one key enabled for both Sandbox & Production, with the same key ID in both
  settings and the same `.p8` in both vault rows (what Keboola uses;
  Apple still supports such keys);
- a separate key per environment, Apple's default for a new key.

The same key serves every Agnes instance that pushes to the same app bundle ID;
each instance holds its own copy in its vault and its own `push.apns` settings
(`team_id`, `topic`, the key IDs) and switch. The environment follows the build
configuration in `clients/ios/project.yml`: Debug builds register as
`sandbox`, Release builds (including TestFlight and the App Store) as
`production`. A registration needs only its own environment to be configured.
Setup steps: [`clients/ios/README.md`](../clients/ios/README.md) and
`app/user_docs/push-notifications.md`.

**Open decision: push to the published app from a self-hosted instance.**
Nothing in the code ties push to where an instance runs; an instance pushes to
an app when it holds a key of the Apple team that signs that app. Whether
Keboola gives its key to instances it does not operate is a policy question,
and the proposed answer is that it does not, so a customer instance on its own
infrastructure would not push to the published app. The app itself still works
against such an instance, without notifications. Not decided; the two options:

- *The customer builds and signs its own app* with its own Apple team, bundle ID
  and APNs key, and sets `push.apns.topic` to that bundle ID. Nothing new on the
  server and no dependency on Keboola, so it keeps on-prem parity
  ([`CONTRIBUTING.md`](../CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity)),
  but every customer needs an Apple developer account, its own build pipeline
  and its own distribution, and its people get push only in that app, not in
  the published one.
- *Keboola operates a push relay* that customer instances call, holding the key
  on Keboola's side. Customers keep the published app, but each instance gains
  an outside dependency on a Keboola service (its availability, an
  authentication scheme between instance and relay, and the relay seeing which
  devices receive pushes and when), which on-prem parity requires to be
  approved and described.

The protocol is modelled in TLA+ in [`formal/human_decisions/`](../formal/human_decisions/)
(first answer wins, idempotent resend, retract on resolve; see
[`formal/README.md`](../formal/README.md)). Components and relationships:
[`docs/c4/MODEL.md`](c4/MODEL.md) (`gwChatManager`, `apiPushDevices`, `wkPush`,
`apns`).

### Corporate-memory access

The legacy `knowledge_items` store and its personal-item privacy boundary
were removed in M7 part B (#3838); the decision record is archived at
[`archive/ADR-corporate-memory-v1.md`](archive/ADR-corporate-memory-v1.md).
Who receives a memory item now is decided in one place,
`src/corporate_memory/delivery.py`: an active item reaches a caller whose
groups match its audience and who is granted one of its memory domains. See
[`corporate-memory-v2.md`](corporate-memory-v2.md) → *Delivery (M3)*.

---

## Source anchors: graph evidence beyond documents

A graph Claim needs a `corpus_file_id`, and every read path decides visibility from
it. A Claim whose source is a Source Record (an artifact, a table, a metric, a skill or a memory item so far) keeps
those columns by citing a **source anchor**: a `corpus_files` row with no chunks and
no blob, in a hidden `anchor_<kind>` collection, with the object's id in
`corpus_file_sources.source_stable_id`. `sha256` holds a hash of the source's fields.
`anchor` is a word for code; users and admins see **Source Record**. Switch:
`graph_source_anchors`. Writer: `source_anchors_repo()`, PG-only.

**Read rule (`src/source_anchors.py`, `ReadScope`).** The source decides on every read:

- `SourceAnchorGate` calls each kind's reader and maps the answer to anchor file ids.
  `ReadScope` then admits a Claim in an anchor collection only through those ids, or
  through the whole collection when the reader answers "all". `@prepares_source_anchors`
  runs this before any public `GraphPgRepository` method that takes a `scope` opens a
  connection, with no connection held while readers run.
- A reader that raises, or a kind with no reader, returns nothing. The writer refuses a
  kind with no reader.
- Anchor collections are removed from every readable set and refuse grants, so a grant
  to Everyone cannot skip the check. `file_corpora` lookups and `/api/collections/{id}`
  routes do not see them, including for admins.
- Names follow the file through `node_alias_file_sources`, never the collection.
- A table anchor says only "may read this table". Access policies do not reach the graph, so no row value may be written on a table anchor: a row filter or column mask would have nothing to apply to. `add_claim` enforces it for every path that writes a Claim: on `anchor_table` a Claim must be a node Claim with no attributes, whose quote equals `table_registry.name` read in the same transaction. Internal tables get no anchor.
- A metric is readable when every table it names resolves and is readable, as on the metric API, so a metric naming no table is readable by everyone. Only its display name enters the graph.
- A skill follows its own rule, not a catalogue. A plugin's skill is readable when the plugin is in the caller's served set (`served_plugin_keys`, the set `resolve_allowed_plugins` serves), which has no admin shortcut. A Store skill follows `store_audience` (`app/store_audience.py`), the rule `GET /api/store/entities` lists by. A restricted principal gets the plugins of its live intersection, and only approved Store items in it. The source id is the skill's path under `/marketplace/`: `curated/<marketplace>/<plugin>/skill/<name>` or `flea/<entity id>`.
- A memory item is readable when `select_items(audience_for(caller))` returns it, the same answer as delivery, so a person who dismissed an item stops seeing its Claims. Only scopes with `Scope.organisational` enter. The writer refuses any other item, or one that is not active, on every path: `ensure_source_anchor`, `write_record` and `add_claim`. The item's own Claim quotes its statement, equal to the current revision, so a person who may read the item reads there whatever the statement names.
- An admin keeps `unrestricted`, the fast paths and the admin surface shortcuts
  (`admin_surface_open`: correcting a subject, the corrections export, ingest reports)
  only while every anchor collection that exists answers "all". A credential that is
  narrowed (`surface='stack'`) or paused never gets "all" from the artifact reader.
- Without them, an admin who reads every collection keeps four abilities, each by the subject's own
  evidence (`src/sharepoint_access/admin_surface.py`). Correcting a subject needs a readable Claim of its
  own, so a subject behind a refusing kind answers 404, as an unknown id does. The corrections list and
  the `PUT` response keep only the names `alias_visible` admits (`readable_natural_keys`), and an edge
  endpoint it refuses becomes `None`; the stored snapshot stays whole, and a correction whose subject no
  longer exists stays out. Ingest reports stay whole for document collections. SharePoint scope counts
  follow `document_evidence_open`. Any other admin gets no names and `unavailable` counts.
- A `revealed` correction shows attributes but never the name of a source the reader
  cannot open: anchor-only aliases stay hidden, and `collection_graph_summary` blanks the
  document name in a conflict entry when the caller cannot read that document. Document
  aliases on a revealed subject stay visible, as spec §4 and its S9 test pin.
- Over `MAX_READABLE_ANCHORS` (10,000, the size the array form was timed at) a caller's
  anchored Claims are hidden and a warning is logged.

**Off states.** While no anchor collection exists, graph reads are byte-for-byte what
they were, plus one check for an anchor collection before the read. Once one exists,
with the switch off, or `sharepoint.read_model: document` with
`graph_source_anchors_document_mode` off, anchored Claims are hidden from everyone and
none can be written. With it on, document mode reads them through the same arm:
`fact_claim_visible` gains an anchored branch next to the ACL-membership and audience
branches, names follow `node_alias_file_sources` per anchor file, and unpinned `edges`
take the type-first plan, which ticket 13 of the company-graph
map timed.

**Record Route (`src/record_route.py`).** The `graph-record-reconcile` job runs hourly on
Postgres, does nothing unless `graph_record_route` and `graph_source_anchors` are both on,
and calls no model. For each kind it reads the source's own table, hashes the fields its
Claims come from (the name, the update time and the outgoing relationships) and compares that with the
anchor: same hash, nothing; different, the anchor's Claims and name are replaced in one
transaction through `add_claim`; source gone, the anchor is deleted; no anchor, one is
created. `sweep_orphans` runs after any change. Relationship types are the constant
`CORE_EDGE_TYPES` (`artifact uses table`, `artifact uses metric`, `metric computed_from
table`, and `skill` or `memory` `mentions table`, `metric` or `organisation`), and the writer refuses anything else. An edge Claim's quote is always its source's
own name, never the other end's, and the other end's name only comes from its own anchor,
so a reader of a shared artifact who cannot read the table sees the relationship with an
opaque id. An artifact whose head queries can't be resolved keeps what it had and counts as an
error, so a failing lookup can't remove its links.

**Skills and memory (`graph_record_skills_memory`).** Their own switch, because
`graph_record_route` on an instance would otherwise bring new kinds with no decision. Off, the
sweep skips both kinds, the writer refuses them, the readers answer nothing and any anchors stay
stored but hidden. These readers never answer "all", so while either kind has an anchor an admin has no
`unrestricted` and no `admin_surface_open`. An admin who reads every collection keeps the rollups for document
evidence (`document_evidence_open`): a subject with a Claim in a document collection, or in the collection of a kind
that answers "all", is readable by them. Library collection counts and `collection_graph_summary` read the rollups
(`rollups_answer_for`, never for a refusing kind's collection). The type map, facets and per-collection counts split
candidates (`node_evidence_split`, `edge_evidence_split`): those with such a membership row pass as they are, and only
subjects whose every membership row sits in a refusing kind's collection take the checked rule, row by row. Paged
`edges` reads keep the checked path, which stops at the page. In `all_evidence` mode a subject with a Claim the admin
can't read is hidden, so every read takes the checked path there while a kind refuses, and on a large graph that can
pass the time limit. An anchor collection with no files does not count. `POST /api/admin/graph/records/remove` removes a kind's anchors, rollup rows and collection,
refuses while the switch is on, and is safe to rerun. The sweep reads
`SKILL.md` only, not a skill's other files, and `type=skill` Store items only, not the skills
inside a Store plugin. A disabled plugin keeps its anchors, hidden by the reader, so enabling it
restores them. A plugin folder or Store folder that is missing or unreadable, or a `SKILL.md` over
`MAX_SKILL_BYTES` (1 MB, because each table and metric name is searched across the text), keeps what it
had and counts as an error. A marketplace sync runs the sweep for `skill` after it finishes; a failure or a
running sweep leaves it to the hourly one. An item is written by the sweep once it is active, and nothing
is written at capture. Retiring an item hides it at once, through the reader. `retire_item` and `decide` then
delete its anchor after their commit; a decision request that resolves a conflict decides inside its own
transaction, so that anchor waits for the next sweep.

`src/record_mentions.py` finds `mentions` by exact, case-sensitive name, with no LLM call. A
name of five or more characters holding an underscore, a digit or a space matches as a whole word. Any
other table name matches only as `` `name` `` or `name.column`, and any other metric name only as
`` `name` ``, because ordinary words such as `order` and `issues` are also table names. A memory item's
`entities` match exactly, or as `table.column`, with no such limit. Measured on a sample of 91 real
skills and items against 142 tables and 246 metrics, judged by hand: matching every name exactly gave
142 links, 92 of them false; this rule gave 58, 1 of them false. It misses a common word used in
prose, such as "the Jira organizations table".

**Organisations from an Entity List (`graph_record_organisations`).** An admin names one registered table in
`graph.organisation_list_table`, with `organisation_list_id_column` and `organisation_list_name_column`, read on
every call. Each row is one `organisation` node, keyed `organisation:id:<row id>`, so two rows with one name stay
two nodes; a second node with a taken name is labelled with its anchor's random id, never the row id. The sweep
reads only those two columns, through `policied_relation` and `get_analytics_db_readonly` (`src/organisation_list.py`),
and the anchor's only Claim quotes the row's name: `add_claim` refuses anything else on `anchor_organisation`,
including an attribute or an edge Claim, and still refuses any row text on `anchor_table`. Its reader answers all
or nothing: "all" when the switch is on, the caller may read the list table (`get_accessible_tables`, the table
reader's rule), the table has no `access_policy_sql` and isn't internal, and nothing otherwise or on any error.
Answering as one collection keeps a list of any size clear of `MAX_READABLE_ANCHORS`. The same three conditions are
checked when the setting is saved (`422 organisation_list_<reason>`), by the writer on every anchor and by the sweep:
while a policy is attached the reader hides every list-made name at once and the next sweep deletes every anchor,
past the delete share (`list_refused`); so does an internal table. Only those two pass the guard: a list that is
unregistered or no longer named hides at once too, but its anchors go only within the usual share, and a list that
can't be read stops the kind with nothing deleted. Until then a node a readable skill or memory item mentions stays reachable
as an unnamed endpoint, as a table's does. A citation opens the list table's catalog page, never a row, and the hash includes the table, so naming another
list with the same ids repoints the citations and keeps the nodes.

A skill's or memory item's text, and a memory item's `entities`, link to a row only when exactly one row matches
at `exact_core` (`src/facts/resolution.py`'s legal-form and stopword tokens dropped, with a dotted form such as `a.s.`,
`s.r.o.` or `S.A.` counted as its token). Two or more rows link to
neither, and the mention is counted in the kind's `ambiguous` and listed by
`GET /api/admin/graph/organisations/review`, which writes nothing and answers for the caller: it needs the list
table, and shows only the names and mentioning sources they may read. Prose matches only a whole name: every word as
the row capitalises it, no capitalised word joined before or after, and a one-word name only with a capitalised
or dotted legal form after it ("Quillfeather, Inc.", "Quillfeather a.s.") or an inner capital ("TessaLoop"). A name whose core is under four
characters is never matched. Measured read-only on the internal instance's CRM account list (6,990 rows, 115 cores
shared by two or more rows, covering 235 rows), judged by hand. Against 26 memory items and 50 marketplace skills,
matching every core gave 96 links, about two-thirds of them ordinary words that are also account names; this rule
gave 8, all right, and no ambiguous mention. Against a larger sample, 30 memory items and 91 skills, it gave 33 links to
13 accounts: 32 named the right company and 1 was a namesake, reached through a memory item's `entities`, with 4
ambiguous mentions. Of the 32, 28 named a tool, vendor or competitor the list also holds as an account, and 4 a
customer, so a list that keeps vendors produces mostly vendor links. It misses a one-word name written plainly, such as
a customer's bare brand name. Organisations from other evidence (Claim Extraction) are never merged by the sweep, because
correcting the row couldn't undo it: the review lists one matching exactly one row as an entry for
`POST /api/admin/graph/merges/apply`, one matching several under `ambiguous`, and one matching none as a name
seen but not on the list.

Guards, because a sweep deletes: existence comes from the source's table and never a
reader; an error reading a kind stops that kind and deletes nothing; a run deleting more
than `MAX_DELETE_SHARE` of a kind's anchors (or `MIN_DELETE_ALLOWANCE`, if larger) stops
and reports. `POST /api/admin/graph/records/reconcile` runs a sweep by hand and alone can
pass `allow_large_delete`, for one named kind; the job ignores its payload, because
`POST /api/jobs` takes any payload from any admin credential. The route refuses a chat or
MCP connector token. Unshare and trash write nothing. Artifact purge, table unregistration,
metric deletion and memory retirement (see above for one exception) delete the anchor and its names after their own commit, with any
switch state, and never fail the source's operation.

The core ontology is that constant and is not a semantic model: it carries no
`ontology_node_type:` marker, so `render_ontology` and the extraction fingerprint never see
it. Node keys are stable ids (`<kind>:id:<id>`) and never appear as a label; a title is only
an alias, and two objects with one title keep two nodes, the second named `title [id]` (an organisation's
second is named after its anchor's random id, so a list row id never shows). Each
name also gets a hidden `<kind>:<slug>:~` alias, because name search matches slugs, so a title
with a space or a three-letter metric name can be found.

**Citations.** A readable anchored Claim carries `source_record: {kind, id, url, label:
"record"}`, where `url` is the source's own page (`/artifacts/<id>`, `/catalog/t/<id>`,
`/metric-catalog/<id>`), which applies its own rule when opened. The writer sets the URL.
A metric's `url` is null while metric governance is off, because the metric catalog page
does not exist then.
It is absent when the Claim is not readable, including on a `revealed` subject. A file card
gives an anchored Claim no collection slug, and the Library evidence panel shows the quote
and a link instead of a preview.

**Read cost.** While anchored Claims are live, type-only search finds readable candidates with
a join rather than the correlated evidence test, which degrades to one scan per candidate once
the planner stops hashing it. Any other state keeps the old SQL.

**Still open.** Skills and memory. How a chat answer words a citation is left to the agent,
which gets the fields above.

## Hosted Data Apps

Off by default (`data_apps.enabled`). Lets analysts host their own web
applications — Flask/Dash dashboards, static SPAs — next to the data, using
the same upstream `data-app-python-js` runtime image and `keboola-config/`
app-repo contract as Keboola's existing Data Apps product. Full design:
[`docs/superpowers/specs/2026-07-21-data-apps-design.md`](superpowers/specs/2026-07-21-data-apps-design.md).

```
┌──────────────┐   deploy    ┌──────────────┐   docker    ┌──────────────┐
│   registry   │ ──────────▶ │ apps-runner  │ ──────────▶ │  runtime     │
│ (data_apps   │  spec +     │  (sidecar,   │  run/stop/  │  container   │
│  table +     │  config.json│  holds the   │  status     │ agnes-       │
│  git repo)   │             │  Docker sock)│             │ dataapp-<slug>│
└──────────────┘             └──────────────┘             └──────┬───────┘
       ▲                                                          │
       │ RBAC-gated ingress + wake-on-request                     │ :8888
       └──────────────────── ingress proxy ◀───────────────────────┘
                          `/apps/<slug>/…` (or subdomain)
```

- **Registry** (`src/data_apps/`, `src/repositories/data_apps.py`): the
  `data_apps` table is the source of truth (owner, repo mode/URL, resource
  limits, sleep state). `src/data_apps/spec.py` builds the runtime's
  `config.json` (git remote + secrets) and the Docker container spec from a
  registry row; `src/data_apps/git_repos.py` hosts internal (`repo_mode:
  internal`) app repos as bare git repos served over HTTP with
  push-to-deploy (`POST /api/data-apps/{slug}/deploy` fast-forwards the
  `agnes-live` branch and calls the runner).
- **apps-runner** (`services/apps_runner/`): the only process holding the
  Docker socket — deliberately dumb, no registry access or RBAC of its own,
  just `up`/`stop`/`resume`/`status`/`logs` translated to Docker Engine API
  calls over a token-gated internal HTTP API (`src/data_apps/runner_client.py`
  is the app-side client). Image name is allowlisted, mounts are fixed
  per-slug paths — no arbitrary image or volume ever reaches `docker run`.
  The same sidecar carries the chat-sandbox API when `chat.provider: docker`
  (`services/apps_runner/sandbox_api.py`, client
  `app/chat/sandbox_runner_client.py`): a separate route prefix with its own
  image allowlist, its own container-name confinement, and per-mount
  validation, so the chat gateway also stays off the socket.
- **Ingress proxy** (`app/api/data_apps_proxy.py`): reverse-proxies
  `/apps/<slug>/…` (and, when `data_apps.subdomain_base` is configured,
  `<slug>.<subdomain_base>`) to the running container, RBAC-gated the same
  way as every other resource type. A sleeping app gets woken on first
  request (holding page while it starts) rather than 404ing; an idle-reaper
  scheduler job puts unused apps back to sleep after
  `data_apps.default_idle_timeout_s`.
- **Recovery after host loss or restart.** The runner's Docker state lives on the boot
  disk, so a rebuilt or replaced host has no app containers, while the
  registry still says `running`. A container the runner reports `absent` is
  not a fault: the ingress proxy redeploys it on the next request (holding
  page), the idle-reaper's reconcile scan puts such a row to `sleeping`
  (`CONTAINER_GONE_DETAIL`, reported as `gone`), and the same scan moves a row
  left in `error` with detail `container absent…` back to `sleeping`. A
  pause-mode wake whose `resume` answers 404 `absent` or 409 `not_paused`
  redeploys instead. A container a host or daemon restart shut down is
  `stopped` with `stopped_cleanly` (Docker `exited`, exit code 0 or 143, no
  OOM kill) and is treated like `absent`, including a row left in `error` with detail
  `container stopped…` or, for a pause-mode app, Docker's `pause` (`is not
  running`) or `unpause` (`is not paused`) refusal. Any other `stopped` container (a crash loop, an OOM
  kill, or a runner that does not report `stopped_cleanly`) still becomes
  `error` after two sweeps and needs a redeploy.

Apps reach Agnes data the same way the CLI/MCP surfaces do — as an API
client, via an owner-scoped token injected as `AGNES_TOKEN` — never through a
mounted parquet. See spec §8 for the full rationale and the owner-inherited
access model this implies for sharing.

**Viewer identity assertion** (always on): every proxied HTTP request and WS
handshake also carries `X-Agnes-Viewer` — a compact HS256 JWT signed with a
per-app secret (`AGNES_VIEWER_SECRET`, derived from the server's signing key
plus the current deploy's service-token id, so it rotates in lockstep with
`AGNES_TOKEN` without being separately stored), claims `sub`/`email`/`name?`/
`groups` (capped at 200, `groups_truncated` when capped)/`aud`
(`data-app:<slug>`)/`iat`/`exp` (5 min)/`via`. Any inbound `X-Agnes-Viewer*`
header from the browser is stripped first, so the header is trustworthy only
because the signature verifies — the apps share one docker network, so an
unsigned header would be forgeable by a sibling app. The baked scaffold's
`server/agnesViewer.ts` (`getViewer`/`requireViewer`/`viewerTokenFrom`) is
the sanctioned way to read it; new container env `AGNES_APP_SLUG` carries the
`aud` value it checks against.

**Opt-in viewer data identity** (`data_identity: viewer`, a Postgres-only
column per the A3 PG-first ratchet — `501 requires_postgres_backend` on a
DuckDB-backed instance): when set, the proxy additionally adds
`X-Agnes-Viewer-Token`, a short-lived (10 min) server-signed bearer token the
app may forward as `Authorization: Bearer …` in place of `AGNES_TOKEN`.
Agnes then evaluates RBAC as **owner ∩ viewer**, live per request — never a
straight swap to the viewer's own grants, and no admin god-mode on either
side — and binds a table access policy's `$user_email`/`$user_id`/
`$user_groups` (see [`docs/table-access-policies.md`](table-access-policies.md))
to the viewer rather than the owner. When a PAT authenticated the proxied
request, or a preview credential minted from one, the token carries those
credential ids (`parent_token_ids`) and is refused as soon as any of them is
revoked, deleted or expired. When a browser session authenticated it, the
token carries the session's subject, issue time and expiry (`parent_session`);
when an MCP connector token did, that token's hash
(`parent_oauth_token_hash`). The viewer token then ends when the session
expires or is revoked (the revocation check needs Postgres), or when the
connector token is revoked or expires; an in-chat preview credential carries
the same claims from the credential that requested it. Default mode (`owner`) is unchanged from
today's behavior: no such header is ever sent. Switching modes redeploys the
app (the new
`AGNES_DATA_IDENTITY` env is baked into the container spec, same as
`AGNES_TOKEN`) via `PATCH /api/data-apps/{slug}`, `agnes app set-identity`,
or MCP `data_app_set_data_identity`. A draft inherits its parent app's data identity when it is created and follows later changes to it. Full rationale:
[`docs/superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md`](superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md).

**Jobs** (`agnes-config/jobs.json`, rollout switch `data_app_jobs`, Postgres-only
tables `data_app_jobs` and `data_app_job_runs` from Alembic `0523_data_app_jobs`,
`data_app_jobs_repo`, `app/services/data_app_jobs.py`): a prod deploy of an
internal-repo app reads the file at the deployed sha next to `tables.json`
(`apply_jobs_file`) and replaces the app's job rows with the ones it declares,
also while the switch is off; an invalid file is a note in the deploy answer and
leaves no job, and a rollback re-reads the file at the sha it rolls back to.
Definitions are rows of their own table rather than a column of `data_apps`, so
the feature stays Postgres-only without a DuckDB sibling, and a job keeps its
`defined_at`, the anchor of its schedule before its first run, across deploys
that leave its schedule alone. The scheduler row `data-app-jobs-due` runs every
minute on every Postgres instance, whatever the switch says, and enqueues the
worker kind of the same name under a fixed idempotency key, so a tick still
running dedupes the next. Each tick reaps first: an exited container's run is
recorded (`succeeded` for exit 0, `timed_out` for 124, `failed` otherwise) with
its exit code, last line and the last 64 KiB of output, and the container is
removed with its config directory; a container still running two minutes past
`timeout_s` is stopped and recorded `timed_out`; one the runner no longer has,
once the runner's `up` budget has passed, is `lost`; and a job container with
no running row is removed. Only while the switch is on does it then start every
job whose schedule is due since its last run, or since `defined_at`, on a prod
app that is deployed and `running`, `sleeping` or `deploying`. With the switch
off the tick still reaps the runs already running, so they are recorded,
stopped at their time limit and removed with their tokens; a manual start
answers `409 data_app_jobs_disabled`. A manual start is also refused with
`409 data_app_not_running` while the app is stopped or failed. The worker never
waits on a container: the minute tick is the poll, so no worker slot is held for
a job's lifetime and a restarted worker loses nothing. The run row is written
before the container exists, under a partial unique index that admits one
`running` run per job (`409 data_app_job_running`).
A job may declare `params` (Alembic `0626_data_app_job_params`): `parse_job` compiles
them with `src/workflows/param_schema.py`, the one parameter schema (the workflow
shorthand, `compile_shorthand`, compiled to a JSON Schema subset: text, numbers,
yes/no, choice, `date`, list, object, required, help as `description`), and stores the
result in `data_app_jobs.params`; a job with its own schedule may not require one
(`job_params_required_on_schedule`). A start checks the values against it
(`check_values`: an undeclared name, a missing required param or a wrong type is
refused) and keeps them in `data_app_job_runs.params`; the audit row names them
(`param_names`) without the values. The runner writes them as `params.json` next to
`config.json`, so the job reads `/data/params.json` (`AGNES_JOB_PARAMS_FILE`), and
`build_job_spec` adds `AGNES_JOB_PARAM_<NAME>` per value given. Params are not secret;
credentials stay in `config.json`.
A run's container (`POST /apps/{slug}/jobs/{run_id}/up` on the apps-runner, with
`status`, `logs`, `stop` and `rm`) is `agnes-dataapp-<slug>_job-<run_id>`,
labelled with the app, the job and the run, so `GET /apps` reports it as
`kind: job`. The runner sets the isolation itself whatever the spec asks: the
internal app network (created internal, refused when it exists and is not), every
capability dropped, no new privileges, a bounded pids limit, memory under the same
host memory admission as the web container, no ports, no restart policy, no
health check, an init process, `config.json` and `params.json` mounted read-only at `/data` from
`apps/.jobs/<run_id>`, and the app's cache volume. Its entrypoint
(`src/data_apps/spec.py::build_job_spec`) is `timeout --kill-after=30 <timeout_s>`
around the runtime image's own steps (`export_secrets`, `hooks/bootstrap-app.sh`,
which clones `agnes-live`, then the app's `keboola-config/setup.sh`) and
`exec sh -c "$AGNES_JOB_COMMAND"` in `/app`, so the time limit holds while no
worker runs. Each run gets its own `AGNES_TOKEN` and git credential, minted at
start like the web container's (`mint_job_credentials`): for an app bound to a
service account they belong to the account; any other app's run gets the owner's,
and a viewer-mode app's job has no viewer
and reads as the owner, like the web container's own calls. The run's
`AGNES_TOKEN` carries the token scopes `data-app:<slug>` plus the job rights
(`users.job_scopes`) of the bound service account (none for an owner-run app)
and a `job_run` claim with the run id. Its token scopes are its whole reach:
the hosted-app data surface and this app's own tables and files routes, plus
the routes its job rights name, never another app's. `resolve_token_to_user`
refuses it as soon as its run row is no longer `running`, looked up on every
request; the web container's runtime token has no token scopes and is checked
as before. Audit rows that the `/api/own-groups` writes and `PUT
/api/service-problems` write with a job run token carry `data_app_slug` and
`job_run_id`. The run's two tokens are named
`data-app-job:<slug>` and `data-app-git:<slug> (job <run_id>)`, live `timeout_s`
plus ten minutes, and their ids are stored on the run row. They are deleted when
the run is recorded, when the start fails, when the app is stopped or deleted, on
owner transfer, when the app's identity changes (bind, unbind, rebind) and when
its service account is deactivated; a run is marked finished only once its
tokens are deleted, so a failed delete is retried on the next tick. Each start
writes the audit event `data_app.job_run` with the job, the run, who or what
started it, the deployment id, the deployed sha, the data identity and, for a
bound app, the service account id. For an app bound to a service account, a
`failed`, `timed_out` or `lost` last finished run of a job is a service problem
(source `job:<slug>`, one problem per job) in every admin's inbox; the job's next
good run, removing the job, unbinding the app or deleting it closes it. It is
announced once, when the run ends. If that report fails, each `data-app-jobs-due`
tick retries it for an hour: for a run no workflow started, of an app outside the
trash that has not changed since the run ended (`data_apps.updated_at`). The
retry announces it to each current admin who has neither an open notification
for the problem nor one created since the run ended, and posts it to the alert
webhook only if the problem was not already open before the run ended and no
post for it was queued since (`service_problem_posts`). So each admin is told
once, the post goes out once, and the retry announces only what the report at
the run's end would have announced. An
unbound app's jobs report nothing to admins. The service-account detail
(`GET /api/admin/service-accounts/{id}`) lists the apps bound to the account
with each job's last run. Egress goes through the data-apps egress proxy
like the web container's. The proxy cannot tell which app a connection comes
from: it reads only the request line and the target, never a
`Proxy-Authorization` header or the peer address, and the data-apps instance
runs with a static `EGRESS_ALLOW_HOSTS=*`, so a per-app host list is not enforced
and the instance-wide allowlist is the bound.

With a BigQuery table in `passthrough` enforcement mode, a viewer-identity
app's reads of it run inside Agnes under the viewer's own delegated Google
credential (`connectors/bigquery/delegated.py`); the credential never reaches the
container, only result rows do. The app's code therefore receives exactly the
rows the viewer may read, and the author's code decides where they go next.
Under admin view-as the proxy mints no `X-Agnes-Viewer-Token` while any
BigQuery table reads as passthrough (`403 principal_unresolvable`). See
[`source-permissions.md`](source-permissions.md#limits-and-trade-offs).

That token's `data-app:<slug>` scope is enforced fail-closed in
`app/auth/pat_resolver.py`: it is admitted only on the app data surface —
`/api/query`, `/api/data`, the `/api/catalog` read routes, `/api/metrics`,
`/api/glossary`, the read-only `/api/semantic-models` members, and the
`/api/v2` catalog/schema/sample/scan routes the `agnes` CLI calls from inside
a container — and refused everywhere else, notably `/api/admin/*` and the
credential-minting routes. The allowlist is exact paths plus narrow subtrees,
not one entry per router, so a route added later under an allowed path is not
admitted by accident; a test walks the real route table to keep that honest.

The scope narrows which **endpoints** the app may call; it does not narrow
**which rows** it sees — inside that surface the app still reads with the
owner's grants, evaluated live per request.

**Container hardening** (spec §10): every data-app container runs
`cap_drop: ALL`, `no-new-privileges` and a `pids_limit`
(`data_apps.container_pids_limit`, default 512) — never applied to the
chat-sandbox path, which needs broader write access for agent-authored code.
A read-only root filesystem (`data_apps.container_read_only`) is available but
**off by default**: it needs a tmpfs allowlist verified against the shipped
runtime image, whose nginx + supervisord write outside the `/tmp` + `/app`
tmpfs the spec builder currently supplies, so turning it on unverified would
crash-loop every hosted app.

**Origin isolation** (`data_apps.allow_same_origin`, default **off**): a hosted
app runs user-authored JS, so *where* it is served decides what that JS can
reach. Served on the **main origin** (`/apps/<slug>/…`) it is same-origin with
the Agnes `/api`, so its JS can `fetch('/api/…', {credentials:'include'})` with
the viewer's own session cookie and read the response — mint a PAT, read admin
config — because same-origin reads need no CORS and the `CsrfOriginMiddleware`
only refuses *cross*-origin state changes. No response header closes this (a
same-origin `window.open`/`<iframe>` to `/api` is DOM-readable and ungoverned by
CSP). The only fix is origin isolation: configure `data_apps.subdomain_base` so
apps are served from their own origin (`<slug>.<subdomain_base>`), where the
existing CORS policy blocks the credentialed read and `CsrfOriginMiddleware`
blocks the write. The ingress proxy therefore **refuses** to serve an app on the
main origin unless one of: the request carries a per-app `data-app-preview:<slug>`
token (the in-chat preview — served same-origin only to a caller who already
holds a short-TTL token for *that* app, so a plain drive-by navigation to
`/apps/<other-slug>/` stays refused), or the operator opts into
`data_apps.allow_same_origin` / `AGNES_DATA_APPS_ALLOW_SAME_ORIGIN` (serve ALL
apps same-origin — trusted authors only). Requests that arrive on a data-app
subdomain are always served. A startup log flags an enabled-but-unservable
posture (no isolated origin, no opt-in).

The isolated-origin signal is the request's `Host` (rewritten by
`app/data_apps_subdomain.py`), so the TLS-terminating reverse proxy in front of
Agnes **must route by Host** — a `<slug>.<subdomain_base>` request should reach
Agnes only when the client genuinely connected to that subdomain, and a
client-supplied `Host` that doesn't match the terminating certificate should be
rejected or normalized. A browser cannot forge `Host` for a cross-origin request,
so this is a deployment-correctness requirement rather than a browser-reachable
bypass; when `subdomain_base` is unset the marker is never set regardless of
`Host`.

**Session cookie on app subdomains** (accepted residual risk): with
`subdomain_base` set, `session_cookie_domain()` (`app/instance_config.py`)
scopes the `access_token` session cookie to the parent of `subdomain_base`, so
the browser also sends it to `<slug>.<subdomain_base>`, where
`_resolve_proxy_caller` (`app/api/data_apps_proxy.py`) uses it to authenticate
the viewer. The proxy keeps an app's HTTP responses from touching that cookie
(#5582): it drops an app `Set-Cookie` that names an Agnes cookie (`access_token`,
`web_csrf`, `agnes_*`, `adp_preview*`), drops one whose `Domain` is not the
app's own host, and drops `Clear-Site-Data`. On the main host (path-prefix
serving at `/apps/<slug>/`) it also drops a `Set-Cookie` for Starlette's
`session` cookie (OAuth state and `login_next`), one whose `Path` lies outside
`/apps/<slug>/` or that carries a `Domain`, one whose last `Path` is missing,
empty, relative or longer than 1024 bytes after trimming spaces and tabs (browsers
ignore such a `Path`) when the request URL does not literally start with
`/apps/<slug>/` (a percent-encoded `/apps%2F<slug>%2F...` gives it a default
path of `/`), and the origin-wide
`Service-Worker-Allowed`, `Strict-Transport-Security`, `NEL`, `Report-To`,
`Reporting-Endpoints`, `Set-Login`, `Alt-Svc`, `Accept-CH`, `Critical-CH`,
`Origin-Agent-Cluster`, `Sec-Session-Registration` and
`Secure-Session-Registration` headers, so an app's HTTP responses cannot set
cookies for, register a service worker over, or change browser policy for the
rest of the Agnes origin. On its own subdomain an app keeps its own `session`
cookie. It cannot stop the app's own
script. JavaScript on the app host can write
`document.cookie = "access_token=<value>; domain=<D>; path=/"` for a parent
domain `D` other than the real cookie's own. A write for the real cookie's own
domain is ignored, because the real cookie is `HttpOnly`. The browser keeps the
planted cookie as a second `access_token` and sends it after the older real
one. Starlette keeps the last value, so the planted cookie wins on every host
under `D`:
- With the recommended `subdomain_base` of `apps.<DOMAIN>`, `D` is the parent of
  `DOMAIN`, and the main host is hit. For example, on `agnes.example.com` that is
  `example.com`.
- With an apex `DOMAIN`, the parent is a public suffix, so the main host is out
  of reach. `D` = `subdomain_base` still hits every other app host, where the
  proxy authenticates viewers from it.

With an invalid value, the viewer is signed out. With a valid token of the
app's author, the viewer is signed in as the author, and this also works on a
browser that has no Agnes session (login CSRF). Signing in again without
signing out does not help: the new sign-in replaces the real cookie but keeps
its original creation time, so the planted one is still sent last. Signing out
first does help, until the app plants the cookie again; so does clearing the
site's cookies for `D`. The same write can plant `agnes_elevation`
(`app/auth/elevation.py`), un-pausing an admin's elevation, which is a consent
gate rather than a boundary. The in-chat preview cookie is closed to this
write. Over HTTPS (`cookie_secure()`), `POST /api/data-apps/{slug}/preview-grant`
sets it as `__Host-adp_preview_<slug>`, and `_resolve_proxy_caller` reads only
that name. A browser accepts a `__Host-` cookie only host-only, `Secure` and
with `Path=/`, so an app host cannot plant it for the main host. Without this,
an app could plant its author's preview token, optionally with the author's
session, and get itself served on the main origin with the viewer's session,
bypassing the origin isolation above. Over plain HTTP the bare names are still
read, because browsers refuse the prefix there; subdomain serving over plain
HTTP is for local development only.

This risk is accepted: authors who can build and deploy apps
are trusted to this degree, and an instance whose app authors are not should
leave `subdomain_base` unset and keep `data_apps.allow_same_origin` off, which
serves apps only as the in-chat preview. Closing it needs one of these:
- a host-only `__Host-` session cookie on the main host, plus a one-time
  per-app sign-in handoff, like the artifacts reader's `/_handoff`;
- serving apps from a separate registrable domain, so the browser never shares
  cookies between the app host and Agnes;
- as a partial step, treating a request that carries more than one
  `access_token` as unauthenticated. That turns the takeover into a sign-out
  but leaves login CSRF open.

**Deploy-time exposure check** (#1946, warn-first): `POST
/api/data-apps/{slug}/deploy` runs a pure, best-effort static scan
(`src/data_apps/deploy_check.py`) over the target commit's tree before
fast-forwarding `agnes-live` — a signal, not a gate, unless the operator
opts into `data_apps.deploy_checks: block` (default `warn`; `off` disables
it entirely). It flags, line by line: <a id="da001"></a>`DA001` and <a
id="da002"></a>`DA002` a static-file server root that isn't scoped to a
named subdirectory (Node `express.static`/`serveStatic`/fastify-static;
Python `StaticFiles`/`send_from_directory`/`app.static_folder`); <a
id="da003"></a>`DA003` an nginx `root`/`alias` serving `/`, `/app`, or a
bare top-level mount, or `autoindex on`; <a id="da004"></a>`DA004` the whole
process environment serialized into a response; <a id="da005"></a>`DA005`
the injected `AGNES_TOKEN`, `AGNES_VIEWER_SECRET`, or the
`X-Agnes-Viewer-Token` header value echoed back on a response line (beyond
these three named credentials, arbitrary per-app secret names are noisier to
match safely and are tracked for a v2); and <a id="da006"></a>`DA006` (informational) debug
mode left on. `agnes app deploy` prints any findings under the `State:`
line; `POST .../deploy`'s response carries them as an additive
`deploy_check` key whenever the scan ran. An externally-hosted repo
(`repo_mode=external`) can't be scanned — its source never reaches Agnes —
so `warn`/`off` surface `deploy_check: {"status": "skipped", "skipped":
"external_repo"}` instead, while `block` refuses the deploy outright
(`deploy_check_unavailable_external_repo`) rather than silently exempting
an unscannable app from the operator's own policy. No findings are
persisted and there is no admin UI for them in v1 — each one lives for
exactly the one deploy request's response and audit row.

**Network egress**: a data-app container sits on the `agnes-dataapps-internal`
bridge, which is `internal` — no default route. Its only way out is the
`dataapps-egress-proxy` sidecar. Its host allowlist is any host — the runtime
image installs dependencies from PyPI/npm at boot, so a narrow one breaks
apps — and static: how it should be configured is an open decision, not
something this change settled. The proxy denies the cloud metadata endpoints
and the private ranges whatever the allowlist says, which is what keeps the
rest of the deployment out of reach.

**Egress is HTTP and HTTPS — a platform constraint, not an
oversight.** The proxy speaks `CONNECT` and absolute-form HTTP, and only to
ports 443 and 80 (`EGRESS_ALLOW_PORTS=80,443`); a raw TCP client does not use
`HTTP_PROXY`, the bridge offers no other route, and a client that tunnels
through `CONNECT` to another port is refused, so a database driver or an SMTP
send is outside what a hosted app can do. What a
hosted app is for is the data Agnes already holds, reached over
`AGNES_INTERNAL_URL`, and the warehouses worth reaching directly (BigQuery,
Snowflake, Databricks) all speak REST. Carrying arbitrary TCP would mean a
second proxy protocol and a compatibility promise across drivers that honour
no proxy setting at all; if a use case ever needs it, that is the decision to
revisit. `apps-runner`, which holds the Docker
socket, is on neither bridge; `app` is, because ingress addresses the container
by name. What this does NOT separate is one hosted app from another: they share
the bridge and can address each other directly, as they did before. Isolating
them needs a network per app, which means attaching `app` to each at runtime --
multi-homing the API container is what previously broke its BigQuery metadata
auth, and the `gw_priority` pin in `docker-compose.yml` exists to prevent
exactly that. Which bridge an existing app lands on depends on
whether its container is RECREATED: a deploy recreates it, and so does a wake
that goes through `redeploy_current`, but a `sleep_mode: pause` app is merely
unpaused and keeps the container it had. A VM replacement takes every
container with it, so nothing survives it to keep the old bridge; an in-place
upgrade restarts compose services only, so an app still running (or paused)
there stays on `agnes-apps` until something recreates it (AGN-001 /
TEAG-138). Such a container does not use `dataapps-egress-proxy`, so neither
its host rules nor `EGRESS_ALLOW_PORTS` apply to it. A job runs in a container
of its own, created for each run on `agnes-dataapps-internal`, so it always
goes through the proxy.

The host firewall below predates that and still applies to `agnes-apps`, where
those older containers live. On a cloud VM their reach includes the instance
**metadata server**
(`169.254.169.254`), from which a compromised app could read the VM's
service-account token and pivot to the whole cloud project. The
`customer-instance` Terraform module blocks this at the host firewall — an
idempotent `DOCKER-USER` iptables DROP from the `agnes-apps` source subnet to
`169.254.169.254/32`, installed at boot (see the `container-metadata-hardening`
block in `infra/modules/customer-instance/startup-script.sh.tpl`). It is
source-scoped, not a blanket block, so the Agnes app container's own metadata
use (e.g. BigQuery GCE-metadata auth) is unaffected — the `app` service pins
`default` as its gateway network (`docker-compose.yml` sets BOTH
`networks.default.gw_priority` — the field that actually selects the gateway
on Docker Engine ≥ 28, where `priority` deliberately does not — and the older
`priority`, which pre-28 engines derive the default route from via connection
order) so its egress routes via `default`, keeping its source IP out of the
`agnes-apps` subnet the rule matches. `gw_priority` requires Compose CLI ≥
v2.33.1 — older Compose rejects the key at validation. The rule resolves the
subnet at boot; re-run the block (or reboot) after any manual `agnes-apps`
network recreation. For a non-Terraform host
(plain docker-compose), install the equivalent rule yourself:
`iptables -I DOCKER-USER -s <agnes-apps-subnet> -d 169.254.169.254/32 -j DROP`
(resolve the subnet with `docker network inspect agnes-apps`). Least-privilege
the VM service account regardless — the firewall rule is defense-in-depth, not a
substitute for a narrowly-scoped SA.

### App-owned tables

A hosted app can declare tables and append rows to them, giving a
survey/form app somewhere Agnes-governed to write its collected data; this
is the only sanctioned write-back path for a hosted app —
`PUT /api/data-apps/{slug}/tables/{table}` (declare/evolve) and
`POST /api/data-apps/{slug}/tables/{table}/rows` (append); CLI `agnes app
tables …`, MCP `data_app_table*`. Rows are **append-only**: the server stamps
`_submission_id` (UUID), `_submitted_at` (timestamp) and `_submitted_by`
(identity, see below) on every row — an app never updates or deletes a row
it already wrote.

Storage reuses the existing `extract.duckdb` contract, one source directory
per app:

```
${DATA_DIR}/extracts/data_app_<app_id>/
├── extract.duckdb                        # _meta row + inner view per table
├── .locks/<view>.lock                    # fcntl advisory lock, one per table
├── .locks/extract.duckdb.lock            # serializes writes to extract.duckdb
└── data/<view>/
    ├── _schema.parquet                   # 0-row typed part, rewritten on column add
    ├── 20260909T101500123456Z-3f9c2a1b.parquet   # one part per append request
    └── compact-20260910T061500Z-7e4d1a2b.parquet # nightly merge output
```

`<view>` is `app_<slug.replace("-","_")>_<table>` (slugs never contain `_`,
so the mapping is injective) and is, by construction, the SAME string as the
`table_registry` id/name, the inner view, and the master view an analyst
queries — `SELECT * FROM app_<slug>_<table>` works from `agnes query`, chat,
or MCP exactly like any other table. The registry row is
`source_type="data_app"`, `query_mode="local"`, `server_only=true` — it never
reaches `agnes pull`'s manifest, since a respondent's raw answers are not
something to hand out as a laptop parquet by default (see RBAC below). The
view name budget is 64 characters (`src/identifier_validation.py`); a
declaration that would exceed it is refused (`422 table_id_too_long`,
reporting the remaining budget) rather than silently truncated.

Every write to `extract.duckdb` (declare, evolve, delete, the `_meta` stats
refresh) goes to a private copy that is renamed over the original, never to
the file in place: DuckDB refuses a read-write open of a file that another
connection in the same process has attached ("Unique file handle conflict"),
and the per-request query readers, the view rebuild and the DuckLake ingest
all hold it attached or open while they run. A reader keeps the file it
attached, and the next attach sees the whole new file, never a view without
its `_meta` row. A direct read-only open made while another connection in the
process still has the old file open gets DuckDB's cached instance of the old
file; the rebuild the write owes runs later and reads the new one. The copy
holds only `_meta` and the inner views, and writes to one app's file take turns
on `.locks/extract.duckdb.lock`, including the `_meta` stats refresh after every
append.

A declare writes the schema part and the `extract.duckdb` `_meta` row/inner
view, the registry row and the declaration under the per-app lock, and answers
without refreshing the master views: the refresh it owes goes to a
`data-app-tables-rebuild` job (HEAVY lane), which runs `rebuild_source()` (a
full `rebuild()` after a delete) once the analytics rebuild lock is free, so a
declaration never waits behind a scheduled sync or another app's rebuild. Until
the job lands the table takes appends but its master view does not exist yet
(`"rebuild": "pending"` on the declare and `GET` responses). An append publishes its parquet
part and then bumps the declaration's counters in Postgres; if that second
step fails the part is withdrawn again (under the table lock) so the failed
request leaves nothing behind, and a client-chosen `idempotency_key` makes a
retry replay the earlier part — the part's filename carries a tag derived from
the key, so the guarantee survives a crash between the two steps and lasts
until compaction merges the part away. An append does **not** rebuild:
it writes one new parquet part under `data/<view>/` and the inner view (a
glob over `data/<view>/*.parquet` with `union_by_name=true`) picks it up at
query time on the legacy DuckDB backend — the `_meta` row's `rows`/`size_bytes`
refresh is best-effort (a same-process RW open of `extract.duckdb` can
transiently collide with the read path's own attach; the nightly compaction
sweep is the authoritative refresh). On the **DuckLake** analytics backend,
which is copy-ingest rather than ATTACH, an append instead schedules a
debounced per-source `rebuild_source()` (at most once per 60 s per source, on
a timer thread, never in the request), so a just-appended row can lag
briefly before it is queryable there. Every rebuild the platform still *owes*
is recorded as a marker file under `extracts/.data_app_rebuild_pending/<source>`:
a declare/delete stamps a fresh token before its writes and again after them
(a delete's marks it full), an append writes a plain `append` marker. A rebuild clears
the marker only if it still holds the token read before the rebuild started, so
a change stamped while a rebuild runs stays owed. The marker survives a worker
restart; the queued job, the next append or declaration on that source and the
nightly compaction sweep pick it up, and the declare/delete responses and audit
rows report `"rebuild": "pending"` rather than a silent success.
Declaring too many tables, too many columns, too large a request, or too
much total data all fail with a typed error (`tables_quota_exceeded`,
`too_many_columns`, `request_too_large`, …) rather than silently degrading.

**Compaction** runs once daily (06:15, `POST /api/data-apps/compact-tables`,
scheduler job `data-app-tables-compact`): parts older than
`data_apps.tables_compact_after_hours` are merged into one `compact-*.parquet`
part per table (a table already larger than `data_apps.tables_compact_max_bytes`
is skipped for that sweep), which also corrects any drift in the
`_meta` row counts and the declaration's `row_count`/`size_bytes`/`part_count`
(a compaction interrupted between publishing its merged part and unlinking
the inputs is finished by the next locked operation on the table — append or
sweep — which recounts the stats right away, since the running counters still
describe the pre-merge part set; the commit manifest is fsync'd before the
merged part is published and the same candidate list is stored in the merged
parquet's key-value metadata, so an unreadable manifest is repaired from the
committed artifact — and if even that is missing, the manifest is kept and
compaction of that table refuses with `CompactionRecoveryError` until an
operator resolves it, rather than merging the duplicates for good). Declarations, appends, deletes and
compaction serialize on per-app/per-table `fcntl` advisory locks under
`<source>/.locks/`, which are **host-local**: the assumption is one shared
`DATA_DIR` per host (the compose topology, the same assumption the Jira
connector's month-file locks make). A role-split deployment (the `mtier` profile) whose API
replicas write the same `DATA_DIR` from different hosts must not enable
app-owned tables until that lock is moved onto the coordination lease
(`try_acquire_op_lease`); the Postgres `UNIQUE(app_id, table_name)` on
declarations is the only cross-host guard today. An append additionally runs the same merge *inline*, on the
oldest half of a table's parts, once it crosses
`data_apps.tables_inline_compact_threshold` parts — a table that still can't
be brought under `tables_max_parts_per_table` even after that fails the
append with `429 too_fragmented` rather than growing without bound between
nightly sweeps.

**Access:** only the app's owner, its collaborators and an Admin can read a table's declaration,
stats, or rows (`GET`/`PUT`/`POST rows`) — a `resource_grants` DATA_APP grant
that lets someone open the app does **not** also let them read what other
people submitted to it. Wider sharing goes through the normal path: an admin
adds the (`server_only`) table to a data package and grants that package to
a group, the same as any other table. Because the row is `server_only`, a
[table access policy](table-access-policies.md) can still be attached on top
for row/column filtering.

**Identity.** In *owner* data-identity mode the only credential in the
container is the owner-scoped `AGNES_TOKEN`, so `_submitted_by` is populated
only when the app forwards the `X-Agnes-Viewer` request header it received
back as the append's `viewer_assertion` body field — an HS256 JWT the proxy
already attaches to every inbound request, verified server-side but naming
an identity the APP OWNER could forge for their own app (never absent
without the app cooperating). In *viewer* data-identity mode the app instead
forwards a server-signed, short-lived viewer token as its own bearer
credential, which resolves to a verified `_submitted_by` with no
forgery surface. Either way a caller who supplies a `viewer_assertion` that
fails verification gets `422 invalid_viewer_assertion` — never a silent
anonymous row.

**Postgres-only.** Declarations, stats and column lists live in the
`data_app_tables` table (migration `0120_data_app_tables`,
`src/repositories/data_app_tables_pg.py`) — there is no DuckDB app-state
sibling (A3 ratchet). On an instance still running the DuckDB app-state
backend every route under `/api/data-apps/{slug}/tables*` answers the typed
`501 requires_postgres_backend` rather than a raw crash.

**Deploy-time declaration.** `agnes-config/tables.json` in an internal app
repo is applied on every `POST /api/data-apps/{slug}/deploy` (soft-fail: a
malformed or conflicting entry is reported in the deploy response, never
blocks the deploy) — the REST API and this file are both first-class ways to
declare a schema, so an app can ship its schema as code instead of (or in
addition to) declaring it at startup.

**Lifecycle.** Deleting a draft purges its tables with it (drafts have their
own namespace, so nothing else is affected). Deleting the app itself does
**not** delete its tables — an admin/owner deletes them explicitly
(`DELETE /api/data-apps/{slug}/tables/{table}`), and an admin can also purge
an orphaned declaration (the app row already gone) once there is no owner
left to authorize against.

### Agent access to data apps

Behind the `agent_data_app_access` rollout switch, an agent reads what a hosted app shows and
may write through it, without opening its web page. The app's owner (or an Admin who reaches
it) turns agent access on per app, chooses every agent or a list of agents, and syncs the app's
description: `agnes-config/views.json` read at the app's deployed version (`deployed_sha`), with
`about`, `metrics`, `charts`, `tabs`, read-only `views` and `actions`. The state lives in
`data_app_agent_access`.

- **Reads** run a declared view through the catalog query path
  (`POST /api/data-apps/{slug}/views/{view}/read`) as the principal the caller acts as: the
  person who asked, or the agent's owner for a schedule; the app's data identity picks whose
  reach applies (`owner`, `viewer`, `service_account`), always intersected with the agent's own
  scope (`resolve_acting_identity`; the rule is in [`agents.md`](agents.md)).
- **Writes** call a declared action (`POST /api/data-apps/{slug}/actions/{action}/call`): Agnes
  calls the app's container itself with a signed `X-Agnes-Viewer` assertion for the person and
  the identity headers the app declares in `identity_headers`, filled from the verified identity
  and repeated in the assertion's `hdr` claim so the app can verify them. An agent can set none
  of them. Only an app that runs in a container Agnes runs is reachable this way; an app behind
  another platform's proxy needs that proxy to accept a verified person from Agnes first.
- **UI commands** drive the person's open view (`POST /api/data-apps/{slug}/ui-commands`): the
  app declares named UI targets under `ui` in `views.json`, the agent sends a target name and typed
  parameters, and the command goes into an in-memory queue per process, keyed by (person, app slug)
  in `src/data_apps/ui_commands.py` (no table, no Redis: the product runs as one process, so a
  restart drops pending commands, which expire after 60 seconds anyway; a queue holds at most 20).
  The viewer page long-polls `GET /api/data-apps/{slug}/ui-commands?wait=25` for its own person only
  and reports `POST .../ui-commands/{id}/result`. The agent's call waits up to about 15 seconds and
  answers `done`, `failed`, `declined`, `timeout` or, when no viewer polled in the last 40 seconds,
  `no_viewer` with the page's `open_url`.
- Frame protocol of `/apps/view/{slug}` (`web/src/features/data-app-view/`): the app posts
  `agnes:ask` and `agnes:ready` to the page, the page posts `agnes:theme` and
  `agnes:command` (`{id, target, kind, parameters}`) to the app with the app's origin as target
  origin. When the app's pages are in a left-menu section, the page posts `agnes:menu
  {shown}` so the app can hide its own sidebar; the app posts `agnes:location {tab, title,
  period, company, params}` whenever it shows another page, and the page follows it (highlight, `?tab=`
  replaced, header, Ask context), accepting it only from the framed window and origin. `params`
  is the app's own plain address parameters for where the person is (a step such as `lens`, a
  company, a period): the page writes them into its own address with `replace` (no extra history
  entry, no frame reload), dropping the previous ones, so reload, Back and a shared link reopen the
  app there. On load, plain extra search parameters of `/apps/view/{slug}` are appended to the tab's
  path (the tab's own win); a link that changes them on an open page is sent as `agnes:navigate`
  or reloads the frame. Only lowercase keys up to 32 characters and values of letters, digits and
  ` ._:+-` up to 128 characters pass, at most five; Agnes's own keys (`tab`, `chat`, `settings`,
  `ops`, `ask`, `flag`) never reach the app. An app that leaves `params` out keeps the address's
  parameters on the same page; they never carry over to another page. An app
  whose `agnes:ready` carries `navigate: true` gets `agnes:navigate {tab, path}` when the person
  picks another page in Agnes and should show it with `history.replaceState` (Agnes already
  added the history entry) and answer with `agnes:location`; without an answer for that tab
  within 1.5 seconds, or for an app that doesn't opt in, Agnes reloads the frame at the page's
  path. The app answers `agnes:command-result` (`{id, ok, message, result}`); the page accepts it
  only from the framed window and origin, and reports a frame silent for 12 seconds as failed. A
  destructive target first shows an Allow / Decline bar; the app's own confirmation dialogs stay a
  human step.
- Surfaces: REST, `agnes app agent-info | agent-access | views | actions | ui`, and the MCP tools
  `data_app_agent_info`, `data_app_agent_access_set`, `data_app_agent_access_sync`,
  `data_app_views_list`, `data_app_view_read`, `data_app_action_call` and
  `data_app_ui_command`. Turning access on and syncing take a person: the web UI, their token, or
  their own chat or MCP connector (`require_person_or_their_agent_surface`), never an agent with
  its own narrowed scope; in a chat the set call always shows an approval card. Every read and call is audited without rows, parameters or answers. The Ask
  panel's chat profile (`data-app-ask`) may call actions and UI targets too, behind the usual approval card.

An app opens inside Agnes at `/apps/view/{slug}` (under the `agent_data_app_access` switch, like everything on this page), where an
Ask bar answers a question from a chat that reads the app through these views, and a person
can pin an app or a tab to the left menu.

### App-owned files

A hosted app can also store files - the images of a content app, an attached
PDF - through `PUT/GET/DELETE /api/data-apps/{slug}/files[/{path}]` (CLI
`agnes app files ls|put|rm`, MCP `data_app_files_list`/`data_app_file_put`/
`data_app_file_delete`). Bytes live in an S3-compatible bucket reached through
`src/object_store.py::S3ObjectStore`, at
`<prefix>data-apps/<app_id>/files/<path>`; metadata (`path`, `content_type`,
`size_bytes`, `sha256`, `uploaded_by`, timestamps) lives in the Postgres-only
`data_app_files` table (migration `0254_data_app_files_deployments`,
`src/repositories/data_app_files_pg.py`, no DuckDB sibling - A3 ratchet), keyed
`(app_id, path)`. Keys use the app's id, not its slug, so a reused slug never
inherits a deleted app's files.

**The bucket is the apps' own.** `data_apps.object_store.{bucket,prefix,
endpoint_url,region}` in `instance.yaml` (editable in `/admin/server-config`,
read on every call) and the key pair in the vault rows
`data_apps/object_store_access_key` and `data_apps/object_store_secret_key`
(`/api/admin/data-app-files-secrets`, `agnes admin data-app-files-secret`).
Nothing falls back to `artifacts.object_store` or `distribution.object_store`,
so the three can be provisioned, rotated and torn down independently, and none
needs a cloud provider's own service. `src/data_apps/files_store.py` caches the
built store and rebuilds it when the config or credentials differ from the ones
it was built with. With no bucket (or only half a key pair, an undecryptable
vault row, or no `boto3`) every route answers `503
data_app_files_unavailable` with a `reason` - never a 500. With neither key
stored the client uses the host's ambient S3 credentials.

**Untrusted input.** The path is validated, never normalised into validity
(`src/data_apps/files.py::normalize_path`): relative, at most 16 segments of
`[A-Za-z0-9._-]` not starting with a dot, so there is no `..`, no empty or
absolute path and no character that means anything to S3 or a filesystem. The
type must be on a closed list, the extension must belong to that type, and the
bytes must match it (magic bytes for the binary types, UTF-8 for the text ones,
a parse for JSON, an `<svg` root for SVG). HTML and JavaScript are not on the
list. The stored type is what is served; the request's header is only ever an
input to that decision.

**Writes** run the upload in a single order: validate, reserve the metadata row
under a per-app advisory lock that also enforces the count and byte quotas
(`files_quota_exceeded`), then write the object. A failed object write removes
the new row, or restores the previous one on an overwrite, so the table never
describes bytes the bucket does not hold. A delete removes the object first and
the row second: a failure in between leaves a row whose object is gone, which
serves 404 and can be deleted again. Authorization is the app-owned-tables
rule (owner, Admin, or the app's own `data-app:<slug>` service token; a viewer
principal is refused; a service token cannot delete).

**Serving** is the ingress proxy's job (`app/api/data_apps_proxy.py`):
`GET /apps/<slug>/_files/<path>` (or `/_files/<path>` on a subdomain) is
answered before the request would be forwarded to the container, after the
same sign-in, `can_view` and same-origin checks as the app itself, and without
waking or touching the container. The object is streamed through
`open_stream` a chunk per thread hop. Every response has `nosniff` and
`Content-Security-Policy: sandbox`; raster images are inline, everything else
is `Content-Disposition: attachment`; `ETag` is the stored SHA-256, so a
revalidation is answered `304` from the metadata row alone.

**Lifecycle.** Deleting an app (or a draft) deletes its objects and rows
best-effort; whatever the bucket refused stays as rows whose app no longer
exists, and the nightly `POST /api/data-apps/compact-tables` sweep removes
them (`orphan_files` in its answer). This is the opposite of app-owned tables,
which deliberately survive an app delete because other people may query them.

### Deployment history

Before this, only the current `deployed_sha` was known. Every deploy now writes
a row to the Postgres-only `data_app_deployments` table (migration
`0254_data_app_files_deployments`, `src/repositories/data_app_deployments_pg.py`, no
DuckDB sibling - A3 ratchet; routes answer the typed `501` on a DuckDB
instance): sha, mode (`prod`/`dev`), ref, trigger (`manual`, `rollback`,
`wake-redeploy`), who, start/finish, state (`deploying` -> `succeeded` |
`failed`, later `superseded`), a short error, a capped `deploy_check` summary
and the runner's log tail (64 KiB) fetched through the same `RunnerClient.logs`
call `GET /{slug}/logs` uses.

One code path records them. `run_recorded_deploy` (`app/api/data_apps.py`) wraps
the whole body of `POST /{slug}/deploy`, so a refusal (empty repo, a
`block`-mode deploy check, a runner failure) leaves a `failed` row;
`POST /{slug}/deployments/{id}/rollback` calls the same function with the old
sha, `trigger=rollback` and `rollback_of`, so it gets the same lease, deploy
check, tables apply and runner hand-off as a normal deploy. The wake path
records through `recorded_deployment` inside `_run_wake_fn`. Recording is
best-effort by construction: `_begin_deployment`/`_finish_deployment` swallow
and log any error, so a bookkeeping failure never fails or changes a deploy.
History is pruned to `data_apps.deployments_keep` (default 50, read on each
insert) in the same transaction as the insert, and removed with the app.

### Owner alerts

On a Postgres-backed instance with data apps on, the owner of a hosted app (and only the owner) is told about
production deploys and app errors. `_finish_deployment` (`app/api/data_apps.py`), the single writer of a deployment
result, calls `src/data_apps/alerts.py::emit_deploy_result`; every error-state write goes through
`alerts.mark_error`, which sets the state and emits `app_error` unless a recorded deployment already reports the
failure (a context variable set by `recorded_deployment` and `run_recorded_deploy`). `emit` never raises, re-reads
the owner and the active flag at send time, and records one `data_app_alert_events` row per event under a unique
dedupe key; a repeat of the same error reason, a failed wake or a repeat of the same deploy failure inside
`data_apps.alerts.cooldown_minutes` is stored as `suppressed`; a suppressed failed deploy still reaches the bell (while the bell is on for the app), every other
destination records `suppressed`. Destinations are per app: the bell, the owner's linked Telegram chat, Slack channels (posted with
`services/slack_bot/sender.py::post_channel_message_checked`, which returns Slack's answer) and signed webhooks.
A webhook is delivered by the `data-app-alert-deliver` job through the pinned-IP transport of
`app/chat/webhook_delivery.py` (https only, public addresses, re-validated before each send), with three attempts a
minute apart; its signing key and full address are sealed together with the vault key, and the table keeps only the host (`https://host/…`). Every delivery lands in `data_app_alert_deliveries`
(last 50 per app). A Slack channel or webhook belongs to the app's owner when it is added (an admin adding one for someone else records that owner; the audit entry names the admin) and is used only while that person is still the owner. On an ownership transfer the webhooks are switched off and the Telegram and Slack destinations are
cleared. The tables are Postgres-only.

### Secrets and runtime settings

A hosted app's secrets live in the one Fernet-encrypted `data_apps.secrets_enc`
blob. Its shape is a JSON object `{NAME: value}`; once a per-key route has
written it, a sibling `"@meta"` object (`{NAME: iso timestamp}`, never a valid
env name) records each key's `updated_at` without a new column.
`src/data_apps/secret_blob.py` is the only reader and writer, and
`_decrypt_secrets` strips the meta before the values reach `config.json`. The
whole-set `PUT /secrets` still writes the plain dict, so a key last written
that way reports `updated_at: null`. The per-key routes
(`app/api/data_apps_secrets.py`) read-modify-write under the per-slug op lease,
so two concurrent sets cannot lose each other; names are validated by
`src/data_apps/runtime_settings.py::check_var_name` (an env-var-name pattern,
`AGNES_*` refused), values capped at 8 KiB and the set at 64 names. Nothing
returns a value: the list route answers names and timestamps, and no MCP tool
sets one.

`PATCH /{slug}` carries the post-create settings, planned by
`_plan_runtime_settings` before any write. `idle_timeout_s` and `sleep_mode` are
read live by the reaper and the wake path; `stop_paused_after_s` (nullable,
Postgres-only, revision `0684`; null means `data_apps.stop_paused_after_s`,
default 14400) is read live by the reaper's last stage, which removes the
container of a `pause`-mode app asleep longer than that, so a paused app does
not hold its memory until the next host restart. The sleep is timed from
`asleep_since` (nullable, Postgres-only, revision `0685`), which `set_state`
writes when a row turns `sleeping` and clears when it leaves that state, so
editing a sleeping app does not restart it; a row without it, on DuckDB or
asleep since before the upgrade, falls back to `updated_at`; the wake path already redeploys an app
whose container is gone (`_REDEPLOY_ON_RESUME`); `criticality` (1 to 3, default 3, Postgres-only, revision `0509`) is read live by the autoscaling pass (`src/data_apps/autoscaling_run.py`, scheduled when the `data_app_autoscaling` switch is on) and decides how readily it grows the app; `files_cache_ttl_s` is read live by
the app's own `/_files/*` route (`src/data_apps/files.py::serving_headers`)
to set `Cache-Control` and is Postgres-only (A3, revision `0336`) like `size`
below, so a DuckDB app-state backend refuses the write typed `501` and a row
on that backend always serves files `private, no-cache`; `env` (stored as JSON in the
existing `env` column) and `size` are baked in by `build_container_spec`, so
the answer reports `redeploy_required` while the app is in a reachable state,
and the redeploy stays an explicit deploy. Nobody picks raw memory or CPU: an
app has a size class (`xsmall`, `small`, `medium`, `large`), a fixed ordered
table in `src/data_apps/sizes.py`, resolved by `sizes.resolve` as stored class,
else the legacy `mem_limit`/`cpu_limit` pair (reported as `custom`), else the
instance defaults `data_apps.default_mem_limit`/`default_cpus` read on every
call (1 GiB / 1 CPU, the `small` class, unless an admin changed them; reported
as the class they equal, or `custom`). Only an Admin sets
it, because it spends instance resources; the column `data_apps.size` is
Postgres-only (A3, revision `0193`), so on a DuckDB app-state backend the write
answers the typed `501` and every row reads as the default. The class sits next
to the single-VM reality: a class is one container's share of the host, so the
largest class is deliberately small next to a cloud data-app backend. `env` is
returned to the owner and Admins only (`_serialize(include_env=...)` is
default-deny), and the audit row records env key names and a digest, never
values. `tests/test_data_apps_surface_parity.py` holds the capability matrix
that keeps REST, CLI and MCP one-to-one for every `/api/data-apps` route.

---

## Render service

A general headless-browser render: an authenticated person or agent asks to
open a URL or one artifact version at up to three viewports and gets PNG
screenshots, console errors, uncaught exceptions, failed requests, the final
URL and whether the page was ready or timed out. Behind the rollout switch
`artifact_content_and_design_separation`. It helps detect defects; it does not
guarantee how a page looks.

**Surfaces.** `POST /api/render-jobs` (202, queued), `GET
/api/render-jobs/{id}`, `GET /api/render-jobs/{id}/screenshots/{idx}`; MCP
`artifact_render` (waits and returns the PNGs as image content; not
read-only, so it asks for approval where tools do); CLI `agnes render` (waits
and downloads them).

**Live data.** An artifact render's page carries a read-only data token bound
to the running job, answered with the caller's own authority (see
[`artifacts.md` → Live data in a render](artifacts.md#live-data)). After the
page loads, the driver polls `window.Agnes.settled()` (the page's own account
of itself, which author code can change) until every data request has
answered and every report component has drawn it, at a stable generation, or
until the job deadline minus `render.capture_reserve_seconds` per viewport
still to capture, rechecks the generation around each screenshot, and reports
`live_data` per viewport; the app summarises it (`app/render/live_data.py`) and
counts anything but `ready` or `not_applicable` as a finding. The job's
absolute deadline (`deadline_at`, set when it is claimed) travels through the
apps-runner to the driver, which caps every browser step by it; script
evaluations are bounded on the driver's side, so a page whose scripts never
answer still returns its screenshot. Each data call replays the credential that
asked for the render through the same decision normal sign-in takes
(`resolve_verified_claims`).

**Jobs.** Postgres only (`render_jobs`, `render_evidence`, revision
`0569_render_jobs`; repository `render_jobs_repo()`), no Redis. Statuses
`queued`, `running`, `done` (outcome `rendered` or `errors_found`), `failed`
(the render did not run: `timeout`, `browser_failed`, `browser_missing`,
`proxy_unreachable`, `runner_unavailable`, `queue_timeout`, `interrupted`, ...)
and `cancelled`. A failed render is never retried automatically; a render the
runner had no slot for (`render_runner_busy`) goes back to the queue, bounded by
the queue wait limit. The app process that accepted a job, or any process the
`render-sweep` job wakes, claims queued rows under a Postgres advisory lock up
to `render.max_concurrent` and runs each on a thread. Evidence is bound to the
target (URL, or artifact id + version number + `html_sha256`), the viewport
and the render config. `render-sweep` runs in whichever process runs the light
worker lane; it only touches Postgres and starts a dispatch, which calls the
apps-runner over `APPS_RUNNER_URL`, the address every app-role process already
has; where the sidecar is not reachable the claimed job fails with
`runner_unavailable` and nothing else happens.

**Isolation.** The apps-runner sidecar (`services/apps_runner/render_api.py`)
runs each job in three disposable objects, all from the sidecar's own image
(the Agnes image, which carries Chromium and Playwright, so nothing is built or
pulled at render time and an offline instance renders too): an
`internal: true` Docker network used by this job only; an egress proxy
container (`services.egress_proxy`) on that network and Docker's default
`bridge`; and the browser container on the job network alone, read-only root,
all capabilities dropped, `no-new-privileges`, memory, CPU, PID and tmpfs
limits from `render.browser_*`, no mounts and only `HOME`. Every navigation,
redirect and subresource goes through the proxy; nothing else has a route out.
All three are removed when the job returns; each also runs under `timeout -s
KILL`, so a crashed sidecar leaves no running browser or proxy behind. Once
the sidecar process has served a render, a reconciliation pass (at that first
render and every minute after, whatever the switch says) removes render
containers and networks no live job of the process owns once they are past a
one-minute grace period, and everything past five minutes; a sidecar that
never renders makes no Docker calls for it. The sidecar runs at most
`render.max_concurrent` renders at once.

**Egress.** A URL target gets the instance's sandbox egress policy, the one
agent sandboxes use: `chat.docker_egress_mode` `none` refuses URL renders,
`allowlist` allows `chat.docker_egress_allow_hosts`, `open` allows any host;
private ranges, loopback and cloud metadata are always refused, and the
request carries no Agnes credentials. People rendering through REST or the CLI
get the same policy. An artifact target is a separate, narrow reader
connection: the proxy allows only the reader host and only the port of the
reader origin (`artifacts.host`, which may resolve to a private address
on-prem), and the page opens with a render grant.

**Render grant.** `app/render/grants.py` mints one single-use token per
viewport for the job's artifact version (stored hashed in the coordination
backend, alive for the job timeout plus 30 s). The reader host redeems it on
`/p/{share_id}/v/{n}/embed?g=...` and checks again: the job is still running
for the same person and within its deadline, the artifact is not trashed, the
version is live with the same hash, the person's account is usable, and the
caller can read the artifact now: a person through their own reader level; an
agent or a shared session through its current authority (re-resolved from the
agent's scope or the session's live participants) intersected with the scope it
had when the job was queued, with no extra personal grant of the person behind
it required. Other restricted principals cannot request renders. The grant
confers exactly that read, in plain embed mode (no data token, no menu). Asset
URLs in the page carry a `render` binding that re-runs the same check and holds
only while the job runs. Access logs show `g` and `c` on embed URLs as
`{token}`; the browser redacts token-like query parameters in reported URLs and
error text.

**Retrieval.** Results are visible to the caller that asked only (same person
and same principal), checked on every read; an artifact render also re-checks
that the caller can still read the artifact. Evidence is deleted after
`render.retention_minutes` by the `render-sweep` job (every 5 minutes), which
also fails running jobs past their deadline and queued jobs that waited too
long.

**Switch off.** New jobs are refused with `404 render_disabled` and queued jobs
are cancelled (`cancelled_switch_off`). Running jobs finish normally: their
grants and asset bindings stay valid until the job's deadline. Finished results
stay readable to their caller until retention ends.

**Settings** (`instance.yaml`, read on every call): see
[`CONFIGURATION.md` → Render service](CONFIGURATION.md#render-service).

**Requirements.** Postgres app state and the apps-runner sidecar (compose
profile `apps`) with Docker socket access and Docker's default `bridge`
network. Without them a render fails with a clear `error` and nothing else is
affected. Logs
never contain the target URL, grant tokens or page content.

### Preview service

A system service that photographs artifact versions with no picture of their
own, so cards in the list and in Spaces and a public link's `og:image` show the
page instead of the generated text card (cover source `rendered`, see
[`artifacts.md` → Cover images](artifacts.md#cover-images-and-link-previews)).
It is not the render service above: nobody can call it, it returns nothing to
anyone, it takes no artifact id from outside, and its renders do not count in
`render.max_*`. It runs while the switch `artifact_static_previews` and the
setting `render.previews.enabled` are on, independent of
`artifact_content_and_design_separation`.

**Queue.** Postgres only (`artifact_previews`, one row per artifact version,
repository `artifact_previews_repo()`): statuses `queued`, `running`, `done`,
`skipped`, `failed`, `superseded`, `cancelled`, `deleted`; `reason` is
`new_version` or `backfill`, `outcome` why a row closed. A live publish (and a
head pin) adds a row right after the publish commits, never inside it, so a
failed write never fails the publish; a newer version supersedes a pending row
of an older one. The `render-sweep` job (every 5 minutes) adds head versions
that have no author or version picture and no row: versions finalised within
the last hour as `new_version`, older ones as `backfill`, at most
`render.previews.backfill_per_hour` an hour; new versions are always claimed
first. It also fails rows whose lease ran out three times.

**Worker.** One thread per Agnes process (`app/render/previews.py`) claims one
row at a time under an advisory lock and an expiring lease, and only while no
other row is running anywhere. Before rendering it re-checks the row: still the
head, no author or version picture, data mode `none` or `shared`, no MCP
fetches in the manifest, no active password, not trashed; otherwise the row
closes `skipped_*`. A result is used only when the page loaded (status below
400, ready, not timed out, no `401`/`403` sub-request) and the screenshot is not
near-uniform; any other result recycles the container and retries up to twice
more (30 s, then 2 min), then `failed`. A usable picture is scaled to 1200 px
wide and cut or padded at the bottom to a 1200x900 (4:3) JPEG and stored at `artifacts/{id}/v{n}/rendered-{lease}.jpg`, then one
transaction locks the artifact row and the lease, re-checks every condition and
records it; on any change the file is deleted and the row closes
`discarded_changed`. The row, the grant and the stored picture are bound to the
data authority read before the render (`data_generation`, `data_mode`,
`data_identity_user_id`, `public_snapshot_allowed`), and the row stores the
version's `queries_hash` and the tables its manifest reads, each with a hash of
its access rule (`access_policy_sql`, its update time, `enforcement_mode` and
`where_filters`); completion discards the picture when any of them moved. A `shared` artifact whose manifest reads a
table with a time-dependent access rule (one that compares with
`current_timestamp`), or a table that cannot be resolved, is never photographed
(`skipped_time_bound_data`), checked again in the completion transaction; such a
row is not queued again until a new version is published. Pictures of rows that
are `done` count as referenced for the object-store reconcile and the deletion
outbox. A completed picture retires the artifact's older rendered
pictures. When apps-runner is unreachable, rows go back to the queue without
spending a try and the worker waits a minute.

**Preview grant.** The page opens at `/p/{share_id}/v/{n}/embed?g=pv....` with
an identity-less grant (`app/render/grants.py`): single use, bound to the
artifact, share id, version number, the version's `html_sha256` and the row's
lease, alive for `render.previews.timeout_seconds` plus 30 s, and carrying no
user. For `shared` data the page gets a read-only data token with a `preview`
binding that reads the stored snapshot only (no refresh, no write, no other
artifact) and holds only while the lease does; `viewer` data is never opened.
Page assets carry the same binding.

**Container.** `services/apps_runner/preview_api.py` keeps one long-lived
preview container per apps-runner (`POST /previews/shot`, `POST
/previews/recycle`, `GET /previews/status`, all behind the runner token): its
own `internal: true` network, a long-lived egress proxy allowing only the reader
host and port, and a browser container with the render containers' limits
(`render.browser_*`, read-only root, capabilities dropped, `no-new-privileges`,
tmpfs, `init` so killed browsers are reaped) whose main process only sleeps.
Each shot runs the render driver as a new process (`docker exec`, under
`timeout -s KILL`), so every render gets a new browser at 1024x768, the 4:3 shape of a card, in the
light scheme. The runner throws the container, proxy and network away after any
problem (error, timeout, crash, a status of 400 or more, no screenshot), after
`render.previews.recycle_after_renders` shots or
`render.previews.recycle_after_minutes`, or when the reader host or limits
change; Agnes asks for a recycle after a problem only it sees (blank, auth
error). A new one starts on the next shot. A reconcile pass at start and every
minute removes preview containers and networks that are not the current one.

**Deletion.** Setting a password (or making a link with a stored password
public), any change of the data mode, backing account, `remote_allowed` or
public snapshot, deleting the version, or purging the artifact cancels its pending
rows and marks every rendered picture `deleted` in the transaction that saves
the change; the files go through the deletion outbox and are deleted right
after the commit. Trash and narrowed sharing only hide the picture through the
per-view check.

**Observability.** One `artifact_preview` log line per row (artifact, version,
reason, try, queue wait, render time, outcome or skip reason, bytes, container
generation), and the metrics `agnes_artifact_preview_queue_depth`,
`agnes_artifact_preview_oldest_queued_age_seconds`,
`agnes_artifact_preview_render_seconds`,
`agnes_artifact_preview_outcomes_total` and
`agnes_artifact_preview_recycles_total` (no artifact ids as labels).

#### App screenshots

The same preview container also takes the card picture of a hosted data app
(cover source `rendered` on `GET /api/data-apps`), while the kill switch
`data_app_screenshots`, `render.previews.enabled` and `data_apps.enabled` are
on (`app_screenshot_grants.screenshots_enabled()`, read before every claim and
again at store time). It does not need `artifact_static_previews`.

**Queue.** Postgres only (`data_app_screenshots`, one row per app and
deployment, repository `data_app_screenshots_repo()`). `_finish_deployment`
adds a row when a `prod` deployment is recorded `succeeded` and its trigger is
not `wake-redeploy` (a wake records its own deployment of the same code);
resizes record no deployment and add nothing. A newer row supersedes the app's
pending one. Every row has a deadline 15 minutes after it was queued. The
`render-sweep` job also queues running, eligible apps with no row waiting or
running, no stored picture of the same `deployed_sha` and fewer than
three tries already spent on that `deployed_sha`, within
`render.previews.backfill_per_hour`; it takes the current succeeded `prod`
deployment whatever its trigger, so an app that only ever woke up still gets a
first picture. The deployment hook and the current deployment queued after a
superseded row skip a deployment whose trigger is `wake-redeploy`.
A try is counted only when the browser is about to open the app (after the
claim, under the lease), so a row claimed and then superseded or cancelled
spends nothing. Each row stores the `deployed_sha` it was queued for; the queue,
the claim, the opening and each retry add up the tries of the app's rows of that
sha that hold no stored picture, so one deployed code opens the app at most three
times without a stored picture, across wakes, redeploys and pruned deployment
history. Eligible means hosted, not trashed, not a
draft, deployed, data identity `owner` or a Service account (never `viewer`),
no uploaded `_cover.*` file, and an instance with `data_apps.subdomain_base`;
it is checked when a row is queued, when it is claimed and in the store
transaction. Claims share the advisory lock of `artifact_previews` and wait
while a row of either table holds a lease, so one browser job runs at a time.
The two workers take turns (`app/render/browser_turn.py`): after each finished
job, a worker whose other queue has a row due hands the browser over, wakes the
other worker and stops claiming until that one hands it back (at most 30 s).
After each run the worker sets one timer for the next row that falls due (a
retry, a not-ready wait or a runner backoff), and a wake-up that arrives while
it is finishing starts another run.

**Worker.** `app/render/app_screenshots.py`, a daemon thread per process like
the artifact worker. A row whose deployment is no longer current closes
`superseded` and queues the current one (same trigger rule); an app still `deploying`, `starting`
or `reloading` goes back to the queue without spending a try; a sleeping,
stopped or failed app closes without being woken. Otherwise it mints a
job-bound grant (`app/render/app_screenshot_grants.py`, token prefix `as.`,
kept in coordination KV and bound to the app, host, deployment, lease and the
app's data authority) and sends it to the runner as the browser's own
`__Host-agnes_app_shot` cookie for `https://<slug>.<subdomain_base>/`, with an
egress plan of exactly that host and port (`plan_for_app`) and
`ready_marker: true` (the driver waits for `window.__agnesReady === true` or
`<meta name="agnes-ready">` in the top document, else for network idle). The
grant is revoked when the job ends. A runner that does not echo
`accepted.cookies` (one older than the server) or refuses the new fields sends
the row back without spending a try, as do a busy browser, a refused payload
and a runner that could not be reached at all; a runner connection that fails
after the request was sent spends the try (`runner_lost`), because the app may
have been opened. A usable picture (same checks as above, except that a `4xx` on a request
never fails it, and, unless the first screen set the ready marker, no request to
the app's own host answered with a `5xx`; the driver reports that as
`own_host_server_error`, apart from its capped list of failed requests) is
normalised to the same 1200x900 JPEG and stored in the artifacts object store
(the one artifact pictures use) at `data-app-screenshots/{app_id}/{deployment}-{lease}.jpg`,
outside the `artifacts/` and `design-systems/` prefixes the artifact GC sweeps
(a picture stored earlier in the data-app files store is still read from there,
and deleting or replacing a picture removes it from both stores), only when the
main document answered 2xx; one transaction then takes the app's advisory lock,
a share lock on the app's row (so an owner, identity, trash or deployed-sha
change either commits first and is seen, or waits for the store) and the row
lock, re-checks the switch, eligibility, the current deployment and the data
authority (identity, owner, Service account, deployed sha), and records it; any
change deletes the file and closes the row. Up to three tries per deployment
(30 s, then 2 min); a failure never replaces a stored picture. One
`data_app.screenshot` audit row (system actor) per row that reaches an end
state, including a passed deadline, an expired last lease, a superseded row and
a switch-off cancellation. The `render-sweep` also deletes files under `data-app-screenshots/` that no
stored picture refers to and that are older than an hour (a failed delete, a
crash between upload and commit, a deleted app). It examines 200 files per run,
resuming after the last file of the previous run (a cursor in coordination KV,
starting over at the end), and deletes a file only while holding the app's
advisory lock, after re-checking that no picture refers to it and that the app
has no capture running.

**Proxy.** The app proxy accepts the cookie only on the app's own subdomain and
only as a screenshot request (a value that is not shaped like a grant is
ignored, so an app cannot lock visitors out by setting the cookie itself); it
allows `GET`, `HEAD` and `POST` (`405` otherwise), waits at most
`render.previews.timeout_seconds` for the app to answer, never falls back to
another credential, never
wakes, resumes or restarts the app (`503 app_not_running`), writes no
`data_app.access` row (also not for a session cookie sent along) and no idle touch, forwards a neutral viewer assertion
(subject `agnes:screenshot`, no email, name or groups) and drops any
`Set-Cookie` the app sends for a `__Host-agnes_*` name. A WebSocket opened with
the grant closes when it is revoked or stops holding.

**Serving.** `GET /api/data-apps/{slug}/screenshot` serves the picture to
anyone who may open the app, `private, no-cache` with an `ETag`, only while
the switch is on, the app has no uploaded cover, is eligible, still runs the
`deployed_sha` the picture was taken of (a wake keeps it; a deploy records the
full commit id its target resolves to) and still has the
data identity, owner and Service account it had when the picture was taken.
`cover_url` prefers an uploaded cover, then the picture, then nothing, and
`cover_source` says which (`author`, `rendered` or `null`). Deleting an app
removes its pictures; a replaced picture's file is deleted after the commit.

---

## Background Jobs

A durable job queue (the `jobs` table, present on both backends —
`src/repositories/jobs.py` / `jobs_pg.py`, routed through the
`jobs_repo()` factory) backs a worker runtime for the heaviest,
most contention-prone recurring work; the rest of the Services table
above stays on direct synchronous HTTP calls from the scheduler.

**Schema** (migration v94 / Alembic `0041_jobs_v94`): `id`, `kind`,
`payload_json`, `status` (`queued`/`running`/`done`/`failed`), `priority`,
`run_after`, `attempts`/`max_attempts`, `lease_expires_at`/`leased_by`/
`lease_token`, `idempotency_key`, `error`, plus `created_at`/`started_at`/
`finished_at`. `idempotency_key` dedup is enforced in
`JobsRepository.enqueue()` via an in-process lock on DuckDB (which has no
partial-index support) and via a partial unique index + `ON CONFLICT` on
Postgres — same dedup behavior, different mechanism per backend.

**Worker loop** (`app/worker/runtime.py`, started from `app/main.py`'s
lifespan when the process's `AGNES_ROLE` includes the worker plane): up to
four lanes share one asyncio loop — heavy (concurrency 1), light
(concurrency **configurable**, default 2 — `worker.light_concurrency`, clamped
to `[1, 16]`, read each time a light job is claimed), agent (concurrency 4, the long `agent_response` turns, kept
apart so a 30-minute agent turn never holds up scheduled maintenance), and extraction (concurrency **configurable**, default 1 —
`extraction.concurrency` / `AGNES_EXTRACTION_CONCURRENCY`, clamped to
`[1, 8]`, resolved once at worker start; spec §7.5 — see below and
`docs/DEPLOYMENT.md#multi-process`). Light and extraction are the two lanes
whose slot counts are not hardcoded. Extraction's is parallelism ACROSS connections
(the per-connection idempotency key still caps one in-flight job per
connection), not sharding within one. A Confluence Space import
(`knowledge-import-run`) and the artifact imports it hands over
(`artifacts-import`) both run on the light lane, so the Space import holds one
light slot and its artifacts are imported in the others.
Each lane slot repeats `claim_next()` (highest `priority` first, then the
oldest `created_at`; the levels are named in `src/job_priority.py`: 20 for an
artifact's security check, which a reader is waiting for; 15 when a person or a
live chat waits now (`artifacts-filtered-run`,
`artifacts-import-finalize`, `agent-job-deliveries` woken by a finished
background run, `workflow-phone-call-result`, `voice-call-post`); 10 when a person
started a run that may be long (`artifacts-refresh`, `artifacts-import`,
`workflow-run` started, resumed or cancelled by a person, SharePoint permission
path refreshes, memory check requests); 0 for everything else, scheduled sweeps
included; -1 for background work (`client-session-projection`, continuations);
-2 for the `client-session-reprojection` backfill, below live projections. An
enqueue deduped onto a queued job with a lower priority raises that job to the
caller's priority, never lowers it. Priority orders the queue and never
preempts, so a job at 15 with nothing at 15 or 20 queued ahead of it waits at
most for the first running job to finish; a level-0 job is starved only while higher levels alone fill the lane) → runs the kind's
handler on the worker's own thread pool (`agnes-worker-*` threads, one per
slot, never the event loop's default executor that lease renewal and health
probes share) while a heartbeat extends the lease →
`complete()`/`fail()`. A fresh-per-claim `lease_token` (not just
`worker_id`) guards every call so a stale slot can't clobber a fresh
claim of the same job by another slot in the same process. A separate
sweep task reclaims exhausted/expired leases (`reap_exhausted()`), and
shutdown drains in-flight jobs within a bound instead of hard-killing
them.

**Which lanes a process spawns** is controlled by `AGNES_WORKER_LANES`
(`app/worker/runtime.py::selected_lanes()`) — comma-separated lane names,
unset defaulting to heavy+light+agent+ingest (the extraction lane is opt-in; see
below). The `ingest` lane (8 slots) runs no jobs: it drains the telemetry inbox
(`otlp_inbox`) with its own capacity, so session telemetry processing never
queues behind the light lane (`app/worker/otlp_inbox_drain.py`). A process that lists lanes explicitly and omits `agent` never runs
`agent_response` jobs. A process that runs `light` also spawns the implicit `workflow` lane, which runs only
`workflow-run` jobs with `workflows.run_slots` slots (default 2, read on every poll); it is not an
`AGNES_WORKER_LANES` token, the same way `interactive` comes with `extraction`. A process that runs `light` also
spawns the implicit `person` lane (2 slots), which runs only `artifacts-filtered-run`, so a reader's filtered run
never waits behind a long light-lane job such as `knowledge-packaging` or `artifacts-index`. Mirrors `AGNES_ROLE`'s
env-var convention, including failing loudly on an unknown token.

**Kinds registry** (`app/worker/kinds.py::register_all_kinds()`,
`app/worker/registry.py`): `data-refresh` and
`jira-refresh` (heavy lane), `marketplaces-sync`, `session-collector`,
and `corporate-memory-improve` (light lane), among others. Each handler is a thin adapter over
the function already backing the equivalent HTTP endpoint — no logic is
duplicated between the queued and HTTP-triggered call sites.

**Extraction lane** (spec §7.5 "Extraction inside Agnes" / §16
step 7 of `docs/superpowers/specs/2026-08-27-fact-graph-over-collections-
design.md`): a lane of its own, not sharing heavy, because a corpus
re-extraction sitting in heavy's concurrency-1 slot would block every
table sync for its whole duration. Its one kind, `corpus-extraction`, is a
thin delegate to `connectors.sharepoint.crawler.run_builtin_crawl`, the
built-in pipeline (owner decision 2026-08-31 — one pipeline, no dual
modes; the former external-producer subprocess and its
`extraction.producer.*` config were removed with that decision). It
crawls, converts, anonymizes where a scope asks for it, and ingests
through the same internal path a wizard upload takes, all in-process. A
`sharepoint` connection's credentials are resolved the same way the admin
UI does (`connectors.sharepoint.settings.resolve_sharepoint_settings`,
vault-first then the server's `SHAREPOINT_CERT_PRIVATE_KEY` env var) and
never reach a command line, because there is none. The run is bounded by
`extraction.timeout_s` — checked between files and between delta pages,
and on expiry the crawl persists its resumable state and fails the job
with `interrupted_reason: "timeout"`. An exhausted 429 budget stops a run
the same way, as `interrupted_reason: "throttled"`. So does an admin
cooperative stop (`POST .../extraction/stop`,
`connectors.sharepoint.crawler.request_stop`) — a signal written to the
connection row's own `config.extraction.stop_requested_at`, which works on
both app-state backends, and polled by the crawl at the SAME two points the
timeout already checks (unconditionally between delta pages, every 10
completed items between files), recording `interrupted_reason: "stopped"`.
A stale flag left over from a previous run is cleared at the START of the
next one — by comparing the job the flag names (`stop_job_id`) against the
job that is triggering, so a stop can never reach forward past the run it was
meant for, and one aimed at a trigger that was merely still queued is never
mistaken for stale. A separate, monotonic per-connection **run generation**
(claimed atomically by every trigger, re-checked by the inline crawl, the
shard planner and every shard child before their own side effects) is what
stops a handler that outlived its own force-cancelled job: unlike the stop
flag, which a legitimate retrigger deliberately clears, a generation cannot
be cleared out from under a zombie.
Those three reasons, and only those three, mean the persisted state
describes exactly what was ingested, so a reader may promise that the next
run resumes. The live checkpoint also carries an `activity` block (current
in-flight path, last 5 completed items) so a running crawl is no longer a
black box between checkpoints. Off by default (`sharepoint.enabled` — a registered switch,
`AGNES_SHAREPOINT_ENABLED`) and additive: an instance that never sets
`sharepoint.enabled`/`AGNES_WORKER_LANES` is unaffected. The converter
backends ship as the `extraction` optional extra; the admin trigger
refuses with `409 extraction_dependencies_missing` when it is absent.

Deployment: the `worker` Dockerfile build target (the plain app image —
`docker build .` with no `--target` still produces the ordinary `app`
image; build it with `--build-arg EXTRA_EXTRAS=,extraction` so the lane
has its converters) and the `extraction-worker` compose
service (`docker-compose.yml`, profile-gated, `AGNES_WORKER_LANES
=extraction`) let a deployment run extraction in its own process/container
instead of adding it to the main `app` service's lanes. That service sets
`AGNES_ROLE=worker`, which is a role split — running it makes the
deployment multi-process, requiring Postgres app-state, explicit
`JWT_SECRET_KEY`/`SESSION_SECRET`, and `coordination.backend: redis` (same
as any other role-split process; see
[`DEPLOYMENT.md#multi-process`](DEPLOYMENT.md#multi-process)). Flipping
`sharepoint.enabled` and starting the profile is not sufficient on its
own — `app/startup_guards.py::validate_deployment` refuses to boot
otherwise. The web stays one process in this shape: the proxy sends no
request to the `extraction-worker` container.

**Cross-process rebuild lease** (extraction worker lane and role-split profile): `SyncOrchestrator`'s `_rebuild_lock` is
an in-process `threading.Lock` — invisible across processes. In a
role-split topology (a dedicated `api` process handling
`/api/sync/trigger` + the Jira webhook, and a separate `worker` process
running enqueued jobs) both can independently reach `rebuild()`/
`rebuild_source()`'s critical section and race on `analytics.duckdb`.
`src/db_pg.py::rebuild_lease()` wraps that section in a Postgres
advisory lock (no-op on the DuckDB backend, already single-process by
the startup guard) so the two processes serialize instead of racing.

**REST/CLI/MCP**: `app/api/jobs.py` (`POST /api/jobs`,
`GET /api/jobs/{id}`, `GET /api/jobs`), `agnes admin jobs
enqueue|show|list`, and the `admin_job_enqueue`/`admin_job_get`/
`admin_jobs_list` MCP tools — all gated by `require_admin` (the
scheduler's shared-secret bearer resolves to a synthetic admin user, so
no special-casing is needed).

Which scheduler rows moved to the queue vs. stayed synchronous HTTP, and
why: [`jobs-classification.md`](jobs-classification.md).

---

### Brain Score

A confirmed Brain Score run enqueues the chat-bound job `brain-score-run` (`app/worker/kinds_brain_score.py`), which asks every planned question as every persona through `run_one_shot(..., scoring=...)` on the chat loop, up to `brain_score.parallel_attempts` attempts at once across questions and personas (each worker claims the next pending slot in plan order; the runner's chat concurrency cap is the setting's ceiling, 25, so admission reads no setting, and an attempt refused for sandbox or concurrency capacity goes back to the queue and is asked again after a pause, up to three times), reserving each attempt's estimated cost against the run budget and charging the attempt its answer, judge and diagnosis calls, revalidating the initiator's authority before every attempt, and grading, drift-checking and diagnosing in the job's own threads (`src/brain_score/runner.py`); a reclaimed job releases every ungraded attempt the lost worker held and runs it again. An answer has two copies, the attempt row (`brain_score_attempts`) and the runner's archived chat session, and both follow the instance's chat retention: purging a session also clears the answer, tools, drift and diagnosis of its attempts, keeping grades, points and cost; a failed attempt keeps the chat engine's error message, or only the exception's type, in `error_message` next to its code, and purging its session clears it; an attempt whose reservation is refused while other answers hold reservations goes back to the queue and is tried again once they settle; removing a set removes its expectations, their history and its attempts through the foreign keys.

## Coordination Backend

`app/coordination/` provides a `CoordinationBackend` abstraction (`base.py`)
with two implementations — `MemoryCoordinationBackend` (in-process dict +
lock, the default and what a one-process instance runs) and `RedisCoordinationBackend` (redis-py, only for the extraction worker lane and the role-split profile — see [Runtime shape](#runtime-shape)) — selected by
`app.coordination.factory.coordination()`, a process-wide singleton keyed
off `coordination.backend` (`instance.yaml`) / `AGNES_COORDINATION_BACKEND`
(env) and `redis.url` / `AGNES_REDIS_URL`. The interface is four primitive
groups: TTL key/value (`kv_set`/`kv_get`/`kv_delete`, the latter an atomic
get-and-delete for single-use tokens), counters (`incr`, TTL applied only
on first increment — window semantics are the caller's), leases
(`lease_acquire`/`lease_renew`/`lease_release`, exclusive per name/holder),
and pub/sub (`publish`/`subscribe`). Both implementations are exercised
against the same contract suite (`tests/test_coordination_contract.py`) so
a consumer written against the ABC behaves identically regardless of
backend. `app/coordination/leases.py::run_with_lease` layers an
acquire-or-wait-then-renew-then-release loop on top of the raw lease
primitives for long-running singleton consumers (Slack Socket Mode,
Telegram long-poll, the paused-sandbox sweep).

`coordination.backend=redis` is itself one of the three conditions
`app/startup_guards.py::is_multi_process()` checks — configuring it
declares multi-process intent even ahead of an actual role split, and the
same guard module then requires it (alongside `DATABASE_URL` and explicit
secrets) for any topology that is role-split or runs
`UVICORN_WORKERS > 1`.

The People search keeps its account, directory and job-description loads for up to 30 seconds per process (`src/people/snapshot.py`). Every committed write to those tables bumps the counter `people:snapshot:gen` through `incr`, and each search reads it once and drops a snapshot built under another value, so with `redis` an edit made in one process is visible to the next search in every other process; the 30 seconds cover writers outside the app processes. The read waits at most 0.25 seconds; when the backend does not answer, searches skip it for 30 seconds and serve the snapshot by its 30-second lifetime instead of blocking.

Consumers riding this abstraction: chat WS auth tickets, leader leases,
shared rate limits/chat quotas, cache-invalidation pub/sub, operational
auth codes, and `.env_overlay` token reload — enumerated with their key
prefixes and TTLs in [`DEPLOYMENT.md`](DEPLOYMENT.md) → *Multi-process →
Coordination backend*, which also states the disposability invariant this
design is built around: a single non-HA Redis is the supported shape, and
every consumer recovers cleanly from a `FLUSHALL`.

---

## Security

### Query Sandbox (`app/api/query.py`)

The `/api/query` endpoint enforces a strict SQL allowlist:

- Only `SELECT` and `WITH` queries accepted.
- Blocklist of ~30 keywords/functions: `DROP`, `DELETE`, `INSERT`, `UPDATE`, `ALTER`,
  `CREATE`, `ATTACH`, `DETACH`, `LOAD`, `INSTALL`, `COPY`, `PRAGMA`, file functions
  (`read_parquet`, `read_csv`, `glob`, etc.), URL schemes (`s3://`, `gcs://`, `http://`),
  and multi-statement separator (`;`).
- Function calls are also refused by name on DuckDB's own parse tree
  (`json_serialize_sql`), so spacing, quoting or case cannot hide one: file readers and
  listers (`glob`, `read_*`, `parquet_*`, `sniff_csv`, `*_scan`), engine introspection
  (`duckdb_*`, `pragma_*`, `which_secret`), attach/scan functions of the database
  extensions, and SQL passed as a string (`query`, `json_execute_serialized_sql`). A
  statement DuckDB will not serialize falls back to a text scan that tolerates any
  separator between the name and its parenthesis. The hybrid engine runs the same check.
- Table-level RBAC: forbidden views are detected by word-boundary regex match against
  the SQL text. Query is rejected if user lacks access to any referenced table.
- Analytics DB opened in `read_only=True` mode per request.

### Admin script runner (`app/api/scripts.py`): not a sandbox

Deployed and ad-hoc Python scripts run as a subprocess of the API, as the same uid, with
no container, namespace or seccomp isolation. The only control is `require_admin` on
every `/api/scripts*` route.

- Scripts are checked against a source denylist (`subprocess`, `socket`, `os`, `open(`,
  `exec(`, `__import__` and others). It is defense in depth only and bypassable by design:
  any installed package stays importable, and `import duckdb` alone gives file and network
  access.
- A script can therefore read what the API process can: its environment through
  `/proc/<ppid>/environ` (the whole `.env`, including `JWT_SECRET_KEY` and
  `AGNES_VAULT_KEY`), and the secret files under `DATA_DIR/state`. An Admin credential,
  whether a browser session, an admin PAT or `SCHEDULER_API_TOKEN`, is equivalent to
  control of the server.
- This is an accepted risk, not an oversight: the 2026 internal penetration test
  (AGN-002, TEAG-139) recommended real isolation, and it was declined on 2026-09-24
  because an admin is a trusted operator. What changed instead is that no non-admin path
  mints a credential that reaches it.
- Scripts run with a timeout (`SCRIPT_TIMEOUT`, default 300 s) and capped output
  (`SCRIPT_MAX_OUTPUT`, default 64 KB). A scheduled run stores only its outcome (`success` or
  `failure`) and when it ran, never its output.

### Identifier Validation (`src/orchestrator.py`, `src/db.py`)

All dynamic SQL identifiers (source names, table names, extension aliases) are validated
against `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$` before interpolation. Invalid identifiers are
skipped with a log warning, never executed.

### Authentication Layers

| Layer | Mechanism |
|-------|-----------|
| Web UI / API | JWT Bearer token or `access_token` cookie |
| Google OAuth | Authlib OIDC + domain allowlist |
| Email magic link | `secrets.token_urlsafe(32)` stored in `users.setup_token`, 1-hour expiry |
| Jira webhook | HMAC-SHA256 signature verification |
| Inter-service (scheduler) | `SCHEDULER_API_TOKEN` env var or auto-fetched JWT |

---

## Configuration

```
config/instance.yaml             (instance-specific, not committed)
    │ loaded by config/loader.py
    │ ${ENV_VAR} references resolved from .env
    ▼
app/instance_config.py           (exposes get_data_source_type(), get_allowed_domains(), get_value())
    ▼
FastAPI dependency injection     (passed to API routers as needed)
```

Table configuration lives in `table_registry` inside `system.duckdb`, not in static files.
Use `POST /api/admin/register-table` or the web UI admin panel to register tables.

Required env vars: `DATA_DIR`, `JWT_SECRET_KEY`. Source-specific vars (`KEBOOLA_STORAGE_TOKEN`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `SMTP_HOST`, etc.) are
optional and gate the relevant connectors/providers.

---

## Data Filesystem Layout

```
/data/
├── state/
│   └── system.duckdb          user registry, sync state, table_registry, audit log
├── analytics/
│   └── server.duckdb          master analytics DB (views over all extracts)
└── extracts/
    ├── keboola/
    │   ├── extract.duckdb     _meta + views
    │   └── data/*.parquet
    ├── bigquery/
    │   └── extract.duckdb     _meta + _remote_attach + remote views
    └── jira/
        ├── extract.duckdb     _meta + views
        └── data/*.parquet
```

---

## Unstructured-document extraction: engine vs. connector

The document pipeline (crawl → convert → anonymize → ingest → facts) is
built in-process, and SharePoint is its first — currently only — file
source. The seams between what is SOURCE-AGNOSTIC and what is
SharePoint's are deliberate, and they are the map for the next file
connector (OneDrive, S3, GCS, …). Today's packaging does not fully match
those seams — the converter now lives under `src/ingest/` and is shared with
Collections uploads, but the facts-extraction stage still sits under
`connectors/sharepoint/` for historical reasons — so this section records
which is which, before a second connector makes the distinction
load-bearing.

**Engine (source-agnostic — a new file connector reuses ALL of this):**

| Concern | Where | Contract |
|---|---|---|
| Convert to markdown | `src/ingest/convert.py`, `pdf_structure.py`, `scan_ocr.py` | bytes + filename → markdown; knows nothing about the source. Office formats of a Collections upload go through the same call (`src/ingest/text_extract.py`); an uploaded PDF is read there by Docling or pypdf, and one with no text layer reaches `scan_ocr.transcribe_upload_scan` from `src/ingest/runner.py` when scan OCR is on (`extraction.scan_ocr.enabled`, by default where a model credential exists) |
| Document to text and vectors | `src/ingest/document.py` | `SourceDocument` (text or a file, plus its type) → `extract_document` → `ExtractResult`, and `embed_chunks` → one vector per chunk, in slices with a hook run before each; knows no source and no collection, so an adapter that has a document from anywhere (a Markdown or HTML page, an Office file) calls these and stores the result itself. `src/ingest/runner.py` calls the same pieces for a collection file |
| Anonymize | `src/anonymization*.py` | markdown → redacted markdown, fail-closed; per-scope flag decided by the caller |
| Ingest | `POST /api/collections/{id}/files` internals, `corpus_files` repos | collection + stable_id + markdown; source-neutral idempotence |
| Facts extraction | `connectors/sharepoint/facts_extraction.py`, `facts_prompt.py` | reads ingested markdown from collections; no source types anywhere |
| Run observability | `extraction_runs` (PG), `app/api/admin_extraction.py` | keyed by `connection_id` only — any connector's runs land here |
| Cooperative stop | `config.extraction.stop_requested_at`/`stop_job_id` on `source_connections` | generic column, generic endpoint mechanics |
| Run ownership | `config.extraction.run_generation` on `source_connections` | generic **storage** (any connector's row already has the column, no schema work), but only the SharePoint crawl claims and checks it today — another connector inherits the counter, not the protection, until its own trigger claims a generation and its own checkpoints re-check it |
| Configuration | instance-wide `extraction.*` (timeouts, concurrency, LLM stages) | not namespaced per source |
| Cost accounting | stage-keyed `usage` (`ner`/`ocr`/`facts`), `src/llm_pricing.py` | per run, source-blind |
| UI | the data-sources card's Run / Run history / activity / preview panels | render the generic endpoints above |

**Connector (SharePoint-specific — a new source writes its own):**

- `graph_client.py` — transport, auth, throttling detection.
- `crawler.py`'s enumeration half — Graph delta, deltaLink/cTag resume,
  scope walking, zone routing inputs.
- `acl_sync.py`, `subscriptions.py`, `settings.py` — ACL mirroring,
  webhook lifecycle, tenant settings.
- The connect wizard (tenant, certificate, scope picking) — connector
  UX is inherently per-source, exactly like Keboola's or Databricks's.

**What a second file connector costs.** OneDrive: nearly nothing — it IS
Microsoft Graph drives (same delta API; scopes select users/groups
instead of sites). S3/GCS: a new enumerator (LIST + ETag in the cTag
role, no ACLs or webhooks in v1) and nothing else — convert onward is
untouched.

**The refactor that waits for the second connector.** When one arrives,
extract in this order — not before (an interface designed against one
implementation gets the seams wrong):

1. Move the engine modules above out of `connectors/sharepoint/` into
   `src/extraction/` (mechanical; imports only).
2. Lift `crawler.py`'s orchestration (bounded thread pool, run recorder,
   stop checks, activity tracking, AIMD governor) over a small
   `FileSource` interface: `enumerate/delta`, `download`, `stable_id`,
   `path` — the four things the SharePoint crawler actually consumes
   from Graph.
3. Re-home the generic endpoints under `/api/admin/extraction/*`,
   keeping the `/api/admin/sharepoint/*` paths as aliases.

Until then, the one rule that keeps the door open: **new
extraction-engine work must not take a SharePoint dependency** — no
Graph types in convert/facts/run-recording signatures, no
`sharepoint.`-namespaced config for engine concerns, and run state stays
keyed on `connection_id` alone.

## Extending the Platform

### New Data Source

1. Create `connectors/<name>/extractor.py`.
2. Write `extract.duckdb` with `_meta` table and views/tables.
3. Add `data/*.parquet` for local sources.
4. Add `_remote_attach` row if views reference an external DuckDB extension.
5. `SyncOrchestrator` picks it up automatically on next `rebuild()`.

### New Auth Provider

1. Add `app/auth/providers/<name>.py` exporting a FastAPI `APIRouter`.
2. Register the router in `app/main.py`.
3. All providers must issue a JWT and set the `access_token` cookie on success.

### New Web Page

Every page is React: see [`frontend-spa.md`](frontend-spa.md) and the pattern
catalogue [`web/src/patterns/README.md`](../web/src/patterns/README.md). There
is no Jinja page to add or extend (decision D66).
