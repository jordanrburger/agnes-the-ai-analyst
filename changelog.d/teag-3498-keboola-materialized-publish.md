### Fixed
- **A query no longer fails with `schema "keboola" does not exist` while a
  Keboola materialized table publishes.** Registering the table now replaces
  `extract.duckdb` atomically instead of writing it in place, so readers keep
  the previous file and a reader no longer makes the registration fail.
