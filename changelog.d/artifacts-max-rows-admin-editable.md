### Fixed
- **An admin can raise the artifact live-data row cap without editing
  `instance.yaml`.** `artifacts.limits.max_rows_per_query` (1 to 50000) and
  `artifacts.limits.max_result_bytes` (64 KiB to 64 MiB) are now editable in
  `/admin/server-config` and through `agnes admin config apply`; both were
  refused with a 422 before. A save applies to the next query without a
  restart. `docs/artifacts.md` now lists exactly which artifact limits are
  editable there.
