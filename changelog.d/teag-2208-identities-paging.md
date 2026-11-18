### Added
- **`agnes admin telemetry identities` shows which identities leave sessions without an account.** Each identity
  now carries `sessions_without_account`, `--without-account` lists only the identities with such sessions, most
  first, and `--all` or `--cursor` walks past one page; the list ends with the total the filters match.
  `GET /api/admin/telemetry/identities` adds `without_account`, `cursor`, `total` and `next_cursor`, and MCP
  `admin_telemetry_identities` takes the same parameters.
