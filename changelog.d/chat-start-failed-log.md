### Added
- **Operators can alert when users cannot start chats.** When a chat sandbox
  cannot be started or resumed, from the web chat, a channel or an agent job,
  Agnes now logs one ERROR record per failed attempt with
  `event: chat_start_failed` and the error type, so a log monitor can count
  them. Per-user limits such as the concurrency cap and refusals of a single
  conversation are not counted.
