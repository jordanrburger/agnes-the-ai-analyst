### Changed
- **Lists mark only the rows that need attention.** Settled rows (a ready MCP source or a check that got through, an
  enabled semantic source, a connected Library item, a finished extraction or improvement job, a SharePoint connection
  that has not run yet, a published news version, an active token, a given workflow consent, a resolved semantic-layer
  feedback item) no longer carry a status mark, so a failed, disabled, revoked, expired or waiting row stands out.
  A synced semantic source shows only its sync time, and an artifact's versions table drops its State column, which
  read "Live" on every row. The semantic-layer coverage grid, a workflow's readiness checklist and the store
  submissions queue keep a mark on every row, because comparing every row's state is their job.
