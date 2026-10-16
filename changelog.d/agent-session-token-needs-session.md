### Fixed
- **A chat-session credential without a session id is now refused.** A signed
  token of the agent-session type that did not name a chat session skipped the
  agent branch of token resolution and was answered as the full user it
  carried. Tokens Agnes mints always name a session, so nothing reachable
  changes; the resolver now fails closed on the missing link, as the comment
  above that branch already described.
