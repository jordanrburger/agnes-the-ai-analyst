### Fixed
- **A table name rejected at registration now says which rule it broke, and which
  field to change.** `POST /api/admin/register-table` derives a DuckDB view name
  from `name`, so that name has to start with a letter or underscore — but the 422
  read "use only letters, digits, and underscores", which a name like
  `01_management_dashboard` already satisfies. It named neither the rule that was
  actually broken nor the field to move, and read literally it says the table
  cannot be ingested at all. It can: the source-side fields are validated
  separately and do accept a leading digit, so only the registration name has to
  change. A publisher that aborts a whole package on a 422 it cannot resolve turns
  one such table into every table in the package failing together. The message now
  states the leading-character rule and points at `source_table`, and mentions
  `bq_fqn` only for a BigQuery registration — the check runs for every source type,
  and `bq_fqn` is refused outright for the others.
