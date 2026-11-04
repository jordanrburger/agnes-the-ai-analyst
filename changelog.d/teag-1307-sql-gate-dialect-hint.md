### Fixed
- **A query using another dialect's function says it doesn't exist in DuckDB.** `IFF`, `NVL`,
  `ZEROIFNULL`, `TO_VARCHAR` and similar Snowflake or BigQuery functions were refused as if they
  were unsafe, so the agent kept retrying them. The refusal now says the statement runs on DuckDB
  and asks for the query to be rewritten in DuckDB SQL. The error code `sql_function_not_allowed`
  is unchanged.
