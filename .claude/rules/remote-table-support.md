---
paths: ["src/remote_attach*.py", "src/sync_state_key.py", "src/remote_engines.py", "src/orchestrator.py", "src/remote_extension_prewarm.py", "src/repositories/table_registry*.py", "connectors/*/extract_init.py", "connectors/bigquery/extractor.py", "src/db.py", "src/orchestrator_security.py", "src/ducklake_session.py", "connectors/*/attach.py", "connectors/*/remote_attach.py", "connectors/keboola/extractor.py", "src/repositories/sync_state_pg.py", "app/api/sync.py", "src/scheduler.py"]
---

# Remote table support (`_remote_attach`)

Extractors with `query_mode='remote'` tables include a `_remote_attach` table in `extract.duckdb` (`alias`, `extension`, `url`, `token_env`) so the orchestrator can re-ATTACH the external DuckDB extension at query time — installing/loading the extension, fetching the token (via `token_env` lookup, or an extension-specific auth path when `token_env=''`, e.g. BigQuery's GCE metadata server), creating a session-scoped SECRET when required, and ATTACHing the source so views like `kbc."bucket"."table"` resolve. The mechanism is generic — any connector can plug in.

**`table_registry` decides which source may replay it, not the file**
(`src/remote_attach_gate.py`). The extract directory is derived state and
outlives its registrations: unregistering every table of a source left the
`_remote_attach` behind, and rebuild, the legacy read path and the startup
prewarm all kept authenticating to the customer's warehouse from it — for
weeks after the UI said "disconnected" (#2587). A row whose `source_type` has
no registered `query_mode='remote'` table is now skipped with one warning
naming the orphan. The ATTACH decision is per-**source** (`allows`), because an
ATTACH is; the master view, `sync_state` row and `view_ownership` claim of each
`_meta` row are per-**table** (`allows_table`), so a source that loses only ONE
of its remote tables stops republishing that one — which matters because
nothing rebuilds a Snowflake/Databricks extract on unregistration the way
`unregister_table` does a BigQuery one. Both analytics backends apply it. The
gate fails **closed** on an unreadable registry everywhere except the prewarm
(which only `INSTALL`s, so it sends nothing) and the ownership reconcile (where
"unknown" must not release a claim). A refused alias that is ALREADY attached
is `DETACH`ed — the DuckLake reader holds its attaches for the process's life,
so declining to re-attach would leave a disconnected source queryable until a
restart. The per-request cost is paid by caching the registry view for
`AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS` (default 30), not by skipping the
check; rebuild/prewarm always read fresh.
What stops the orphan existing is the connector side: every
`rebuild_from_registry` disarms the row (`src/remote_attach_cleanup.py`) on its
nothing-to-build branches rather than returning `skipped` with the file
untouched. Nothing deletes the extract directory or an existing `sync_state`
row — this change withholds rather than deletes.

A `sync_state` row an earlier rebuild already wrote is therefore still on
disk, and telling it apart from a live table's used to be impossible:
`sync_state.table_id` holds a `table_registry.id` OR a bare table name, with
nothing recording which, so an orphan keyed by a name that equals a live
table's id resolved onto that table on every reader. `sync_state.key_kind`
(#2606) is that provenance — `'id'` / `'name'` / `'unknown'`, written by the
one resolver that decides the key (`src/sync_state_key.py`) and honoured by
the one helper every reader resolves through. Postgres-only under the A3
ratchet; an `'unknown'` row, which is every row on the DuckDB app-state
backend, keeps the legacy id-first/name-second resolution until its next sync
stamps it. A name-keyed row no registry row backs is an orphan, and an orphan
is not manifested and not mirrored.

Deeper architecture notes: [`docs/architecture.md`](../../docs/architecture.md).
