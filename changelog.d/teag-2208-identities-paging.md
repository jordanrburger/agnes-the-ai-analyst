### Added
- **`agnes admin telemetry identities` shows which identities leave sessions unassigned** (behind the
  `telemetry_identity_paging` switch, off by default). Each identity shows its unassigned sessions,
  `--with-unassigned-sessions` lists only the identities that have some, most first, and `--cursor` or `--all`
  read past the first page, which ends with the total. `GET /api/admin/telemetry/identities` adds
  `with_unassigned_sessions`, `cursor`, `unassigned_sessions`, `total` and `next_cursor`, and MCP
  `admin_telemetry_identities` takes the same parameters.
