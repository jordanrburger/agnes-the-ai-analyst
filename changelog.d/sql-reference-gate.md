### Changed

- **BREAKING** `/api/query`, `/api/query/hybrid`, `/api/v2/scan` (`from_query`) and artifact live data now decide access from DuckDB's own parse of the statement before anything runs. Statements that used to run and are now refused: `PIVOT`/`UNPIVOT` statements (`400 sql_not_inspectable`; rewrite with `CASE WHEN` and `GROUP BY`), statements longer than `query.max_inspected_sql_bytes` (default 256 KiB, `413 sql_too_long_to_inspect`), calls to DuckDB functions that are not on the allowlist (`400 sql_function_not_allowed`; among them `version()`, `current_database()`, `current_schema()` and `error()`), paths DuckDB would open as files, database files included (`400 sql_file_reference`), and, for non-admins, named Keboola connection catalogs `kbc_<id>`.
- A table that does not exist answers a non-admin exactly like a table outside their stack (`403`, same text); admins get `400 sql_reference_not_found` with a hint.
- When the gate cannot read the catalog inventory it answers `503 catalog_gate_unavailable` instead of guessing.
- Statements that run whole on BigQuery or the Databricks warehouse are not inspected by the DuckDB gate; their existing guards apply.

### Added

- `query.max_inspected_sql_bytes` in `/admin/server-config`: the largest statement checked against access rules by parsing it.

### Fixed

- An access-policy body may no longer reference a table with a catalog or schema other than `main` (`policy_qualified_table_reference`); a schema-qualified CTE name is no longer mistaken for the CTE.
- `SHOW TABLES FROM <catalog or schema>`, also inside a subquery, no longer lists table names outside the caller's stack; every `SHOW` listing is refused like `SHOW TABLES` (`400`). `DESCRIBE` and `SUMMARIZE` of a table the caller may read still work.
- `POST /api/query/hybrid` now refuses literal file paths, functions off the allowlist and unparseable SQL, all as `400`.
