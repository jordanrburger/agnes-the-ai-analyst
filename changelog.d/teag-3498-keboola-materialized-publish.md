### Fixed
- **A query no longer fails with `schema "keboola" does not exist` while a
  Keboola materialized table publishes.** Registering the table now replaces
  `extract.duckdb` atomically instead of writing it in place, so readers keep
  the previous file and a reader no longer makes the registration fail.
- **An `on_change` Keboola table in a linked bucket is re-exported only when
  its data changed.** Its alias tables carry the source table's import date,
  so they are now checked like any other table instead of being exported on
  every sync cycle.
