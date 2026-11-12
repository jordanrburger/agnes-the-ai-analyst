### Fixed
- **A query on a policied Databricks table can no longer read another table through a CTE of the same name.** When a
  statement touched a table with an access policy, Agnes rewrote every registered Databricks table name in the final
  statement to its physical path, including the names of `WITH` blocks. A caller could name a CTE after a registered
  table they had no access to and read that table unfiltered, and a CTE inside the policy could be swapped for a
  physical table, dropping the policy's filter. The policy's own tables are now rewritten before the policy is placed
  into the statement, and after that only real table references are rewritten, from the caller's own grants. This
  covers `agnes query --remote`, `POST /api/query`, snapshots, scans and artifact live data.
- **A remote Databricks query can no longer reach an unregistered table by reusing a CTE name outside that CTE.** The
  Databricks check treated a name as a CTE anywhere in the statement once any `WITH` block defined it, so a reference
  outside that block reached the warehouse without a registration or grant check. Each reference is now checked in its
  own scope.
- **A Databricks policy reads only its own table and remote Databricks mapping tables.** Any other table in a policy
  body, a schema-qualified table, or a CTE named after a table the body reads now denies the read with
  `policy_error`. Saving a policy on a remote Databricks table fails with `policy_mapping_unreadable` when a mapping
  table it reads is `local`, `materialized`, from another engine or registered twice, with `policy_cte_shadows_table`
  when a CTE is named after a mapping table, and with `policy_qualified_table_reference` for a schema-qualified table.
