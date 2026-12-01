### Fixed
- **Two removed settings are treated as retired.** A leftover `library.auto_share_admin_uploads`
  or `mcp.source_url_runtime_enforce` value in the instance configuration (both were already
  ignored) is now reported under `hidden_retired_keys` by `GET /api/admin/server-config/overlay`
  instead of looking like a live setting; remove it with an explicit `null` patch.
