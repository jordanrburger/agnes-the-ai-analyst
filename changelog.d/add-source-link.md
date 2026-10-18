### Fixed
- **A link that names a source opens that source's form in Add data.** `/admin/data-sources?add=<type>` opened the
  Keboola form whatever the type, so the empty chat's "Connect BigQuery", "Connect Snowflake" and "Connect
  Databricks" landed on Keboola. The drawer now opens on the named source (`keboola`, `bigquery`, `snowflake`,
  `databricks`, `jira`, `local`), `sharepoint` opens the SharePoint wizard, and `?add=1` or an unknown type keeps
  the Keboola form as before.
