### Fixed
- **A report number computed without an input column is no longer shown as verified.**
  When a column of a certified query's MCP input is missing in every row of a reader's
  answer, an Artifact keeps the rows but marks them `unverified` (`input_column_missing`)
  and names the column (`verification.missing_columns` in `/data`, refresh answers, REST,
  MCP and the CLI, plus the reader status bar and the numbers page). Results cached by an
  earlier version are computed again.
