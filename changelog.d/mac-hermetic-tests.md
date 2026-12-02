### Fixed
- **Signed links to session files download on a macOS host.** The outputs
  check that re-reads an opened file's real path used only `/proc/self/fd`,
  which macOS lacks, so every signed link answered 404 there; it now also
  asks the kernel through `F_GETPATH` and still refuses when neither exists.

### Internal
- Tests that went red on a developer Mac run there: the hooks tests no longer
  read the developer's own Agnes CLI config, the audit-log migration test
  opens DuckDB pinned to UTC like the app, and the fetch tests run the real
  SQL child without OS resource limits where the host cannot set them.
