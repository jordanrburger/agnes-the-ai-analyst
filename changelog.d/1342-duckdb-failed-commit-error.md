### Fixed
- **On the DuckDB app-state backend, a write whose commit fails now reports
  the real error.** Device-token creation, OAuth token issuance and
  revocation, source-connection writes, Telegram linking, marketplace plugin
  refresh, usage reset, vault writes and four schema migration steps used to
  replace a commit-time conflict (for example a duplicate key written by a
  concurrent request) with "cannot rollback - no transaction is active".
  Nothing was committed either way; only the reported error changes.
