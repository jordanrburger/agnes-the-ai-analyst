### Fixed
- **Editing a BigQuery table's description no longer rebuilds the whole
  BigQuery extract.** `PUT /api/admin/registry/{id}` now schedules the
  registry-wide rebuild only when the edit changes a field the rebuild reads
  (`name`, `bucket`, `source_table`, `bq_fqn`, `query_mode`, `source_type`);
  description, schedule, docs and access-policy edits skip it. On a registry
  with hundreds of remote BigQuery tables each rebuild takes minutes, and a
  burst of description edits used to run one per edit back to back. To retry
  a failed rebuild without changing anything, use
  `POST /api/admin/registry/rebuild`.
- **A burst of BigQuery register/update requests on a single-process
  instance runs at most one rebuild plus one follow-up**, instead of one
  rebuild per request. A request that arrives while a rebuild is running
  returns at once and is covered by the follow-up pass, which reads the
  registry after its write; a register in that window answers `202`. A
  register that exceeds its synchronous budget no longer schedules a second
  rebuild behind the one still running.
