# Keboola Connector

Extracts registered Keboola Storage tables into the standard
[`extract.duckdb` contract](../../docs/architecture.md) that the
`SyncOrchestrator` ATTACHes. Entry point: `run()` in [`extractor.py`](extractor.py),
invoked per sync pass and standalone via `python -m connectors.keboola.extractor`.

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
(`CREATE OR REPLACE VIEW <table> AS ...`) and a `_meta` row;
`SyncOrchestrator.rebuild()` in [`src/orchestrator.py`](../../src/orchestrator.py)
promotes those into master views named after the table (no `keboola_` prefix).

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

- **`local`** — the default and most common. The parquet lives under `data/`,
  distributed to analysts via `agnes pull`. Written by three `sync_strategy`
  branches in `run()`: `full_refresh` (`_extract_via_extension` /
  `_extract_via_legacy`), `incremental` (`incremental.extract_incremental`), and
  `partitioned` (`partitioned.extract_partitioned`). Placeholders like
  `{{last_6_months}}` in `where_filters` resolve via `where_filters.resolve_placeholders`.
- **`materialized`** — a registered filter spec is exported to a single parquet
  server-side by `materialize_query()`, run in the sync trigger's materialized
  pass (not in `run()`, which skips these rows). Use it when the admin registers
  a table with a JSON Storage-API filter spec (or none, for a full-table export)
  rather than leaving it a plain registered-table pull.
`_persist_materialized_inner_view()` in
  [`extractor.py`](extractor.py) registers the `_meta` row + inner view.
- **`remote`** — the exception; supported only on the extension path. `run()`
  creates a view over `kbc.<bucket>.<source_table>` and writes the `_meta` row
  with `query_mode='remote'` and zero `rows`/`size_bytes` (nothing downloaded),
  plus a `_remote_attach` row so the orchestrator re-ATTACHes the extension at
  query time. That row is written by `_create_remote_attach_table` (merge-mode
  variant `_ensure_remote_attach_row`), both in [`extractor.py`](extractor.py),
  carrying the four contract columns `alias='kbc'`, `extension='keboola'`,
  `url=<stack_url>`, `token_env='KEBOOLA_STORAGE_TOKEN'`.

## Extension path vs. legacy Storage-API fallback

`_try_attach_extension()` first tries `INSTALL keboola FROM community; LOAD
keboola;` and `ATTACH '<stack_url>' AS kbc`. On success, `full_refresh` tables
extract via `_extract_via_extension()` (a single `COPY … FROM
kbc."<bucket>"."<source_table>"`).

When the extension is unavailable, or its per-table QueryService scan fails
(common on linked buckets / `block-shared-snowflake-access` projects —
keboola/duckdb-extension#17), the table is queued for `_extract_via_legacy()`,
which talks to the Storage API directly through [`storage_api.py`](storage_api.py)
(`export-async` → poll job → signed-URL download → typed parquet). `where_filters`
also force the legacy path, since the extension does not expose them.

**Sliced (`s3://` / `gs://` / `azure://`) exports** are handled only on the
Storage-API side. `KeboolaStorageClient.download_file_slices()` in
[`storage_api.py`](storage_api.py) signs each per-cloud scheme (`_gs_to_https`,
`_s3_to_https`), downloads the manifest's slices, and DuckDB consolidates them
into one parquet (single-file exports use `download_file()`).

The `kbcstorage` SDK in [`client.py`](client.py) is **not** metadata-only. It
retypes schemas (`get_pyarrow_schema`, all-VARCHAR to real types), and it also
extracts: `KeboolaClient.export_table()` calls the SDK's
`client.tables.export_to_file()`, and that is the export used by the
incremental path ([`incremental.py`](incremental.py)) and the partitioned path
([`partitioned.py`](partitioned.py)), as well as the extension path's
fallback. The slice-download route above is the extension path's own export,
not the only one.

## How `bucket` / `source_table` map to Storage API objects

A registered table carries `bucket` (e.g. `in.c-crm`) and `source_table` (e.g.
`orders`); these compose the Storage API table id `f"{bucket}.{source_table}"`
(e.g. `in.c-crm.orders`) used by the export-async call and, on the extension
path, the view `kbc."in.c-crm"."orders"`. `normalize_source_table()` in
[`storage_api.py`](storage_api.py) strips a duplicated bucket prefix from
`source_table` before use, and validates identifiers (`validate_quoted_identifier`).

## Configuration

Names only — set values in `.env` / `config/instance.yaml`, never in this repo.

**Environment variables** (read by the `__main__` entry point and `storage_api.py`):

| Variable | Purpose |
|---|---|
| `KEBOOLA_STACK_URL` | Keboola stack URL to ATTACH / export from. |
| `KEBOOLA_STORAGE_TOKEN` | Storage API token (also the `_remote_attach` `token_env`). |
| `DATA_DIR` | Root under which `extracts/keboola/` is written. |
| `AGNES_TEMP_DIR` | Steers per-call export/slice temp dirs off the boot disk (`get_temp_root`). |
| `AGNES_KEBOOLA_PARALLELISM` | Worker processes for the legacy fallback pool. |
| `AGNES_KEBOOLA_EXPORT_TIMEOUT_SEC`, `..._POLL_INTERVAL_SEC`, `..._SLICE_TIMEOUT_SEC` | Export-job and slice-download timing bounds. |

**`instance.yaml` keys** (`config/instance.yaml.example`): `data_source.type:
keboola` selects this connector, and `data_source.keboola.*` documents the
connection for an operator reading the file.

What the extraction path actually reads is narrower, so do not assume the YAML
block is the source of truth for credentials. `KeboolaClient.__init__`
([`client.py`](client.py)) resolves the token through
`datasource_secret("KEBOOLA_STORAGE_TOKEN")` — the vault/env secret, not
`data_source.keboola.storage_token` — and the stack URL from the
`KEBOOLA_STACK_URL` environment variable, raising if the token is unset.
`project_id` is not read anywhere on this path. The `__main__` block also
reads top-level `keboola.url` / `keboola.token_env` as a fallback when the env
vars are unset. (The `auth.keboola.*` keys are for Keboola OAuth sign-in, not
this extractor.)

## Reference

Register tables in the DuckDB/Postgres `table_registry` via
`POST /api/admin/register-table` or `/admin/tables`. Deeper contract notes:
[`docs/architecture.md`](../../docs/architecture.md); the `agnes-orchestrator`
and `agnes-connectors` skills cover orchestrator/query-mode semantics.
