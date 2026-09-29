### Changed
- **`agnes admin sharepoint acl map-site-group` now says which site group holds
  the Agnes group the server rejected.** The endpoint re-validates the whole
  map, so a site group still mapped to an Agnes group that has since been
  deleted made every later call fail with a bare `Error (400):
  invalid_group_id`. The error now names that site group and prints the
  command that drops it. Because a call changes one site group and the server
  validates the whole map, several stale entries cannot be dropped one call at
  a time, so then it points at the "Map site groups…" form in Admin > Data
  sources, which saves the whole map in one request. A mistyped `--group` is
  blamed on the flag, with a pointer to `agnes admin group list --json` for
  the ids.
