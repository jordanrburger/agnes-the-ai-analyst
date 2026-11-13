### Fixed
- **A BigQuery service account key stored as `BIGQUERY_SERVICE_ACCOUNT_JSON` now
  applies to every BigQuery call Agnes makes under its own service identity on a
  Google Cloud VM**, unless `GOOGLE_APPLICATION_CREDENTIALS` or a `BIGQUERY_SERVICE_ACCOUNT_JSON`
  environment variable is set; per-user
  delegated access is unchanged. Remote queries, dry runs,
  access checks and the table registration precheck used the VM's own service
  account even when the key was set, while extraction and the DuckDB path used the
  key, so part of the queries ran under a second identity. Both paths now take
  `GOOGLE_APPLICATION_CREDENTIALS` first, then the stored key, and only then the
  VM's identity or other Application Default Credentials.
