### Added
- **Live cursors on artifact documents.** Signed-in readers of the same document version see each other's cursor
  and name, and the reader menu shows who is reading now. Each person chooses once, for every artifact, whether
  they are shown (Show my cursor / Hide my cursor); until they choose they only see others, and only an
  Agnes page outside the document can make them visible. An artifact's Editors
  turn it off per artifact with the new `live_cursors` setting (web, `agnes artifact settings --no-live-cursors`,
  MCP `artifact_settings`), and it needs the artifact's reader menu. Behind the rollout switch
  `artifact_live_cursors` (off by default); limits under `artifacts.live_cursors.*`. Nothing but the reader's
  choice is stored. See [Seeing who else is reading an artifact](/documentation/artifact-live-cursors).
