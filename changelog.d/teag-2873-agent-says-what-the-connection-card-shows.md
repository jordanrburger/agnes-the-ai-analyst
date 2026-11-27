### Fixed
- **The agent and its connection card now say the same thing to an admin.** When a service was
  registered but not set up for chats (no Member Access or no enabled tool), the agent told an
  admin "an admin approves the request in one click" while the card under it said the service is
  not ready and linked to MCP sources. The card for that case is now its own kind (`not_ready` on
  `GET /api/v1/chat-connections/card`), the agent's tool gets the same card as the browser, and the
  tool result carries the sentence the agent passes on. The card no longer appears as "needs an
  admin's OK" for a moment before it changes.
- **The agent no longer quotes internal state names such as `no_access`.** The `connections_list`
  tool hands the agent each connection's state in plain words, and tells it to show the card in
  the same turn instead of offering to.
