### Fixed
- **A dry run on a broken query now answers the same error as the real run.**
  `POST /api/query` with `dry_run: true` (`agnes query --dry-run`, the MCP
  `query` tool with `dry_run`) quoted an internal `EXPLAIN` prefix in the
  `LINE 1:` context and pointed the caret at the wrong character; it now
  returns the real run's status and body. A query on a built-in table such as
  `agnes_audit` or `agnes_sessions` no longer quotes the server's internal
  wrapper query in its error either, nor does the local MCP
  `query` tool on synced data, and the semantic layer health check's
  "metric fails to execute" finding no longer shows the `EXPLAIN` prefix.
