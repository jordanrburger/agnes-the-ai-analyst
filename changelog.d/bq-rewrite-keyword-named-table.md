### Fixed
- **A remote query that uses `CASE WHEN` no longer falls back to the slow
  path when a registered BigQuery or Databricks table is named `case`.** The
  push-down rewrite used to put the table's full path in place of the `CASE`
  keyword whenever it came right after a select-list comma, because it took
  the comma for an old-style comma join. BigQuery rejected the rewritten
  statement (`Expected end of input but got keyword WHEN`), and the query
  then ran through the full-table ATTACH-catalog fallback. The rewrite now
  replaces a registered name only where the SQL parser finds a table
  reference or a `table.column` qualifier. That also stops it from rewriting
  a column that shares a table's name, a function name, or the last part of
  a dataset-qualified name. When the parser cannot read the statement, or
  misses a reference that follows `FROM` or `JOIN`, the rewrite uses the
  previous position rules.
