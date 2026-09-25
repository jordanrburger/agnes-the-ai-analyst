### Fixed
- **Three `agnes admin sharepoint` commands no longer stop with `Error (404):
  Page not found`:** `acl map-site-group`, `crawl-config --schedule`, and
  `facts-config` when it sets or clears `--transport`, `--provider`,
  `--vertex-region` or `--cache-user-turn` without `--retry-mode`. Each reads
  the connection first, so it can re-send the setting its PATCH would otherwise
  clear, and that read went to `GET /api/admin/sharepoint/connections/{id}`,
  which no route serves. It now uses `GET /api/admin/source-connections/{id}`.
  Calls that do not read first (`--retry-mode`, `--min-modified`, `--clear`)
  were not affected.

### Internal
- `tests/test_cli_admin_sharepoint_routes.py` runs those commands against the
  real app and fails when any path `cli/commands/admin_sharepoint.py` sends
  matches no route. The existing CLI tests mock the HTTP helpers, so they could
  not see it.
