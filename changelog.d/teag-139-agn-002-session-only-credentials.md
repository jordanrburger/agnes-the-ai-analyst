### Fixed
- Routes that mint a durable credential (`POST /auth/tokens`, `POST /api/mcp-connect/token`,
  agent tokens, the Cowork setup bundle, setup codes, and agent/webhook/schedule management)
  now refuse every credential an agent drives rather than a person: the chat sandbox's
  identity, the multi-party and agent-scoped chat session tokens, and an MCP connector
  (OAuth) token. They answer `403` with `This endpoint requires an interactive session, not
  a chat-session credential` (or `... not an MCP connector token`). Previously a chat session
  could mint its user a long-lived personal access token. A browser session is unaffected;
  mint tokens from `/profile` as before.
- The chat sandbox's broker no longer replays any request to a route that requires an
  interactive session, whatever the method or ticket scope. It answers
  `403 interactive_session_required` and records `broker_session_route_rejected` in the
  audit log.
