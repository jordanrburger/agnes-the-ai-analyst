### Changed
- **The memory item page names people and links conversations instead of
  showing IDs.** Revisions › By shows the reviewer's name (linked for admins,
  as in Evidence) instead of a user UUID; Usage rows open the chat for its
  owner and the audited transcript for an admin, and read "Chat" for anyone
  else, instead of the raw chat ID. The Provenance row is gone, and an item no
  conversation has used shows one sentence instead of four zero totals.
  `GET /api/memory/items/{id}` adds `created_by_name` to each revision and
  `GET /api/memory/items/{id}/usage` adds `conversation_url` to each row
  (#4881).
