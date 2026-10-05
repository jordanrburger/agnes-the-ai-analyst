### Fixed
- **A query could hide a table reference from the `/api/query` access checks.**
  The checks split a statement into code, string literals and comments with
  their own scanner, which disagreed with DuckDB in a few places: it opened a
  `$$` string after an identifier ending in `$$`, kept a `--` comment open
  past a carriage return, read backticks as quotes although DuckDB does not,
  and ignored how DuckDB treats Unicode space characters. The internal-tables
  check used separate regular expressions with similar gaps. Both now read
  SQL through one lexer that follows DuckDB's rules, so the checks see the
  same table references DuckDB runs. A statement whose backticks DuckDB and a
  backtick-quoting engine such as BigQuery would read differently is now
  refused with a 400.
