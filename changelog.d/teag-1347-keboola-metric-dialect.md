### Fixed
- **Keboola-imported metrics no longer hand agents Snowflake or BigQuery SQL as if DuckDB could run it.**
  The Metastore import reads each model's `sql_dialect` (it read a `sqlDialect` key that Keboola never
  sends, so every metric was tagged `ANSI_SQL`). A model without one takes its project's warehouse backend;
  when that is unknown too, only a metric that already passes the SQL gate as DuckDB runs locally, and every
  other metric is marked to run server-side. Each metric written in a warehouse dialect is now
  translated to DuckDB: `IFF`, `DIV0`, `IIF`, `INITCAP` and similar functions become DuckDB SQL. A
  translation that passes the SQL gate is the metric's runnable `sql`, and its `notes` keep the original
  warehouse expression. A metric that does not translate is marked to run server-side.
  `get_semantic_context` adds a `local_expression` to each full warehouse-dialect metric, and
  `validate_semantic_query` counts a translatable metric as locally executable. Existing instances
  pick this up on their next scheduled semantic-layer sync.
