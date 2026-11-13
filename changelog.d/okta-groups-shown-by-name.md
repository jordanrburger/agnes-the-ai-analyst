### Fixed
- **Groups synced from Okta or Microsoft Entra ID are shown by their directory name, not as `okta:<group id>` or `entra:<object id>`.**
  Pages, dialogs, notifications and admin views that name a group now show the group's
  name in the directory, with the configured group prefix left off the same way it is
  for Google groups: Access, users, your profile, the Share dialog and its requests,
  agents and templates, data packages, collections and files, memory and its review,
  the wallet, service accounts, data app collaborators, table policy previews, required
  telemetry and the audit log. Hovering a group on the user list shows its full
  directory name; `agnes admin groups list`, `agnes data-apps collaborators ls` and
  `agnes admin usage telemetry required` show the name next to the key. The stored
  group key is unchanged, so access policies, grants and settings keep working, the
  CLI and MCP tools still accept either the name or the key, and a policy's own SQL
  still names the key.

### Changed
- **Groups are picked by name where an admin used to type their keys:** the groups a
  table policy mask reveals to, the groups a policy preview runs as, and the
  "Groups that must send session telemetry" and "Groups that keep their own knowledge"
  settings. Each still stores the group's key, and typing a group's name picks that
  group instead of storing the typed text.
