### Fixed
- **Groups synced from Okta or Microsoft Entra ID are shown by their directory name everywhere, not as `okta:<group id>` or `entra:<object id>`.**
  Every page, dialog, notification and admin view that names a group now shows the
  group's name in the directory, with the configured group prefix left off the same
  way it is for Google groups: Access, users, your profile, the Share dialog and its
  requests, agents and templates, data packages, collections and files, memory and
  its review, the wallet, service accounts, data app collaborators, table policies
  and their preview, and required telemetry. Hovering a group on the user list shows
  its full directory name, and `agnes admin groups list` shows the name next to the key.
  The stored group key is unchanged, so access policies, grants and settings that name
  a group keep working, and the CLI and MCP tools still accept either the name or the key.
- **Table policies pick the groups a mask reveals to from a list by name** instead of a
  comma-separated text field; the policy still stores each group's key.
