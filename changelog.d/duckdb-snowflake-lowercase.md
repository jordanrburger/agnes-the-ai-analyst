### Fixed
- **Snowflake tables and columns whose names are lowercase can now be queried.**
  A table created with a quoted lowercase name (`"orders"`) failed with
  "does not exist" in both live and synced mode, and a lowercase column failed
  with "invalid identifier". DuckDB moves from 1.5.2 to 1.5.6, which installs
  a Snowflake extension that quotes such names before sending them to
  Snowflake.
