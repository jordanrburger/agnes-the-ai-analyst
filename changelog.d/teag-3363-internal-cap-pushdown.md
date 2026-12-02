### Fixed
- **A time range or a person filter now lets a query over a large built-in table run.** A query on
  `agnes_sessions_everyone`, `agnes_turns`, `agnes_telemetry` or another built-in table copied every readable row
  before applying its `WHERE`, so once a table held more than 1,000,000 rows every query on it was refused. The row
  limit now counts only the rows a `WHERE` keeps through a time range or an `=`/`IN` on a text column, and a query
  still over it is told which filter to add.
