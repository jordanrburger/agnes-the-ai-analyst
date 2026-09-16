### Added
- **A conversation's own owner can now see roughly what it has cost.**
  `GET /api/chat/sessions/{chat_id}/cost` (`agnes chat cost <chat_id>`)
  answers the same measured, cache-aware pricing the admin-only
  `chat-cost` telemetry route uses, scoped strictly to a session the caller
  owns (404 for anyone else's, never 403) — previously the only way to
  gauge a session's cost was an admin looking it up. Postgres-backed
  instances only, like the admin route.
