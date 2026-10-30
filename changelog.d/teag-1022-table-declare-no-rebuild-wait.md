### Fixed
- **Declaring an app-owned table no longer times out while the catalog is being rebuilt.** `agnes app tables
  declare`, `PUT /api/data-apps/{slug}/tables/{table}`, the `data_app_table_declare` MCP tool and the
  `agnes-config/tables.json` step of a deploy used to refresh the master views before answering, under the
  instance-wide rebuild lock, so a declare queued behind any running sync or rebuild and the CLI gave up after
  30 s. They now answer as soon as the declaration is stored with `"rebuild": "pending"`, and a
  `data-app-tables-rebuild` worker job refreshes the view; appends work right away, and
  `agnes app tables show` (and `GET .../tables/{table}`) reports `rebuild: pending` until the table is
  queryable. Table deletes and the append-time refresh no longer wait on the rebuild lock either. The owed
  refresh is recorded on disk and in the job queue, so a restart does not lose it. When an older server is
  slow to answer, `agnes app tables declare` and both MCP declare tools read the table back instead of
  reporting a declaration the server accepted as failed. Deleting the last table of an app on the default
  analytics backend now also drops its stale view.
