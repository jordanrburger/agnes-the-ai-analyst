### Fixed
- **On a Postgres-backed instance, a query over a built-in table with more than a
  million readable rows is refused in about a second instead of minutes.**
  `select count(*) from agnes_audit` used to copy a million rows before it answered
  the row-cap refusal, which slowed the instance for everyone else. The cap is now
  checked up front with a bounded count, under the query's copy slot, so the
  existing concurrency and queue limits still bound concurrent queries. The check
  is exact: a table at or under the cap still runs. The DuckDB backend is unchanged.
