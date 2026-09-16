### Added
- Hosted data apps can now declare **app-owned tables** and append rows to them
  through a new write API (`PUT /api/data-apps/{slug}/tables/{table}`,
  `POST /api/data-apps/{slug}/tables/{table}/rows` with an optional
  `idempotency_key` for safe retries, `agnes app tables …`, MCP
  `data_app_table*`). Rows land as parquet parts under the existing
  `extract.duckdb` contract as a normal `server_only` catalog table
  (`app_<slug>_<table>`), readable by the app owner and Admins via `agnes query`,
  chat, or MCP; wider sharing goes through data packages. The app's service token
  is pinned to its own slug, `_submitted_by` is stamped from the viewer assertion
  (or the viewer principal in viewer mode), and `agnes-config/tables.json` in the
  app repo is applied additively on every deploy. A daily 06:15 job compacts
  parquet parts and re-runs any master-view rebuild an earlier declare/append/
  delete still owes (tracked durably, so a worker restart cannot lose it). Postgres-only (A3 ratchet); a DuckDB-backed instance answers a
  typed `501 requires_postgres_backend`.
