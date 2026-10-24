### Fixed

- **Claude Code session telemetry no longer stops when the `agnes` CLI cannot start.** `otelHeadersHelper`
  used to run `agnes --profile <profile> telemetry headers`, so a launcher that failed to start (on Windows
  `uv trampoline failed to canonicalize script path` after an install made inside the Claude desktop app,
  Smart App Control blocking the unsigned launcher, or a venv mid-swap during a self-upgrade) silently
  stopped every export. `agnes telemetry enable` and `agnes update` now write the header into
  `telemetry-headers.json` (mode 0600) in the profile's config directory and point `otelHeadersHelper` at a
  small script beside it (`telemetry-headers.cmd` on Windows, `telemetry-headers.sh` elsewhere) that only
  prints that file, or exits 1 with "No Agnes telemetry token for this server on this machine. Run: agnes
  telemetry enable", which Claude Code reports after `otelHeadersHelper failed (OpenTelemetry export headers
  unavailable): exited 1:`. The file is written only from a token stored for the configured server, and only
  while every OTLP endpoint in Claude Code's settings points at that server; otherwise it is removed and the
  `claude-code` row says the token is withheld. A token minted by `agnes telemetry enable --client codex` also
  refreshes an existing file, or reports in a `claude-code` notice why it removed it. `agnes telemetry status`
  reports `claude-code` as `no_token` when the file or the script is missing, unreadable or not executable. `agnes telemetry disable` removes the script and the file, `agnes auth logout` the
  file. Existing setups move to the script on the next `agnes telemetry enable` or `agnes update`.
  `agnes telemetry headers` keeps working for helpers set by hand.
