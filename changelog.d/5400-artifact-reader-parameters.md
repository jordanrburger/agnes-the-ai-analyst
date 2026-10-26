### Added
- **Readers pick their own date range in an artifact.** Behind the new
  `artifact_reader_parameters` rollout switch (off by default), a SQL query in
  an artifact's `queries.json` can declare typed `parameters` in the certified
  query format, with relative date defaults and bounds (`"today"`,
  `{"days_ago": N}`), and use `$from` / `$to` in its SQL. The published numbers
  use the defaults; `<agnes-time-filter>` gains a *Custom range* (From/To with
  Apply) and `scope="report"` for one period across the whole report, and each
  choice re-runs the query as a filtered run under the reader's own access
  (viewer mode) or the data identity (shared mode), with the filtered-run
  cache, lease and budgets. Values are typed, bounded and bound as literals, so
  a malformed or out-of-range value answers `422`. Year over year is written
  with `date_add($from, INTERVAL '-1 year')`. Also `Agnes.run(name, {params})`,
  `agnes artifact query --param`, MCP `artifact_query(params=...)`. See
  `docs/artifacts.md` → *Reader parameters of SQL entries*. (#5400)
