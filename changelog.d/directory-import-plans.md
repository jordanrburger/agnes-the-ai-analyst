### Added
- **Directory imports are planned first, then applied, and can be undone.** A plan shows who is added, changed and removed field by
  field, and guards that are always on refuse a file that is empty, removes more than a fifth of the people a source holds, is older than
  the one stored, or has rows without a valid email, until you accept them by code. Every applied import stays in the source's history
  (the last 20), and **Revert** brings the source back to what it held before; removing a source can be reverted too. The web gets a
  four-step import wizard (Upload, Columns, Review, Done) and a per-source History with a Stale badge. The CLI uploads the raw file
  (`agnes admin directory import --mode replace|upsert|delete --columns map.yaml --accept CODE`, `plan show|apply|revert`, `history`,
  `person remove`), and MCP gets `admin_directory_import_plan`, `admin_directory_import_apply`, `admin_directory_import_revert`,
  `admin_directory_import_history`, `admin_directory_import_get`, `admin_directory_sources`, `admin_directory_source_update` and
  `admin_directory_source_remove`. An import that changes nothing still marks the source as fresh, so a nightly identical file never
  shows it as Stale, and a column marked Not imported stays out.
- **A scheduled job can refresh one directory source with a token that can do nothing else.** Mint a service account token with the scope
  `directory-import:<source>` and run `agnes directory import FILE --source <source>`; the guards apply and the import shows in the
  history as a job.

### Changed
- CSV and JSON files are read on the server, not in the browser or the CLI: headers match in any case, a column map can be saved on the
  source, and `unit_path` is split only by its separator, never a single-level `unit`.
- `PUT /api/admin/directory/sources/{source}` is now the shorthand for plan and apply. An import that trips a guard answers `409
  import_guard_not_accepted` (it was `409 directory_import_empty` for an empty file) and `DELETE` on a source answers a `plan_id`.
- In the import wizard, a file whose email column is not recognised opens the Columns step so you can pick it, and **Not imported** keeps a column
  out. **Revert** in History or after an import opens the undo plan for review (who changes, the warnings, an explicit Apply the revert) and says
  when later imports are discarded too; a removed source stays reachable under Removed sources so its removal can be reverted.
