### Added
- **A conversation's own owner can now see roughly what it has cost.**
  `GET /api/chat/sessions/{chat_id}/cost` (`agnes chat cost <chat_id>`)
  answers the same measured, cache-aware pricing the admin-only
  `chat-cost` telemetry route uses, scoped strictly to a session the caller
  owns (404 for anyone else's, never 403) — previously the only way to
  gauge a session's cost was an admin looking it up. Postgres-backed
  instances only, like the admin route.

### Fixed
- The chat-cost totals (both the admin readout and the new per-session one)
  sum each row's real cost and round once, instead of summing the
  six-decimal figures shown in the table. Rounding is not additive, so a
  window made of many sub-microdollar rows reported a total smaller than the
  charges it was made of — in the limit, zero.
- A session's own cost readout is no longer capped at 50 `(session, model)`
  groups. The cap is applied after grouping, so a conversation that had run
  on more models than that would report a lifetime total missing its oldest
  ones, with nothing in the payload marking the truncation.
