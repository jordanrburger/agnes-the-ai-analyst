### Fixed
- **A filter on a Live (remote) Keboola table is applied to the column it names.**
  A `WHERE` combined with a `SELECT` that named fewer columns than the table
  has, including `COUNT(*)` and a `COUNT(*)` over a `SELECT *` subquery, was
  pushed to Keboola against the wrong column, so it returned 0 rows with no
  error, or a "Numeric value ... is not recognized" error. Agnes now applies
  the filter itself after reading the rows, so the result is correct. The cost
  is that a filtered query reads the selected columns of the whole table
  before filtering, which is slow on a large table; for one, copy it once with
  `agnes snapshot create <name> --from-query "SELECT * FROM <table>"` and
  query the snapshot (a table larger than the 2 GiB default snapshot cap
  cannot be copied this way; register it as materialized instead). The view is rewritten the next time the source's
  extract runs.
