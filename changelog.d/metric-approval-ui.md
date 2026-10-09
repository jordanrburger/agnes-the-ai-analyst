### Added
- **A Metric approvals page.** `/metric-approvals` lists the metrics you own (or every
  metric you can read) with their approval state, and opens a panel where the owner or an
  admin reviews the contract next to the canonical SQL, approves it, or revokes it; an
  admin assigns or removes the owner there. `GET /api/metric-approvals`,
  `agnes admin metrics approvals` and the read-only `metric_approvals_list` tool list the
  same rows with what the caller may do to each. A metric's detail on the Definitions
  page links to its approval. Needs the Postgres app-state backend.
