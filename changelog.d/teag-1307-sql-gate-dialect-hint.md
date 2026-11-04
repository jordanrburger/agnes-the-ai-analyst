### Fixed
- **A query using another dialect's function says it doesn't exist in DuckDB, and names the
  DuckDB equivalent.** `IFF`, `NVL`, `ZEROIFNULL`, `DIV0`, `TO_VARCHAR` and similar Snowflake or
  BigQuery functions were refused as if they were unsafe, so the agent kept retrying them. The
  refusal now says the statement runs on DuckDB and suggests `if()`/`CASE`, `coalesce()` and so on.
  The error code `sql_function_not_allowed` is unchanged.
