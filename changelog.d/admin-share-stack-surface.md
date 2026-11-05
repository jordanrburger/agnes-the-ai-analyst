### Fixed
- **Admin sharing and grant writes now respect the credential.** On a
  `surface='stack'` credential (the token `agnes auth login` stores, an MCP
  connector, the Kai engine's tools) an admin can no longer share someone else's
  collection, file, agent, data app, store item or design system: that answers
  `404`. Items no person owns stay manageable only where the credential can read
  them, such as a linked data app, and owners keep sharing their own items. Chat
  and agent sandbox tokens and MCP
  connector tokens also get `403 sandbox_credential_not_allowed` on routes that
  write a grant or group membership, delete a group, change super admins, decide
  a share request or transfer ownership, so an admin's agent or connector can no
  longer take ownership of an artifact, agent or data app. The token `agnes auth
  login` stores keeps `agnes admin grant` and `agnes admin group`, and a browser
  session keeps everything.
