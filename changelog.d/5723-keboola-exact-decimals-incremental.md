### Fixed
- **Keboola numeric keys keep every digit.** A Keboola NUMBER, NUMERIC or
  DECIMAL column whose Storage metadata declares a precision and scale (up to 38
  digits) is now stored as an exact decimal instead of a floating-point number,
  so a 19-digit key such as `1234567890123456789` is no longer rounded to
  `1234567890123456768`. This covers tables downloaded in full and incremental
  tables. After the upgrade every Keboola table is re-extracted once on its
  next scheduled sync, and an incremental table whose stored numeric columns
  change type is downloaded in full once (`max_history_days` is ignored for
  that download); if that download fails the previous data stays in place and
  the next sync tries again. An incremental sync whose Storage column metadata
  is unavailable now fails and retries instead of merging untyped data. An incremental table whose decimal primary key
  receives a value that cannot be stored fails the sync instead of publishing
  it. A column without usable precision metadata keeps its type and the sync
  logs one warning per table naming it. Exact decimal columns come back as
  strings in JSON query results, as DECIMAL columns already do. Partitioned
  tables still keep floating-point numbers and log a warning (follow-up in
  #5723).
