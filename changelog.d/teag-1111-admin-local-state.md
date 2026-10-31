### Fixed
- **`agnes admin` commands that read the instance database directly now refuse
  to run on a machine that has none**, instead of creating an empty local
  database and reporting a false all-clear. `duplicate-accounts`,
  `metadata-apply`, `break-glass grant-admin` and `grant-super-admin`,
  `metrics export`, `metrics validate`, `metrics import --scope local` and
  `autodoc-tables` exit 1 with a pointer to run them on the Agnes server when
  no Postgres is configured and no `state/system.duckdb` exists. (TEAG-1111)
