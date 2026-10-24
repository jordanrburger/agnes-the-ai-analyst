### Fixed

- **`agnes update`, `agnes global` and the plugin and MCP steps work on Windows again when Claude Code or Codex
  is installed through npm.** The CLI now launches `claude` and `codex` only from a `.exe`, `.cmd` or `.bat`
  on `PATH`, prefers the native `.exe`, and runs a `.cmd`/`.bat` shim through `cmd /c`. Before, it could pick
  npm's extensionless shell shim and fail with `[WinError 193] %1 is not a valid Win32 application`, and Codex
  `.cmd` shims were launched without `cmd /c`.
