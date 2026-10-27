### Added
- **Keboola numeric keys keep every digit.** Behind the `keboola_exact_decimals`
  switch (off by default, `features.keboola_exact_decimals` in
  `/admin/server-config`), a Keboola NUMBER, NUMERIC or DECIMAL column whose
  Storage metadata declares a precision and scale (up to 38 digits) is stored as
  an exact decimal instead of a floating-point number, so a 19-digit key such as
  `1234567890123456789` is no longer rounded to `1234567890123456768`. It applies
  to tables that are re-extracted in full on each sync; incremental and
  partitioned tables keep their current behavior. A column without usable
  precision metadata keeps its current type and the sync logs one warning per
  table naming it. Turning the switch on or off re-extracts each Keboola table
  on its next scheduled sync. Exact decimal columns come back as strings in JSON query results, as
  DECIMAL columns already do.
