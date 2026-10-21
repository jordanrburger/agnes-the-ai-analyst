### Changed

- `/admin/data-sources` now renders the React page. It shows source cards with each source's status and pipeline and a docked detail panel. Its Add source wizard covers Keboola, BigQuery, Snowflake and Databricks (connect, choose tables, bundle them into data packages, share the packages with groups) and points to CSV/files and Jira. SharePoint has its own connect → scope → share flow, which a SharePoint source's detail panel also opens to add scopes or edit sharing. The previous page stays available at `/_legacy/admin/data-sources`.
