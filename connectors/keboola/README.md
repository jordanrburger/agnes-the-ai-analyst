# Keboola Connector

Extracts registered Keboola Storage tables into the standard
[`extract.duckdb` contract](../../docs/architecture.md) that the
`SyncOrchestrator` ATTACHes. Entry point: `run()` in
[`extractor.py`](extractor.py), invoked per sync pass by
`app/api/sync.py` (and standalone via `python -m connectors.keboola.extractor`,
the `__main__` block).

## What the extractor writes

For a source named `keboola` the tree is:

```
/data/extracts/keboola/
├── extract.duckdb          ← _meta table + one view per extracted table
└── data/
    ├── <table>.parquet     ← full_refresh / incremental / materialized rows
    └── <table>/*.parquet   ← partitioned rows (one file per partition)
```

`run()` writes `extract.duckdb.tmp` and `shutil.move`s it into place so the
orchestrator never reads a half-built file. Each extracted table gets a view
(`CREATE OR REPLACE VIEW <table> AS SELECT * FROM read_parquet(...)`) and a
`_meta` row; the orchestrator promotes those into master views named after the
table (no `keboola_` prefix).

### `_meta` columns

Created by `_create_meta_table()` (whole-pass rebuild) / `_ensure_meta_table()`
(merge and materialize paths). The contract every connector shares:

| Column | Meaning |
|---|---|
| `table_name` | View/table name in the master analytics DB — must pass the strict identifier validator (`validate_identifier`), so `-`/`.` names are refused. |
| `description` | Registry description, copied from the table config. |
| `rows` | Row count of the written parquet (counted from the file, not trusted from Storage API). |
| `size_bytes` | On-disk parquet size. |
| `extracted_at` | UTC timestamp of the pass. |
| `query_mode` | `local`, `materialized`, or `remote` (see below). |

## Query modes the connector produces

- **`local`** — the default and most common. The parquet lives under `data/`
  and is distributed to analysts via `agnes pull`. Written by three
  `sync_strategy` branches in `run()`: `full_refresh`
  (`_extract_via_extension` / `_extract_via_legacy`), `incremental`
  (`incremental.extract_incremental`), and `partitioned`
  (`partitioned.extract_partitioned`). Placeholders like `{{last_6_months}}`
  in `where_filters` are resolved via `where_filters.resolve_placeholders`.
- **`materialized`** — a registered filter spec is exported to a single
  parquet server-side by `materialize_query()`, run in the sync trigger's
  materialized pass (not in `run()`, which skips these rows). Use it when the
  admin registers a table with a JSON Storage-API filter spec (or none, for a
  full-table export) rather than a DuckDB-SQL `local` pull.
  `_persist_materialized_inner_view()` registers the `_meta` row + inner view
  so the orchestrator builds the master view.
- **`remote`** — supported by the extension path: `run()` creates a view over
  `kbc.<bucket>.<source_table>` (writing the `_meta` row with `query_mode='remote'`
  and zero `rows`/`size_bytes`, since nothing is downloaded) and writes a
  `_remote_attach` row so the orchestrator re-ATTACHes the extension at query
  time. That row is created by `_create_remote_attach_table` (or its merge-mode
  variant `_ensure_remote_attach_row`) and carries all four contract columns —
  `alias='kbc'`, `extension='keboola'`, `url=<stack_url>`,
  `token_env='KEBOOLA_STORAGE_TOKEN'`. Most Keboola deployments use
  `local`/`materialized`; `remote` is the exception.

## Extension path vs. legacy Storage-API fallback

`_try_attach_extension()` first tries `INSTALL keboola FROM community; LOAD
keboola;` and `ATTACH '<stack_url>' AS kbc`. On success, `full_refresh` tables
extract via `_extract_via_extension()` (a single `COPY … FROM
kbc."<bucket>"."<source_table>"`).

When the extension is unavailable, or its per-table QueryService scan fails
(common on linked buckets / `block-shared-snowflake-access` projects —
keboola/duckdb-extension#17), the table is queued for `_extract_via_legacy()`,
which talks to the Storage API directly through
[`storage_api.py`](storage_api.py) (`export-async` → poll job → signed-URL
download → CSV/parquet → typed parquet). `where_filters` also force the legacy
path, since the extension does not expose them.

**Sliced (`s3://` / `gs://` / `azure://`) exports** are handled only on the
Storage-API side. A large Snowflake UNLOAD arrives as a manifest of parquet/CSV
slices; `KeboolaStorageClient.download_file_slices()` rewrites and signs each
per-cloud scheme (`_gs_to_https`, `_s3_to_https` with botocore SigV4,
`_prepare_slice_request`), downloads them into a per-call temp dir, and DuckDB
consolidates them into one parquet. Single-file exports go through
`download_file()`. The `kbcstorage` SDK in [`client.py`](client.py) is no
longer used for extraction, still used for schema metadata: provider-cascade
`get_pyarrow_schema`, which retypes parquet from all-VARCHAR to real types.

## How `bucket` / `source_table` map to Storage API objects

A registered table carries `bucket` (e.g. `in.c-crm`) and `source_table` (e.g.
`orders`). These compose the Storage API table id `f"{bucket}.{source_table}"`
(e.g. `in.c-crm.orders`) used by the export-async call and, on the extension
path, the view `kbc."in.c-crm"."orders"`. `normalize_source_table()` strips a
duplicated bucket prefix from `source_table` (written by an older registration
wizard) before either is used, and identifiers are validated
(`validate_quoted_identifier` / `is_safe_quoted_identifier`, which accept
Keboola's `in.c-foo` dotted form).

## Configuration

Names only — set values in `.env` / `config/instance.yaml`, never in this repo.

**Environment variables** (read by the `__main__` entry point and
`storage_api.py`):

| Variable | Purpose |
|---|---|
| `KEBOOLA_STACK_URL` | Keboola stack URL to ATTACH / export from. |
| `KEBOOLA_STORAGE_TOKEN` | Storage API token (also the `_remote_attach` `token_env`). |
| `DATA_DIR` | Root under which `extracts/keboola/` is written. |
| `AGNES_TEMP_DIR` | Steers per-call export/slice temp dirs off the boot disk (`get_temp_root`). |
| `AGNES_KEBOOLA_PARALLELISM` | Worker processes for the legacy fallback pool. |
| `AGNES_KEBOOLA_EXPORT_TIMEOUT_SEC` / `AGNES_KEBOOLA_POLL_INTERVAL_SEC` / `AGNES_KEBOOLA_SLICE_TIMEOUT_SEC` | Export-job and slice-download timing bounds. |

**`instance.yaml` keys** (`config/instance.yaml.example`):

- `data_source.type: keboola`
- `data_source.keboola.storage_token`
- `data_source.keboola.stack_url`
- `data_source.keboola.project_id`

The `__main__` block also reads a top-level `keboola.url` / `keboola.token_env`
as a fallback when the env vars are unset. (The `auth.keboola.*` keys are for
Keboola OAuth sign-in, not this extractor.)

## Reference

Table definitions live in the DuckDB/Postgres `table_registry` (register via
`POST /api/admin/register-table` or `/admin/tables`). Deeper contract notes:
[`docs/architecture.md`](../../docs/architecture.md); orchestrator/query-mode
semantics: the `agnes-orchestrator` and `agnes-connectors` skills.
