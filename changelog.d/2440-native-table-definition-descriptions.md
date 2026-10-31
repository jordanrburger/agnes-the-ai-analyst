### Added
- **Switch `features.native_table_definition_push` (off by default) makes the Keboola metadata push write column descriptions into the table definition.**
  With it on, `POST /api/admin/metadata/{table_id}/push` sends them through
  `PUT /v2/storage/branch/default/tables/{id}/definition` in one storage job per table, marked
  user-authored so the next Output Mapping run keeps them, and no longer pushes the base type for a
  typed table. Off, the push posts `KBC.description` and `KBC.datatype.basetype` column metadata as before.

### Changed
- **With `features.native_table_definition_push` on, column types of a typed Keboola table are read
  from its definition.** Parquet schemas, pandas dtypes and date columns follow `definition.columns[]`
  and the base type, so they stay correct after a table swap; a non-typed table, and every table with
  the switch off, keeps reading `KBC.datatype.*` from the column metadata.
