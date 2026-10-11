### Added
- **See and steer the memory items you receive (`/memory/items`, behind
  `corporate_memory_v2.enabled`, Postgres-only).** People see every
  organisation fact Agnes uses when it answers them, with how many
  conversations taught it. They can dismiss an item for themselves (it stops
  reaching their chats, `agnes pull` bundles and searches, and no one else's;
  in a co-session or agent session it is left out only when everyone behind
  the session dismissed it) and restore it, or report a problem, which goes to
  a reviewer as a correction. New routes under `/api/memory/received` and
  `agnes memory items list|dismiss|restore|report`. The user guide page on
  knowledge and memory is rewritten for the rebuilt memory.
