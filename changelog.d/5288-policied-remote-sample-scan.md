### Added
- **Preview data and `agnes snapshot create` work on a policied live table** once the operator turns on
  `features.access_policy_remote_surfaces` (#5288). `GET /api/v2/sample/{table}` and a `table_id`-shaped
  `POST /api/v2/scan` build their statement and run it through the same policied execution `POST /api/query`
  and `--from-query` use: on BigQuery the policy is transpiled and bound as query parameters and the job
  carries the caller's cost labels and quota; a Databricks row scans through the warehouse (with the Unity
  Catalog attach on); a Snowflake, Keboola or Databricks-with-attach row previews through its server view
  with the policy applied. Both responses carry `row_scope`. `POST /api/v2/scan/estimate` with `from_query`
  now prices that statement, policy-rewritten, instead of the whole table, and `agnes snapshot create <name>
  --from-query … --estimate` prints that estimate instead of silently skipping it. Off (the default), every surface
  behaves as before: a non-admin's preview or snapshot of a policied live table is refused.
