### Fixed
- **A query no longer fails with `schema "keboola" does not exist` while a
  Keboola materialized table publishes.** Registering the table now replaces
  `extract.duckdb` atomically instead of writing it in place, so readers keep
  the previous file and a reader no longer makes the registration fail.
- **A scheduled `on_change` sync can now skip an unchanged Keboola table in a
  linked bucket.** Such tables are aliases that carry their source table's
  import date, so they pass the same freshness check as any other table
  instead of being exported on every sync cycle. Filtered aliases are still
  exported every cycle.
