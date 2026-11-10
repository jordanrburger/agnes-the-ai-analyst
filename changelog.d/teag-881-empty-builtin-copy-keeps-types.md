### Fixed
- A query on a built-in table (for example `agnes_sessions`) no longer fails with
  `400 Binder Error` for a caller whose rows are empty when it uses typed functions such
  as `date_trunc('day', started_at)` or `lower(<text column>)`. The per-request copy of an
  empty table now keeps the source column types, on the Postgres and the DuckDB backend,
  so the statement returns zero rows like it does for a caller with rows.
