### Fixed
- **Groups synced from Okta are shown by their Okta name everywhere, not as `okta:<group id>`.**
  Every page, dialog, notification and admin view that names a group now shows the
  group's name in Okta, with the Okta group prefix left off the same way it is for
  Google groups: Access, users, your profile, the Share dialog and its requests,
  agents and templates, data packages, collections and files, memory, the wallet,
  service accounts, data app collaborators, table policy previews and required
  telemetry. The stored group key is unchanged, so access policies, grants and
  settings that name a group keep working, and the CLI and MCP tools still accept
  either the name or the key.
