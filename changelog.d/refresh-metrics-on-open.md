### Added
- **Refresh on open for verified numbers.** A metric's owner or an admin can switch on *Refresh when a reader opens a report* (metric catalog, `agnes admin metrics policy <id> --refresh-on-open`, `PUT /api/metric-approvals/{id}/policy`). When a signed-in reader opens a `shared` report, the helper asks the server to refresh only the verified-metric entries whose approval is current, whose metric has the switch on and whose own snapshot is older than the report's refresh interval; free-SQL entries are never refreshed this way. The policy is live, sits outside the definition hash (switching it never changes an approval or a verified number), is checked again when the worker runs, and every entry run counts toward the report's daily refresh limit. The manifest carries a per-entry `auto_refresh_due` flag and `metric_get` shows `refresh_on_open` in the approval block.

### Internal
- Migration `0258_metric_execution_policy` adds the Postgres-only `metric_execution_policies` table.
