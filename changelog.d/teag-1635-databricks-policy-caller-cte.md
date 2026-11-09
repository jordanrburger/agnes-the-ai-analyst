### Fixed
- **A query on a policied Databricks table can no longer read another table through a CTE of the same name.** When a
  statement touched a table with an access policy, Agnes rewrote every registered Databricks table name in the final
  statement to its physical path, including the names of the caller's own `WITH` blocks. A caller could name a CTE
  after a registered table they had no access to and read that table unfiltered. The policy's own tables are now
  rewritten before the policy is placed into the statement, and the caller's names only from the caller's own grants.
  This covers `agnes query --remote`, `POST /api/query`, snapshots, scans and artifact live data.
- **A Databricks policy reads only its own table and remote Databricks mapping tables.** Any other table in a policy
  body, a qualified path, or a CTE named after a table the body reads now denies the read with `policy_error`. Saving a
  policy on a remote Databricks table fails with `policy_mapping_unreadable` when a mapping table it reads is `local`,
  `materialized` or from another engine, and with `policy_cte_shadows_table` when a CTE is named after a mapping table.
