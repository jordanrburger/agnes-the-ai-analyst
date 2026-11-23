### Fixed
- **A filter on a Live (remote) Keboola table is applied to the column it names.**
  A `WHERE` combined with a `SELECT` that named fewer columns than the table
  has (including `COUNT(*)`) was pushed to Keboola against the wrong column,
  so it returned 0 rows with no error, or a "Numeric value ... is not
  recognized" error. Agnes now applies the filter itself after reading the
  rows, so the result is correct. The cost is that a filtered query reads the
  selected columns of the whole table before filtering, which is slow on large
  tables; take a snapshot or use a materialized table for those. The view is
  rewritten the next time the source's extract runs.
