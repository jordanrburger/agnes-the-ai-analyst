### Changed
- **Exact Keboola decimals now cover incremental tables.** With the
  `keboola_exact_decimals` switch on, incremental Keboola tables store numeric
  columns that declare a precision and scale as exact decimals, so 19-digit keys
  keep every digit through merges. Turning the switch on or off downloads each
  incremental table in full once on its next sync (`max_history_days` is
  ignored for that download) and rewrites it with the new column types; if that
  download fails the previous data stays in place and the next sync tries
  again. An incremental table whose decimal primary key receives a value that
  cannot be stored fails the sync instead of merging. Partitioned tables still
  keep floating-point numbers and log a warning.
