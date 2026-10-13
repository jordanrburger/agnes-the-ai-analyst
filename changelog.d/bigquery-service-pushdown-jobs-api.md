### Changed
- A BigQuery query that Agnes runs under its own service identity now goes through the BigQuery jobs API with the scan cap set on the job itself, carries cost-attribution labels and a job id in the audit record, and reports the bytes the job actually processed (`bytes_scanned_basis: job`) instead of the dry-run estimate. The dry-run still runs first: it is how Agnes learns which tables a statement reads before sending it under the service identity.
- A query no longer loads the BigQuery DuckDB extension and attaches the remote catalogs unless it executes on them; a local query skips that work entirely.
- The BigQuery client is built once per process instead of on every call.
