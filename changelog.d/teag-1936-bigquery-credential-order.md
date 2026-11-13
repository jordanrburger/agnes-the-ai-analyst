### Fixed
- **A BigQuery service account key stored as `BIGQUERY_SERVICE_ACCOUNT_JSON` now
  applies to every BigQuery call on a Google Cloud VM.** Remote queries, dry runs,
  access checks and the table registration precheck used the VM's own service
  account even when the key was set, while extraction and the DuckDB path used the
  key, so part of the queries ran under a second identity. All BigQuery traffic
  now resolves credentials in one order: `GOOGLE_APPLICATION_CREDENTIALS`, then the
  stored key, then the VM's identity or other Application Default Credentials.
