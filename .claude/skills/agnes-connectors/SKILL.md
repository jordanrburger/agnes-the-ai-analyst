---
name: agnes-connectors
description: Rules for the extract.duckdb contract every data source must produce — the _meta table, the _remote_attach mechanism for remote-mode tables, parquet layout, and the pattern for adding a new connector. Use when adding a new data source or modifying an existing extractor in connectors/.
---

# Agnes connectors — the extract.duckdb contract

Every data source produces the same output:

    /data/extracts/{source_name}/
    ├── extract.duckdb          ← _meta table + views
    └── data/                   ← parquet files (local sources only)

See `docs/architecture.md` → *extract.duckdb Contract* and *Data Sources*.

## Required `_meta` table

Every `extract.duckdb` MUST contain a `_meta` table with these columns:

| column | type | meaning |
|---|---|---|
| `table_name` | VARCHAR | name used in views |
| `description` | VARCHAR | human-readable description |
| `rows` | BIGINT | row count at extraction time |
| `size_bytes` | BIGINT | parquet size for local mode, 0 for remote |
| `extracted_at` | TIMESTAMP | extraction time |
| `query_mode` | VARCHAR | one of `local`, `remote`, `materialized` |

If `_meta` is missing or malformed, `SyncOrchestrator.rebuild()` skips the
source with an error logged. Verify a new connector by running its extractor
and reading the `_meta` rows it wrote. Tests follow the root `CLAUDE.md`
rule: a new connector is a new feature and gets basic coverage (its main use
case, one refusal, one boundary), and anything beyond that needs a named
exception, typically a data transform running it does not show.

## Four connector shapes

- **Batch pull** (Keboola, `query_mode='local'`) — DuckDB extension downloads
  data to parquet, scheduled. Extractor in
  `connectors/<name>/extractor.py`.
- **Remote attach** (BigQuery, Keboola, Databricks, Snowflake;
  `query_mode='remote'`) — no download; queries hit the upstream at query time.
  BigQuery, Keboola (the `kbc` extension) and Snowflake go through a DuckDB
  extension and require `_remote_attach`; Databricks ships each
  statement to the SQL warehouse (`connectors/databricks/remote.py`) and writes
  a `_remote_attach` row only when the experimental Unity Catalog ATTACH
  (`data_source.databricks.attach_enabled`) is on.
- **Materialized SQL** (BigQuery, Keboola, Databricks, Snowflake;
  `query_mode='materialized'`) — scheduler runs
  admin-registered SQL through DuckDB and writes the result to a parquet under
  `/data/extracts/<source>/data/`. Distributed via the same manifest +
  `agnes pull` flow as `local`. BigQuery cost guardrail:
  `data_source.bigquery.max_bytes_per_materialize` (default 10 GiB; `0` disables).
- **Real-time push** (Jira) — webhooks update parquets incrementally; the
  webhook handler triggers `rebuild_source('jira')`.

## `_remote_attach` table (remote mode only)

The extractor writes one row per attached source (one per alias, not one per
table) in `_remote_attach` with `alias`, `extension`, `url`, `token_env`. See the
`agnes-orchestrator` skill for how the orchestrator consumes it. Every
`rebuild_from_registry` disarms its `_remote_attach` row through
`src/remote_attach_cleanup.py` on its nothing-to-build branches instead of
returning `skipped` with the file untouched, so an unregistered source stops
authenticating to the warehouse.

## Adding a new connector — checklist

1. Create `connectors/<name>/extractor.py` that emits `extract.duckdb` (+
   `data/*.parquet` if local) into `/data/extracts/<name>/`.
2. Populate `_meta` with one row per table.
3. If a `query_mode='remote'` table is served through a DuckDB ATTACH view,
   populate `_remote_attach`. An engine that instead ships each statement to
   the upstream (Databricks, `connectors/databricks/remote.py`, dispatched by
   `src/remote_engines.py`) needs a `_remote_attach` row only for an optional
   ATTACH.
4. Register the connector type in the catalog (search for existing
   `source_type` values to follow the pattern).
5. Run the extractor and confirm `_meta` lists every table with its
   `query_mode`. Give the new connector basic coverage per
   `agnes-test-writing`; add a test beyond that only under a named exception
   (typically a transform that running it does not show), and name it in the
   PR body.
6. CHANGELOG fragment (`changelog.d/<slug>.md`, `### Added`) per `agnes-release-process`.

## Stable infrastructure — do NOT modify

`connectors/jira/file_lock.py`. (`connectors/jira/transform.py` was
previously off-limits but as of 0.54.19 is no longer; it remains
sensitive — touch only with end-to-end understanding of the
JSON-overlay / parquet-rewrite pipeline.)
