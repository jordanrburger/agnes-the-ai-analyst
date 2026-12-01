### Fixed
- **Database migration no longer stops on the document reader tables.** Copying the state
  to another Postgres database, or from DuckDB, validated and hashed every table by an `id`
  column, which the document reader tables (access, files, workbooks, source collections)
  do not have, so the migration ended with an error after the data was copied. Each table
  now uses its own primary key.
