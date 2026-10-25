### Fixed
- **A dry run on a query that names an unknown column or table now quotes
  the query as written.** `POST /api/query` with `dry_run: true`
  (`agnes query --dry-run`, the MCP `query` tool with `dry_run`) quoted an
  internal `EXPLAIN` prefix in the error's `LINE 1:` context and pointed the
  caret at the wrong character; it now answers the real run's status and body
  for errors found while the query is parsed and bound. A query on a built-in
  table such as `agnes_audit` or `agnes_sessions` and the local MCP `query`
  tool on synced data no longer quote their internal wrapper query in an
  error either, and the semantic layer health check's "metric fails to
  execute" finding no longer shows the `EXPLAIN` prefix.
