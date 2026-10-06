### Added
- **A notification inbox: nothing that concerns you is lost while you are
  away.** Access requests on your artifacts, mentions, shares, watch answers,
  expiry reminders, held live data, store verdicts, schedules that need you,
  Agent Wallet notices and the Corporate Memory review queue now land in a
  per-user inbox as well as the desktop app, email and chat. A
  **Notifications** row with an unread badge opens `/notifications`, where
  each item says what happened, why you got it and where to act (**Open**,
  **Mark as read**, **Mark all as read**, **Load more**). The same inbox is
  `GET /api/notifications` (+ `unread-count`, `{id}/read`, `read-all`),
  `agnes notifications list|read` and the MCP tools `notifications_list` /
  `notification_mark_read`; an agent profile's token is refused. Items never
  quote comment text, request messages or agent answers, and are kept for 90
  days. Postgres app-state only; on the DuckDB backend the row is hidden and
  the API answers `501`.

### Changed
- An access request now reaches the owner's inbox even past the 20-a-day cap,
  which keeps limiting email and chat only. Declined access requests, new
  shares and expiry reminders also reach the inbox, not just email and chat.
