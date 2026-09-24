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

## Per-table refresh mode

A `local` row's `sync_schedule` is not only a cadence, it also chooses HOW
that cadence downloads. `src.scheduler.classify_schedule` sorts every
schedule string into one of three refresh modes:

- **`always` / `scheduled`** — an empty schedule, or a cadence like
  `daily 03:00` / `every 5m` / `cron ...` — downloads whenever the row is due,
  unconditionally. `daily 03:00` means "download at 03:00", exactly as before
  this feature existed.
- **`on_change`** — checked every sync cycle (the scheduler tick interval,
  `SCHEDULER_DATA_REFRESH_INTERVAL`, default 15 min), but only DOWNLOADED
  when Storage reports the table actually changed. This is the opt-in this
  section describes.
- **`manual`** — never picked up by the cadence sweep at all; only an
  explicit `POST /api/sync/trigger` with `tables=[...]` extracts it.

For an `on_change` row, before the bare cadence sweep hands it to `run()`,
the server-side pass (`app/api/sync.py::_drop_unchanged_keboola_rows`) asks
Storage — one `GET /v2/storage/buckets/{id}/tables` per bucket, never a call
per table — and drops the row when neither `lastImportDate` nor
`lastChangeDate` is newer than the row's own `_meta.extracted_at` in
`extract.duckdb`. A row on any other schedule never reaches this check at
all — no Storage lookup, downloaded whenever due. The rule lives in
[`change_detection.py`](change_detection.py) and fails open in every doubtful
case (no extract yet, parquet gone from `data/`, alias table, listing failed,
last sync errored, no timestamp, a `where_filters` date placeholder such as
`{{last_3_months}}` whose window moves with the calendar): the only way to be
skipped is positive evidence that nothing upstream is newer. A dropped row leaves the pass scoped, so `run()` executes
with `merge=True` and the skipped table keeps its parquet, `_meta` row and
view exactly like a not-due sibling. The job result lists them under
`skipped_unchanged`.

A `query_mode='materialized'` row on `on_change` (the wizard's default
*Whole table* registration) gets the same check inside the materialized pass
(`_KeboolaMaterializedChangeCheck`): materialized rows never reach `run()`
and have no `_meta` row, so the pass records the export's START time in the
sidecar entry itself (`extracted_at`, taken before `materialize_query`) and
compares upstream stamps against that — never against `sync_state.last_sync`,
which is stamped when the export FINISHES and would hide an import that landed
mid-export. A row with no recorded start is exported. Same sidecar, same
fingerprint binding, same fail-open rule, and Storage is still asked once per
bucket per pass. A bucket whose listing failed leaves its rows unstamped:
`Last checked` only ever names a check Storage actually answered.

The comparison deliberately uses `_meta.extracted_at`, not
`sync_state.last_sync`: the orchestrator re-stamps `last_sync` on every
rebuild for every table still in `_meta`, so it records when the views were
last rebuilt, not when this table's data was last pulled. `extracted_at` is
`run()`'s `now`, taken at the start of the run, and the upstream stamp must
be older than it by `SKIP_SAFETY_MARGIN` (60 s) — Storage reports whole
seconds from its own clock, so an import landing in the same second as the
snapshot, or a small clock skew, costs one redundant download rather than a
missed one. Because this margin is measured from the START of the last
extraction, an `on_change` schedule at or above the 60 s margin (e.g.
`every 1m` is the fastest sane pairing, though `on_change` itself has no
built-in cadence beyond the sync-cycle interval) never costs more than one
redundant download per real import.

Storage moving is not the only reason to re-extract: an admin can change
`where_filters`, the strategy, the source coordinates or the incremental /
partition knobs while Storage stands still, and `table_registry` has no
`updated_at` to say so. Every successful extraction therefore records a
fingerprint of those fields per table in `extracts/keboola/change_detection.json`
(`FINGERPRINT_FIELDS`, `write_extraction_fingerprints`), and a row is skipped
only while its current fingerprint matches the recorded one. The fingerprint
also binds the *connection identity* — the normalised stack URL plus the
project the token belongs to (`GET /tokens/verify` → `owner.id`,
`resolve_connection_identity`) — because the row only names a connection and
the stack or project behind that name can be repointed without the row
changing; when the identity cannot be established, nothing is skipped and
nothing is recorded. The identity is captured at dispatch from the exact
credential each extractor subprocess is handed and never re-resolved
afterwards, so a secret rotated mid-run cannot label the old project's
parquet with the new project. The first sweep after an upgrade has no record
and extracts everything once. Records are written under an advisory `flock`
(`change_detection.lock`) so a cadence sweep and a registration-time rebuild
cannot drop each other's entries, and every sweep prunes records for tables
the registry no longer holds as Keboola `local` rows.

The sidecar is schema version 2: each table's entry is `{"fp", "checked_at",
"upstream_changed_at", "last_outcome"}`, not a bare fingerprint string (a v1
file still reads correctly — `read_table_status` normalises it). Every
`on_change` lookup stamps `checked_at`/`upstream_changed_at`/`last_outcome`
via `record_change_checks`, independent of the fingerprint write, so the
admin UI can show per-table freshness without re-deriving it. Explicit
triggers (`POST /api/sync/trigger` with `tables=[...]`) always extract and
never touch the sidecar's change-check fields.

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
`datasource_secret("KEBOOLA_STORAGE_TOKEN")` — the vault/env secret; there
is no YAML key for the token itself — and the stack URL from the
`KEBOOLA_STACK_URL` environment variable, raising if the token is unset.
The `__main__` block also
reads top-level `keboola.url` / `keboola.token_env` as a fallback when the env
vars are unset. (The `auth.keboola.*` keys are for Keboola OAuth sign-in, not
this extractor.)

## Reference

Register tables in the DuckDB/Postgres `table_registry` via
`POST /api/admin/register-table` or `/admin/tables`. Deeper contract notes:
[`docs/architecture.md`](../../docs/architecture.md); the `agnes-orchestrator`
and `agnes-connectors` skills cover orchestrator/query-mode semantics.
