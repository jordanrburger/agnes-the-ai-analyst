### Fixed
- The first ops export run of an instance now sends the configured
  `ops_export.window_days` (7 by default) of daily totals instead of 90 days,
  so it no longer reads 90 days of daily data before its first push. A gap
  after a successful run still catches up, up to 90 days, and
  `agnes admin ops-export run --days N` still sends older days on purpose.
