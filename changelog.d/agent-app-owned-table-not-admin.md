### Fixed
- **A data app's owner is no longer told that creating their app's own table needs an admin.**
  The chat agent read "registering a table is an admin action" as covering a table declared
  in the app's `agnes-config/tables.json` and refused to do it. The agent's instructions now
  say an app-owned table is created by the owner at deploy, and only registering an upstream
  source table is the admin action. A `tables.json` whose top level is not
  `{"tables": {...}}` now gets a deploy error that names the expected layout, so it is fixed
  in one redeploy.
