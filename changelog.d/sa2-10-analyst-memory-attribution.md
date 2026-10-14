### Added
- **Memory usage now counts analyst sessions, not only chat.** `agnes pull`
  remembers which corporate-memory items it wrote into the workspace
  (`.claude/agnes/memory-manifest.json`), and `agnes push` sends, with each
  Claude Code session it uploads, the items in effect when that session
  started. The server records them as `delivered` with `source='analyst'`,
  keyed to the same `thread_id` as the session's facets, keeping only items
  the caller can still receive. `agnes search` and the laptop MCP
  `knowledge_search` tool send the Claude Code session id, so the memory
  items a search finds are recorded as `retrieved` by that session (not for a
  session marked private; bearer-token requests only; a session id belongs to
  the first user who records it). New optional parameters: `memory_manifest` on
  `POST /api/upload/sessions` and `client_session_id` on
  `GET /api/knowledge/search`; an older CLI that sends neither behaves exactly
  as before.

### Changed
- **Removing a session now removes its memory usage rows.** Retracting an
  uploaded session (`/agnes-private`, `DELETE /api/upload/sessions/{filename}`)
  and purging a chat delete their `memory_item_usage` rows along with the
  facets and memory signals; the purge report gains `memory_usage`. Marking a
  never-uploaded session private also erases what its searches recorded:
  `agnes mark-private` now sends the retract call even when it uploaded
  nothing.
