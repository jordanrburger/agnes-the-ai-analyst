### Added

- `agnes telemetry enable` configures Claude Code and Codex to send their sessions (prompts, answers, tool calls and token counts) to this server; `status`, `disable` and `headers` complete it. Claude Code gets the token through a helper command; Codex keeps it in its config file with owner-only permissions. A new `POST /auth/tokens/telemetry` mints the never-expiring, telemetry-only token from the CLI's login, replacing the earlier token for the same device.
- `agnes update` keeps the telemetry settings in place and reports drift as a warning; `agnes doctor` shows the telemetry setup in its bundle.
- An administrator guide for managed machines (`docs/session-telemetry-managed-machines.md`) and a user page, Sending your Claude Code and Codex sessions.
