### Added
- **Admins can see who in a required-telemetry group is not sending sessions.** `GET /api/admin/telemetry/required`
  (`agnes admin telemetry required`, MCP `admin_telemetry_required`) lists the active members of the groups named by
  `session_telemetry.required_for_groups` with when their last telemetry session arrived and whether they hold a
  telemetry token, and marks a member stale when no session arrived within `stale_after_days` (default 7). Stale
  members come first; a group name the instance does not have is listed as not found. Postgres-only.
