### Added
- **Operators can alert when users cannot start chats.** Every failure to
  start or resume a chat sandbox, from the web chat, a channel or an agent job,
  now logs one ERROR record with `event: chat_start_failed` and the error type,
  at most once per chat per 15 minutes, so a log monitor can count the chats
  that could not start. Per-user limits such as the concurrency cap are not
  counted.
