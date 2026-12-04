### Changed
- **A query that names a BigQuery table by its path runs again while BigQuery passthrough is on.** While some
  BigQuery tables read as each person, a statement such as `SELECT ... FROM project.dataset.table` was refused
  with `passthrough_path_unsupported` even when the table was registered and readable. Agnes now replaces each
  such path with the table's catalog name and runs the statement. A path to an unregistered table, to a table
  you cannot read, to a location two registered tables share or a wildcard is still refused, with the same hint.
- **A `passthrough_path_unsupported` refusal says which rule fired.** The response detail and the query audit
  row carry `variant`, a short code such as `catalog_names` or `pipe_syntax`. The audit row records
  `credential: delegated` only for a statement bound for the per-person read, and `rewritten_paths` when
  paths were replaced.
