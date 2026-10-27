### Fixed
- **An optional grant to your group no longer claims your admin requires it.**
  Under automatic stack membership, `remove` on an optional data package,
  memory domain or recipe granted to your group now answers reason
  `admin_only` with the label `Granted to your group`, instead of
  `required_by_admin` / `Required by your admin`. This shows in
  `GET /api/library`, `DELETE /api/library/{kind}/{item_id}/membership`, the
  `library_remove` MCP tool, and `agnes library remove` / `agnes library show --json`.
  A required grant keeps `required_by_admin`.
