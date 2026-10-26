### Added
- **Access-policy previews of a live BigQuery table run on BigQuery.** Behind
  the new `access_policy_native_preview` rollout switch (off by default), the
  single-persona preview, the per-group sweep and the persona matrix of a
  `query_mode='remote'` BigQuery table execute the transpiled policy on
  BigQuery with the persona's identity bound as query parameters, instead of
  pulling the table through the server's local BigQuery extension (minutes,
  then `policy_preview_failed`, on a large table). Row counts are exact over
  the whole table; the before/after sample reads one `TABLESAMPLE SYSTEM`
  window and feeds the same rows to every persona. Each call is dry-run first
  and refused with `422 policy_preview_too_expensive` or
  `422 policy_preview_too_many_personas` past the new live settings
  `access_policies.native_preview_max_bytes` (default 10 GiB) and
  `access_policies.native_preview_max_personas` (default 10). The response
  and `agnes admin table-policy preview` report `native_execution`: the
  estimate, bytes billed and BigQuery job ids. See
  `docs/table-access-policies.md` → *Native previews on BigQuery*. (#5288)
