### Fixed
- **A shared artifact query whose run failed with no earlier result now shows
  its own error.** While any BigQuery table reads as each person, readers of
  such a query got a `403 passthrough_path_unsupported` about a missing record
  of its BigQuery tables, and the data listing marked it withheld with no
  error, even though the run had simply failed (for example a BigQuery
  timeout). The failed run now records the tables its dry run listed, so
  readers, the data listing and a throttled refresh show the error unless one
  of those tables reads as each person. A query that still holds rows from an
  earlier success is checked as before.
