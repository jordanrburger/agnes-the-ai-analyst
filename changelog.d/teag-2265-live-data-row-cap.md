### Fixed
- **A report query that returns more rows than its row cap now shows an error
  instead of partial numbers.** Before, live data quietly kept the first rows
  (5,000 by default) and every total or chart built from them was wrong. Now
  such a query shows "query '<name>' returns more than <cap> rows; live data is
  never shown in part" in its panel, drops its earlier rows, and the other
  queries of the report keep working. This covers shared and per-reader data,
  filtered and parameter runs, certified queries with MCP inputs and queries
  over MCP fetches; a result stored as cut before this change is refused the
  same way. A query that returns exactly the cap is complete. To fix one,
  aggregate in SQL, add a date parameter, write a top list as
  `ORDER BY … LIMIT N`, or build a hosted data App; an admin can raise the
  per-query limit up to 50,000. Scripts get `422 row_cap_exceeded` from the
  data endpoint of that query and a per-query `error_code` in data listings.
  See [Artifacts](/documentation/artifacts).
- **Publishing a report with shared data now checks its new or changed
  queries against the row cap first.** Each one runs once, as the backing
  account; one over its cap refuses the publish with `422 row_cap_exceeded`
  naming the query, and nothing is published (no empty artifact on create).
  Text-only edits run nothing. When the check cannot run in time (at most 20
  seconds, `artifacts.limits.publish_row_check_s`) or the data source does
  not answer, the report is published and the answer, `agnes artifact
  create`/`update` and the MCP tools carry a `row_check_unavailable` warning
  with a fixed reason, never the engine's error text; per-reader reports, and
  reports their backing account may no longer serve, are not checked at
  publish. When a later shared refresh
  turns a query into this error, the owner gets one inbox notification.
