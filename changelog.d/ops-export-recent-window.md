### Changed
- The ops export now bounds the detailed recent-row tables (recent LLM calls
  and errors, sessions, audit errors, signals, proposals and memory items) by
  the same `ops_export.window_days` as the daily totals (7 by default, 1 to 90),
  so a first run sends a week of rows rather than everything the 90-day views
  hold. A gap after a successful run still catches up, up to 90 days, and
  `agnes admin ops-export run --days N` still sends older rows on purpose.
  `ops_export.include_recent: false` still skips these tables entirely.
