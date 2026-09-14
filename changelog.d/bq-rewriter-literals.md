### Fixed
- **A string literal or SQL comment matching a registered remote table's name
  no longer gets rewritten to that table's BigQuery/Databricks-native path.**
  Example: `SELECT 'unit_economics' AS tag FROM unit_economics` used to
  rewrite the literal too, silently breaking any downstream comparison
  against that value. Single-, double- and triple-quoted literals and `--`,
  `#` (BigQuery) and block comments are now left alone, following each
  engine's own quoting rules.
