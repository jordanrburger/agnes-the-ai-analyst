### Fixed
- Queries through the query API, MCP, snapshots from queries, artifact live data, hybrid queries, and telemetry Ask now refuse catalog introspection (`pragma_*`, `duckdb_*`, `pg_catalog`/`pg_*`, `current_setting`, `which_secret`, `getvariable`) that could disclose server paths, settings, credentials, or schema outside the caller's access rules.
