### Fixed
- **A string literal or SQL comment matching a registered remote table's name
  no longer gets rewritten to that table's BigQuery/Databricks-native path.**
  Example: `SELECT 'unit_economics' AS tag FROM unit_economics` used to
  rewrite the literal too, silently breaking any downstream comparison
  against that value. The bare-name rewriter now matches against a
  literal/comment-masked copy of the SQL and splices replacements into the
  original text by position, instead of scanning the raw SQL text directly.
