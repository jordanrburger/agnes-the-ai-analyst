### Added
- Ask Agnes can now read an artifact's content and live data as the caller
  (Ask Agnes in Artifacts, phase 1): `GET /api/artifacts/{id}/content` (paged
  document text, `representation=agent|source`) and
  `GET /api/artifacts/{id}/data/{name}` (one published query's current
  result), the MCP tools `artifact_read` / `artifact_query`, and the CLI
  commands `agnes artifact read` / `agnes artifact query`. Every surface
  applies the same access level and live-data gates a human reader gets,
  including a signed-in person reading a public link by its current share id
  (not a password-protected one, not while external access is denied, and
  cut off by "Rotate link"). Reading content charges the hourly export limit
  once per version and representation per hour, not once per page.
- Every signed-in reader the agent can read for now sees a "Discuss in Agnes" item in
  the reader menu, opening a normal Agnes chat session (the `artifact-discuss`
  profile) seeded with which artifact the conversation is about.
