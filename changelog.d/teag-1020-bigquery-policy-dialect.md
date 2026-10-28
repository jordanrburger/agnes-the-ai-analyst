### Fixed
- **A query on a remote BigQuery table that carries an access policy now
  reaches BigQuery in BigQuery SQL.** The caller's statement used to be
  re-rendered as DuckDB SQL on its way through the policy rewrite, so
  `CAST(x AS STRING)` failed with "Type not found: TEXT", `RAND()` with
  "Function not found: RANDOM", `STRUCT(...)` literals became DuckDB braces
  BigQuery refuses, `DATE_TRUNC(d, MONTH)` silently became
  `DATE_TRUNC('DAY', MONTH)`, a `PIVOT` on the policied table was dropped, and
  `ARRAY_AGG(x IGNORE NULLS ...)` was refused as unreadable. A statement that
  also names another table by its backtick path is no longer denied with
  `policy_error`, and a dataset or backtick path whose last part shares the
  policied table's name is no longer read as the policied table. Queries on tables
  without a policy are unchanged.
