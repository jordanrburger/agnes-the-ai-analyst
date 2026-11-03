### Fixed
- **A query error no longer names a table you cannot read.** While a table you
  can read is registered but not yet queryable, for example just after an
  upload, `/api/query` and its dry run now answer that the table is not ready
  instead of DuckDB's `Catalog Error` with a `Did you mean` suggestion drawn
  from the whole catalog. The same suggestion is removed from other query
  errors and the remote sample error for non-admins, and the materialized-table
  hint now only describes tables the caller can read.
