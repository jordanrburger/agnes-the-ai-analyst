### Fixed
- **Groups synced from Okta or Microsoft Entra ID are shown by their directory name, not as `okta:<group id>` or `entra:<object id>`.**
  Pages, dialogs, notifications and admin views that name a group now show the group's
  name in the directory, with the configured group prefix left off the same way it is
  for Google groups: Access, users, your profile, the Share dialog and its requests,
  agents and templates, data packages, collections and files, memory and its review,
  the wallet, service accounts, data app collaborators, table policy previews, required
  telemetry and the audit log. Hovering a group on the user list shows its full
  directory name; `agnes admin group list`, `agnes app collaborators ls` and
  `agnes admin telemetry required` show the name next to the key. The stored
  group key is unchanged, so access policies, grants and settings keep working, the
  CLI and MCP tools still accept either the name or the key, and a policy's own SQL
  still names the key. A synced group whose name would read as a built-in group is
  shown with its source, for example "Everyone (Okta)".

### Changed
- **Groups are picked by name where an admin used to type their keys:** the groups a
  table policy mask reveals to, the groups a policy preview runs as, and the
  "Groups that must send session telemetry" and "Groups that keep their own knowledge"
  settings. Each still stores the group's key. In the table policy pickers, typing a
  group's name picks that group instead of storing the typed text, a group is also
  found by its full directory name or its key, groups that share a shown name show
  that name or key underneath, and a key for a group that does not exist yet can
  still be typed. The two settings list the groups that exist, so a group is ticked
  there once it has been created or synced.
- **A group name that two groups share is refused instead of picking one.** Sharing
  through `agnes app share --group`, the MCP sharing tools, an agent's sharing
  setting and the `agnes admin group` and `grant` commands accept a group's ID, its
  key or its shown name; when the name fits more than one group they stop and list
  each group's key and ID. An `agnes` CLI older than this release finds a synced
  group by its shown name or ID, no longer by its key, until it is upgraded.
- **Group pickers list groups in the order of the names they show**, and
  `GET /api/admin/groups` returns each synced group's `directory_name`.
