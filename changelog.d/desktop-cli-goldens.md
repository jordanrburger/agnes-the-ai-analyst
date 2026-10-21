### Internal

- A contract test between the CLI and the macOS desktop app: every `--json` command the desktop runs is executed against a real Postgres-backed app, its output is compared to a recorded golden under `tests/fixtures/desktop_cli/`, and the desktop's test suite decodes each golden through the production client with the recorded arguments, so a change to that output fails CI on Linux and on macOS instead of in the shipped app.
