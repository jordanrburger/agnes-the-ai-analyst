### Fixed

- **`agnes update`, `agnes global` and the plugin and MCP steps work on Windows again when Claude Code or Codex
  is installed through npm.** The CLI now launches `claude` and `codex` only from a `.exe`, `.cmd` or `.bat`
  on `PATH`, prefers the native `.exe`, and starts a `.cmd`/`.bat` shim directly. Before, it could pick npm's
  extensionless shell shim and fail with `[WinError 193] %1 is not a valid Win32 application`, and routing the
  `claude.cmd` shim through `cmd /c` broke any call with a quoted argument when the npm folder path had a space.
