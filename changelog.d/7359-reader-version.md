### Added
- **Readers of a per-reader data report keep seeing the last version that passed
  its security check while a new version is checked.** Until the new version
  passes (or while it is flagged, waits for an admin, or the check fails),
  Readers, Commenters and public-link visitors see the newest approved version
  with its live data, and no live data runs the new version's queries. Editors
  see the new version, and the detail page, the status bar, the hold
  notification, `agnes artifact code-review` and MCP `artifact_code_review`
  say which version readers see and why; the version history marks it. Removing
  an author from the live-data authors group still holds their data at once.
  Behind the `artifact_reader_version` switch, off by default.
