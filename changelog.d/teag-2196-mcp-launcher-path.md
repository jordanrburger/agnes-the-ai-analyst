### Fixed
- **The Agnes MCP server in Claude Code and Codex starts again where it was registered as a Python script.** When
  `agnes` was not on PATH, a background update could register the CLI's own `cli/main.py` as the MCP command
  instead of the `agnes` launcher. On Windows that timed out on every connect and opened a window on each
  reconnect. The CLI now registers the launcher of the running install, registers nothing when there is none, and
  the next `agnes update` or `agnes global enable` replaces such an entry.
