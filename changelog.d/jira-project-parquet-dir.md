### Added
- **`jira.project` setting.** The project key the Jira consistency check limits
  its search to is a new field of the `jira` section in `/admin/server-config`;
  the legacy `JIRA_PROJECT` variable is read only while it is empty.

### Fixed
- **The Jira SLA poll and consistency check use the served parquet location by
  default.** Unset, they now read and write `${DATA_DIR}/extracts/jira/data`,
  where the webhooks write and the catalog serves Jira, instead of a legacy path
  nothing serves, so a deployment no longer needs `JIRA_PARQUET_DIR` to make the
  poll find open tickets. An explicit `JIRA_PARQUET_DIR` still wins.
