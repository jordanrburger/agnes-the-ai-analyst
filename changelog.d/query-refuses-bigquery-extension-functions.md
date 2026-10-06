### Fixed
- **`/api/query` and `--from-query` snapshots refuse every BigQuery
  extension function**, for admins too: `bigquery_scan`, `bigquery_execute`,
  `bigquery_jobs` and any other `bigquery_*` call now answer `400` like
  `bigquery_query` always did. They ran under the service identity, outside
  the registry and RBAC, and an access-policy body may not call them either.
