# BigQuery Connector

Remote-attach connector for BigQuery. **Nothing is downloaded and every query
costs money** — the extractor writes an `extract.duckdb` full of *views* into
BigQuery, not parquet. This is the connector whose behaviour surprises people
most; read this before registering your first BQ table or touching
`connectors/bigquery/`.

## What the extractor writes into `extract.duckdb`

`init_extract()` (`connectors/bigquery/extractor.py`) authenticates, ATTACHes
the BQ project, and for each registered table emits a DuckDB view plus one
`_meta` row. It writes:

- **`_meta`** — the `extract.duckdb` contract table (`_create_meta_table`):
  `table_name`, `description`, `rows`, `size_bytes`, `extracted_at`,
  `query_mode`. For remote views `rows`/`size_bytes` are `0` (there is nothing
  local to measure) and `query_mode='remote'`. A `query_mode='materialized'`
  row is different — see below.
- **`_remote_attach`** — one row (`_create_remote_attach_table`) so the
  orchestrator can re-ATTACH the extension at query time. Columns:
  - `alias` = `bq`
  - `extension` = `bigquery`
  - `url` = `project=<project_id>`
  - `token_env` = `''` (empty — see auth below)

There is **no `data/*.parquet` tree** for remote rows: the views resolve to
BigQuery live (`SELECT * FROM bq."dataset"."table"` or via `bigquery_query()`),
so there is no local data to store. The one exception is a
`query_mode='materialized'` row, which the scheduler writes to
`data/<table_id>.parquet` via `materialize_query()` and registers back into
`_meta`/`extract.duckdb` through `_persist_materialized_inner_view()`.

## Auth: `token_env=''` and the GCE metadata path

The BQ `_remote_attach.token_env` is deliberately empty. The generic
re-attach loop treats an empty `token_env` as "use the built-in metadata
path" and branches on `extension == 'bigquery'`
(`src/db.py::_reattach_remote_extensions`): it calls
`get_metadata_token()` and creates a session-scoped DuckDB SECRET
(`bq_secret_<alias>`) before/around the ATTACH, refreshing credentials on
every read-only connection open (secrets are session-scoped and don't persist
with `analytics.duckdb`).

`get_metadata_token()` (`connectors/bigquery/auth.py`) resolves a token in
order: `GOOGLE_APPLICATION_CREDENTIALS` → vault
`BIGQUERY_SERVICE_ACCOUNT_JSON` → **GCE metadata server** (the production path
on a GCP VM with an attached service account) → `gcloud`/other ADC (the
laptop fallback). Tokens are cached in process memory until ~60 s before
expiry.

## Two query paths, and what each costs

`init_extract()` detects the BQ entity type (`_detect_table_type`, cached in
`bq_metadata_cache`) and picks the view body accordingly:

- **`BASE TABLE` → Storage Read API.** The view is a direct catalog reference
  (`SELECT * FROM bq."dataset"."table"`). The Storage Read API supports
  **predicate pushdown**, so a `WHERE`/`COUNT` filters/aggregates in BigQuery
  and only matching bytes are scanned — cheap for narrow queries.
- **`VIEW` / `MATERIALIZED_VIEW` → jobs API.** The view wraps
  `bigquery_query('<billing>', '<inner SQL>')`, which routes through the BQ
  jobs API (the Storage Read API rejects non-base entities). The jobs API
  **cannot push a `WHERE`/`COUNT` into the view body**, so the whole view is
  materialized upstream — the query is billed for the full scan regardless of
  the filter.

Other entity types (`EXTERNAL`, `SNAPSHOT`, `CLONE`, …) are logged and
skipped with no `_meta` row; use `agnes snapshot create` for those.

## Guardrails

- **Remote scan cap.** Server-side `agnes query --remote` on a BQ table
  dry-runs the rewritten SQL and refuses it if the estimate exceeds
  `data_source.bigquery.bq_max_scan_bytes` (default 5 GiB, per
  `app/api/query.py::_default_remote_query_cap_bytes`). The caller sees a
  `400` with
  `reason: "remote_scan_too_large"` and is told to narrow the query or use
  `agnes snapshot create`.
- **Materialize cap.** For `query_mode='materialized'` rows,
  `materialize_query()` dry-runs the inner SQL and raises
  `MaterializeBudgetError` (`current`/`limit` for triage) when the estimate
  exceeds `data_source.bigquery.max_bytes_per_materialize` (default 10 GiB;
  `0` disables). The materialize pass logs it and skips the row; the next
  scheduled tick retries. The dry-run is fail-open — a dry-run *error* logs a
  warning and proceeds with the COPY.

## Config the connector reads (names only)

`instance.yaml` keys under `data_source.bigquery`: `project`, `location`,
`billing_project`, `bq_max_scan_bytes`, `max_bytes_per_materialize`,
`materialize_fetch_timeout_seconds`, `query_timeout_ms`, `session_pool_size`;
plus `materialize.lock_ttl_seconds` for the stale-lock TTL. All are editable
via `/admin/server-config`.

Environment variables: `BIGQUERY_PROJECT`, `BIGQUERY_LOCATION`,
`GOOGLE_APPLICATION_CREDENTIALS`, and the vault entry
`BIGQUERY_SERVICE_ACCOUNT_JSON`.

See [`docs/DATA_SOURCES.md`](../../docs/DATA_SOURCES.md) for registration and
the analyst-side query rails in the repository `CLAUDE.md`.
