### Fixed
- **The BigQuery-native access-policy preview no longer refuses a view or a
  large table because of its sample.** With `access_policies.native_preview_enabled`
  on, `policy/preview`, `preview-groups` and `preview-matrix` now always return
  the per-persona row counts when the counts alone fit
  `access_policies.native_preview_max_bytes`, and treat sample rows as optional.
  A policy that decides only by identity gets a `row_verdict` (`all_rows` or
  `no_rows`) per persona instead of a sample. A base table gets its block sample
  with the byte limit BigQuery requires for a sampled job, so a table larger than
  the cap no longer fails with `policy_preview_failed`. A view over
  date-partitioned data gets rows from a few random days, found with dry runs
  only. Otherwise the preview returns the counts without sample rows and names
  the reason in `native_execution.sample_skipped_reason`. A table with a row
  access policy, whose dry runs report no bytes, is priced from its size; an
  external table, whose dry runs report 0, is counted with the cap split across
  its jobs and no sample; a table that requires a partition filter, or a view
  over one, is counted over the rows whose partition column is not null
  (`native_execution.count_filter_column`) instead of failing.
  `agnes admin table-policy preview` prints the verdict or the reason. See
  `docs/table-access-policies.md` → *Native previews on BigQuery* (#5288).
