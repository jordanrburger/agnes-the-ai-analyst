### Fixed
- **`agnes admin ask` now reads only the usage telemetry tables, as documented.** The
  server parses the generated SQL and rejects any table other than the five `usage_*`
  tables, schema-qualified and catalog names, and functions outside an allowlist (so
  `query_to_xml`, `lo_*`, `dblink`, `current_setting` and similar no longer get through).
  A common table expression cannot stand in for another table, whatever the case or quoting
  of its name, and recursive queries are refused.
  It runs the statement it checked in a read-only transaction with a 30-second timeout and
  fetches at most 1,001 rows. SQL containing a `%` (for example a `LIKE 'mcp__%'` pattern)
  now runs on Postgres instead of failing. The `usage.ask` audit row stores a SHA-256 of the
  SQL, the tables read and the row count instead of the question and the SQL text, and a
  rejected query records only the kind of rejection. See
  `docs/HOWTO/04-feedback-and-ask.md`.
