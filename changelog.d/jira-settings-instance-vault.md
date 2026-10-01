### Added
- **Jira is configured from the admin UI, with no `JIRA_*` environment variables
  required.** Its settings (`jira.domain`, `jira.email`, `jira.cloud_id`,
  `jira.refresh_fields`, `jira.org_detail_fields`) are a new editable `jira`
  section in `/admin/server-config`, and its two secrets, the API token and the
  webhook secret, are stored encrypted in the server vault through the new Jira
  secrets card, `PUT|DELETE /api/admin/jira-secrets/{name}` or
  `agnes admin jira-secret set|clear`. `agnes admin jira-secret status` (and
  `GET /api/admin/jira-secrets`) shows where each value comes from, never the
  value. Everything is read on every call, so a change needs no restart.

### Changed
- **The legacy `JIRA_*` environment variables are now only a fallback.** A value
  in `instance.yaml` or the vault wins; `JIRA_DOMAIN`, `JIRA_EMAIL`,
  `JIRA_CLOUD_ID`, `JIRA_REFRESH_FIELDS`, `JIRA_ORG_DETAIL_FIELDS`,
  `JIRA_API_TOKEN` and `JIRA_WEBHOOK_SECRET` are read only while no such value
  exists. Existing instances keep working unchanged; the `jira` section in
  `/admin/server-config` shows the value in force, so saving it moves the
  settings off the environment. The fallback will be removed in a later
  release. `JIRA_DATA_DIR` and `JIRA_PARQUET_DIR` stay environment variables.
