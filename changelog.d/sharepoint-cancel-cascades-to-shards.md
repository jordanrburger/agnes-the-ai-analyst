### Fixed
- **Cancelling a sharded SharePoint crawl now also cancels its shard jobs.**
  "Cancel run" (`POST /api/admin/sharepoint/extraction/runs/{run_id}/cancel`,
  `agnes admin sharepoint runs cancel`) closed only the parent run. A shard
  stuck inside one file kept its job `running`, and every later crawl of that
  connection was refused as "previous run still draining", including crawls
  triggered by change notifications, until the worker was restarted. The
  cancel now also force-finalizes the run's queued and running shard jobs
  and closes their open run rows, leaving other runs' shards untouched.
