### Fixed
- **On a Postgres-backed instance, a query over a built-in table with more than a
  million readable rows is refused right away.** `select count(*) from agnes_audit`
  used to copy a million rows before it answered the row-cap refusal, which took
  minutes and slowed the instance for everyone else. The check now runs first,
  takes a fraction of a second, holds no copy slot, and is exact: a table at or
  under the cap still runs. The DuckDB backend is unchanged.
