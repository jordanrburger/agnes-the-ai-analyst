### Changed
- **Memory notes are stored with the rest of Agnes's memory.** Every note, in a
  person's own notebook and in every agent's, moves into the memory store with
  the same ids, statuses and history; the notebook pages, the chat line, the
  `remember` tool, `agnes memory notes` and `agnes agent memory` work as before.
  "Remember things about me" is now a setting of the person, not of their
  default agent. With it off, a fact can still be suggested for everyone from
  the chat line.
- **BREAKING: admins can no longer read a person's own notes, or the notes a
  caller's runs wrote in an agent.** Listing someone else's default-agent
  notebook answers `404` to an admin as to anyone else, and an agent's notebook
  shows an admin only its shared notes. An admin sees counts per person and can
  erase one person's personal memory (`GET /api/admin/users/{user_id}/memory/summary`,
  `DELETE /api/admin/users/{user_id}/memory`, `agnes admin user memory summary|erase`);
  a hard account delete erases it too.
- **BREAKING: an agent owner's own runs no longer use notes a colleague's runs
  wrote** until the owner shares them; the owner still sees them and can share
  them. A conversation with several people in it uses only the shared notes.

### Removed
- **The agent notebook's DuckDB repository.** On the DuckDB app-state backend
  the notebook routes answer `501 requires_postgres_backend`. On Postgres the old
  notebook table stays, unused, until a later release drops it; the upgrade
  stops without changing anything if any note fails to arrive in the memory store.
