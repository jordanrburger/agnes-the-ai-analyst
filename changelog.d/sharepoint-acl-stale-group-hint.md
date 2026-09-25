### Changed
- **`agnes admin sharepoint acl map-site-group` now says which site group holds
  the Agnes group the server rejected.** The endpoint re-validates the whole
  map, so a site group still mapped to an Agnes group that has since been
  deleted made every later call fail with a bare `Error (400):
  invalid_group_id`. The error now names that site group and prints the
  command that drops it, and a mistyped `--group` is blamed on the flag
  instead.
