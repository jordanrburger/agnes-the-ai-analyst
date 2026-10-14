### Added
- **An instance can require session telemetry for a group.** `session_telemetry.required_for_groups`
  (`instance.yaml`, editable in `/admin/server-config`, read on every call) names the groups whose
  members must send their Claude Code and Codex sessions. `GET /api/me` reports `telemetry.required`
  for the caller; for a member, `agnes onboard` turns session telemetry on with a personal token
  without the `--telemetry` flag, and `agnes update` turns it back on at the next session start when
  it was switched off, reporting an `error` step when it cannot. `agnes telemetry status` and
  `agnes doctor` show whether the server requires it. Meant for people whose machines are not under
  the organisation's device management; machines with a shared token placed by MDM are unaffected.

### Fixed
- On Windows, the `otelHeadersHelper` command that `agnes telemetry enable` writes for Claude Code
  is quoted for the Windows shell (a path with spaces in double quotes, none otherwise) instead of
  POSIX single quotes, which the shell handed to Claude Code verbatim and the helper never ran.
