### Fixed
- **`agnes update` no longer fails on Windows with "CLI update failed"
  (WinError 206) when the CLI is installed through the Claude desktop app.**
  That install lives under a long packaged-app folder, and the CLI package
  carried the built-in marketplace's deeply nested template files, which pushed
  their paths past Windows' 260-character limit on machines where long paths
  cannot be enabled. The CLI package no longer includes those server-side
  files; the server, which serves the built-in marketplace, is unchanged.
