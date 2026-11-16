### Fixed
- **`agnes admin break-glass grant-super-admin` says to run it on the Agnes
  server when started on a laptop**, as `grant-admin` does, instead of failing
  with `internal CLI error (ModuleNotFoundError)` on a CLI-only install.
