### Added
- **Choose where your Claude Code sessions are sent.** With `features.telemetry_opt_in` on, `agnes telemetry
  enable --mode opt-in` sets up session telemetry switched off, and `agnes telemetry on` turns it on for the folder
  you run it in (written as `AGNES_TELEMETRY=on` into that folder's `.claude/settings.local.json`), or for every
  session with `--everywhere`. In the default mode, `agnes telemetry off` keeps one folder out. `agnes telemetry
  status` shows whether sessions started in the current folder are sent. A person whose group must send session
  telemetry keeps sending from every folder (`AGNES_TELEMETRY` is ignored for them), and Codex, which has no per-folder switch, is not set up in opt-in mode.
  Off: nothing changes. See [Sending your Claude Code and Codex sessions](/documentation/session-telemetry).
