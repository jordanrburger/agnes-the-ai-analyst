### Fixed
- **Two removed settings are reported as retired.** A leftover `library.auto_share_admin_uploads`
  or `mcp.source_url_runtime_enforce` value in the instance configuration is now listed as a
  retired key in Server config (it was already ignored), so it can be removed with `null` and no
  longer looks like a live setting.
