### Fixed
- **A session you marked private is no longer uploaded from another of your
  workspaces.** `agnes mark-private` wrote the mark only into the default
  workspace's private list, so `agnes push` from a different workspace, or
  after the default workspace changed, uploaded the session again and the
  server stored it until the next `mark-private` removed it. The mark is now
  also kept in a user-wide list (`~/.config/agnes/agnes-sessions-private.txt`)
  that every push reads; push copies into it the marks an older CLI left in
  the workspace it pushes, and also honours those in the default workspace.
  On Postgres app-state the server also refuses to store or process an upload
  of a session its uploader marked private, from any client version, once the
  mark has reached it; push retries a mark that did not reach it from every
  workspace. The server answers `200` with
  `"skipped": "private"` and audits `session.upload_refused`, and a new CLI
  records the session as private instead of uploaded.
