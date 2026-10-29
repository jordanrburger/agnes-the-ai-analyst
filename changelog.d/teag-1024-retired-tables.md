### Added
- **A retired table says where its data went instead of "not in your stack".** An admin marks a
  registered table retired, with an optional successor and a short note (`agnes admin update-table
  <id> --retire --replaced-by <id> --retired-note "..."`, `PUT /api/admin/registry/{id}`, or the
  Retirement section of the table's Edit panel; `--unretire` restores it). Every read of it (query,
  describe, sample, snapshot, download, the catalog table page, metrics, MCP tools) answers
  "Table '<id>' was retired; use '<successor>' instead." plus the note, before any stack check.
  The successor is named only to callers who can read it. Admins reading with full access keep
  reading the table. The catalog hides it from everyone else, labels it for admins, and shows on
  the successor what it replaces. Behind the `table_retirement` switch, off by default; Postgres only.
