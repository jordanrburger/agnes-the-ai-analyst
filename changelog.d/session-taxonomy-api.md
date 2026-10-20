### Added
- **Admins can read and correct the Conversation Taxonomy.** `GET
  /api/admin/session-analysis/taxonomy` returns the Conversation Themes,
  Categories and Topics with conversation counts, together with the Unplaced
  and probe totals. `GET .../taxonomy/nodes/{id}` returns one node and its
  member conversations, and `GET .../taxonomy/events` returns what changed,
  filtered by day and kind. Admins can rename a node (which pins the name),
  move it, merge it, retire it, or rebuild the Categories and Themes. Every
  edit is recorded as a taxonomy event naming the admin, and in the audit log.
  CLI: `agnes admin session-analysis taxonomy
  list|show|events|rename|move|merge|retire|rebuild|refit`. MCP: the
  admin-only read tool `admin_session_taxonomy`, which returns counts and
  structure but never member conversations. Postgres app-state only.
