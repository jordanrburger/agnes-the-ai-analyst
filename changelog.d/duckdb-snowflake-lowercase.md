### Fixed
- **Snowflake tables and columns whose names are lowercase can now be queried.**
  A table created with a quoted lowercase name (`"orders"`) failed with
  "does not exist" in both live and synced mode, and a lowercase column failed
  with "invalid identifier". DuckDB moves from 1.5.2 to 1.5.6, which installs
  a Snowflake extension that quotes such names before sending them to
  Snowflake.

### Changed
- **`json_group_object` is refused in SQL queries.** DuckDB 1.5.6 rebuilt it as a
  macro that calls `error()`, a function the query gate refuses, so the gate now
  refuses `json_group_object` too. `to_json(map(list(key), list(value)))` returns
  the same JSON object and is allowed.
