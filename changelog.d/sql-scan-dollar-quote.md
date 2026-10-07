### Added
- **A size cap on SQL text.** `POST /api/query`, `POST /api/query/hybrid`,
  the `where` and `from_query` of `POST /api/v2/scan` and
  `/api/v2/scan/estimate`, and access-policy bodies refuse SQL longer than
  `query.max_sql_bytes` (UTF-8 bytes, default 1 MiB) with
  `413 sql_too_long` before parsing it, so one oversized statement cannot
  tie up the server. Admins change it in `/admin/server-config`; it applies
  without a restart.

### Fixed
- **A query could hide a table reference from the `/api/query` access checks.**
  The checks split a statement into code, string literals and comments with
  their own scanner, which disagreed with DuckDB in a few places: it opened a
  `$$` string after an identifier ending in `$$`, kept a `--` comment open
  past a carriage return, read backticks as quotes although DuckDB does not,
  ignored how DuckDB treats Unicode space characters (including zero-width
  ones), and dropped backslash escaping when an `E'…'` string continues on
  the next line. The internal-tables check used separate regular expressions
  with similar gaps. Both now read SQL through one lexer that follows
  DuckDB's rules, so the checks see the same table references DuckDB runs.
  A statement whose backticks DuckDB and a backtick-quoting engine such as
  BigQuery would read differently is now refused with a 400. This includes a
  backtick-quoted name that contains `'`, `--`, `/*` or `$$` (such as
  `` `a'b` ``), which was accepted before; quote such a name with double
  quotes instead.
- **The query access checks no longer slow down on long input.** They read
  each statement once per request and in linear time, where a long
  dollar-quote tag or a run of zero-width spaces used to take seconds.
