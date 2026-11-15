### Added
- **Operators can alert when users cannot start chats.** Every failed attempt
  to start or resume a chat sandbox, from the web chat, a channel or an agent
  job, now logs one ERROR record with `event: chat_start_failed` and the error
  type, so a log monitor can count them. Per-user limits such as the
  concurrency cap and refusals of a single conversation are not counted.
