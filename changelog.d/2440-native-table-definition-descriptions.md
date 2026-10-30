### Changed
- **Pushing column metadata to Keboola now writes the column descriptions into the table definition.**
  `POST /api/admin/metadata/{table_id}/push` sends them through
  `PUT /v2/storage/branch/default/tables/{id}/definition` in one storage job per table, marked as
  user-authored so the next Output Mapping run keeps them, instead of creating `KBC.description`
  metadata rows that outranked later UI edits. The Keboola base type is no longer pushed for a typed
  table; a non-typed table still gets it as column metadata.
- **Column types of a typed Keboola table are read from its definition.** Parquet schemas, pandas
  dtypes and date columns follow `definition.columns[]` and the base type, so they stay correct after
  a table swap; a non-typed table keeps reading `KBC.datatype.*` from the column metadata.
