### Fixed
- **A query on a collection table while its file is being re-uploaded no longer shows a server file
  path or a misleading permission error.** In that window `POST /api/query` could answer with
  DuckDB's raw `IO Error` naming the parquet path on the server, then a 403 telling the table's owner
  to ask an admin for access. It now answers 400 with a plain "not ready to query yet, try again
  shortly" message until the new data is queryable; a caller who cannot read the collection still
  gets the usual 403. A missing data file no longer puts its server path in the error for any table,
  including while a collection is being deleted.
