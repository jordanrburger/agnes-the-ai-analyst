### Added

- **See who stopped sending session telemetry.** With the new `quiet_telemetry`
  switch on, the Telemetry admin page lists, under **Telemetry gone quiet**, the
  people who hold a telemetry token, used the instance in the last 24 hours
  (their CLI token was used or a session was uploaded) and from whom no Claude
  Code or Codex telemetry arrived in that time, for example because the
  telemetry header helper cannot start on their machine. `agnes telemetry
  status` shows each person when their telemetry last arrived
  (`last received: <time>` or `never`) and warns when it went quiet. Also
  `agnes admin telemetry quiet`, `GET /api/admin/telemetry/quiet`,
  `GET /api/me/telemetry` and the MCP tools `admin_telemetry_quiet` and
  `telemetry_status`. The window is `session_telemetry.quiet_after_hours`.
  Off by default; Postgres only.
