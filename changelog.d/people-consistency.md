### Changed
- **People, Directory and Capabilities answer alike on REST, the CLI and MCP.** Every
  refusal carries a readable `message` next to its `error` code, and the CLI and the MCP tools
  show that message instead of a raw status line. Reporting a wrong directory entry twice returns
  your open report, and a manager must be an email address. `agnes directory
  person|unit|units|search|capabilities` end with `source: server`. The MCP tool `directory_unit` takes
  `unit`, `directory_correction_report` takes `email`, and admins get `admin_directory_corrections`,
  `admin_directory_correction_decide` and `admin_directory_orphans`. `GET /api/directory/unit` now
  answers `direct_members` and `direct_member_count` next to `member_count`, a Capability's
  `confirmed_by_holder_at` is `holder_agreed_at`, and with the People section off
  `GET /api/directory/person` is exactly what it was before it.
