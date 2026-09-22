### Fixed
- **A shared skill/plugin/agent template no longer reverts to "Private" on
  reload.** Sharing a store entity (`PUT /api/sharing/store_entity/{id}`)
  writes a `resource_grants` row and deliberately never touches its review
  state, but the Library's badge, ownership facet and `sharing.kind` were
  derived from the review state alone — so the owner's own row, the
  recipient's row, and every surface built on `build_library_model` (`GET
  /api/library`, `agnes library list|show`, the MCP library tools) read
  "Private"/"In review" again on the very next poll, even though the sharing
  dialog's own response was correct. A one-group grant on the recipient's
  Library also used to print "Everyone" unconditionally; it now reads
  "Specific groups" / "Shared with you" as appropriate (TEAG-128).
