### Fixed
- **Sharing live data over a table that is not in the table catalog is now
  refused at publish.** Creating, publishing or switching a `shared` artifact
  whose query names a table with no table registry row (for example a synced
  local table nobody registered) used to succeed with only a row-check warning,
  and every reader then got a per-query error. It is now refused with `409
  identity_cannot_read`, the table marked `(not in the table catalog)`, for
  every backing account including admins. CTE names, table functions and
  `VALUES` lists still pass; artifacts already published are not re-checked.
  Artifact Publisher plugin 1.17.1 documents it (TEAG-3252).
