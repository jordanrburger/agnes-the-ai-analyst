### Added
- `agnes onboard` and `agnes init` take `--yes`: never prompt, take the default answer to every question. `agnes onboard --json` and any run without a terminal never prompt either, and the skipped auto-mode trust declaration appears in the JSON report as a `marketplace-trust` step with detail `non-interactive` (a failure to write it is a `warning` step instead of stderr noise).
- `agnes auth login` and `agnes onboard` take `--login-timeout <seconds>` (30 to 3600, default 180) for the browser sign-in wait, and the wait message states the time left.
- `agnes onboard --telemetry` runs the same setup as `agnes telemetry enable` for Claude Code and Codex after sign-in and reports it as `telemetry` steps.
- `agnes auth status` reports `verified` (`true`, `false`, or `null` when the server was unreachable) and says so in text when the stored token was not verified.

### Changed
- `agnes telemetry headers` answers with the stored telemetry token whenever a server is configured and the token belongs to it, even after the CLI login has expired. `agnes auth logout` now revokes the stored telemetry token and removes the local record once the server confirms, so the helper refuses after an explicit logout; if the revoke fails or the record belongs to another server the record is kept, logout warns (naming the other server and `agnes telemetry disable`), and `agnes auth logout --json` reports `telemetry_token` (`none`, `revoked`, `kept_unrevoked` or `kept_other_server`).

### Fixed
- `agnes onboard` no longer exits 0 on a saved token the server rejects: it deletes the rejected `token.json` and signs in again (reported as an `auth` step), or, with `--no-browser`, fails with a failed `auth` step and a hint.
- `agnes onboard` now fails (exit 1, `overall: failed`, a `global` step with status `error` and the stage hint) when `agnes global enable` reports the `mcp` or `mcp_server` stage as `error`, instead of exiting 0 without the MCP entry.
