### Fixed
- **`metric_get` (`GET /api/metrics/{id}`) now returns SQL that actually runs**
  for a Keboola metric whose expression qualifies a column with its original,
  quoted table name (e.g. `"FCT_REVENUE"."AMOUNT"`) instead of a bare column
  reference. The importer previously left that qualifier unrewritten while
  aliasing the table to `t` in the composed `FROM` clause, so DuckDB rejected
  the stored SQL with a binder error on every call. A quoted qualifier naming
  a *different* table than the metric's own binding is still skipped, not
  guessed at.
- The semantic-layer health report (`GET /api/admin/semantic-layer/health`,
  `agnes admin semantic health`, the `/admin/semantic-layer` page) gained a
  new check, **"Metrics whose SQL fails to run"**, that `EXPLAIN`s each
  local/materialized metric's stored SQL against the analytics database —
  catching this class of bug directly instead of relying on a downstream
  agent's retry to mask it.
