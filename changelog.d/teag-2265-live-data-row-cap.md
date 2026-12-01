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
