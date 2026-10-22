### Changed
- The agents list loads much faster: it no longer computes table-policy disclosure, instruction artifacts or per-package table and file counts that the list never showed, and reads every schedule's latest run in one query.
- Opening a chat no longer stalls other requests on the same server: message history, file listings, ticket renewal, pre-warm and the chat page itself now do their database and filesystem reads off the event loop.

### Removed
- `GET /api/chat/agents/{agent}/conversation` no longer returns `ws_ticket` and `ws_url` in `session`; no client used them (they opened a stream through `POST /api/chat/sessions/{id}/ticket`).
