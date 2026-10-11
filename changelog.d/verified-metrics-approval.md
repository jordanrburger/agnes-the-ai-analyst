### Added
- **Metrics can be approved.** An admin assigns a metric an owner
  (`agnes admin metrics owner`), and the owner or an admin approves it under an
  explicit contract: the table, the aggregate, the filters that always apply, and the
  breakdowns and time grains allowed (`agnes admin metrics approval-preview`,
  `approve`, `revoke`). The approval lapses on its own when the metric's definition
  changes. `GET /api/metrics/{id}`, the `metric_get` tool and `agnes catalog --metrics
  --show` now report an `approval` state (`approved`, `lapsed`, `none`). Needs the
  Postgres app-state backend; the first step of verified numbers, with no query
  endpoint yet.
