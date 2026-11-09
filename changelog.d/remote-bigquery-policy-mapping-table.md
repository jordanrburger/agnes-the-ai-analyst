### Fixed
- **A policy on a remote BigQuery table that reads a mapping table now works for every reader.** A policy shaped
  `WHERE account_id IN (SELECT account_id FROM <mapping table> WHERE ... $user_email ...)` saved fine, but every
  non-admin read of the table then failed with `passthrough_path_unsupported` ("Agnes could not read which tables this
  statement names"). The mapping table, a registered remote BigQuery table, now reaches BigQuery by its physical path,
  and the reader still needs no grant on it. This covers `agnes query --remote`, `POST /api/query`, snapshots, data
  previews and artifact live data. A name in a policy that is not a registered remote BigQuery table still denies the
  read.
- **A mapping table BigQuery cannot read is refused when the policy is saved.** Saving a policy on a remote BigQuery
  table now fails with `policy_mapping_unreadable` when the mapping table it reads is not a remote BigQuery table
  (`local`, `materialized` or another engine) or reads BigQuery in a different enforcement mode (service or
  passthrough). The message names the mapping table and what to change. Before, such a policy saved and then denied
  every read.
