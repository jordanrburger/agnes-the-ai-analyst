### Fixed
- **The agent and its connection card now say the same thing to an admin.** When a service was
  not shared with an admin and could not be shared from a card (no Member Access or no enabled
  tool), the agent said "an admin approves the request in one click" while the card under it
  linked to MCP sources. The card for that case is now its own kind (`setup_needed` on
  `GET /api/v1/chat-connections/card`), the agent's tool gets the same card as the browser, and the
  tool result carries the sentence the agent passes on. An admin who paused Admin mode gets a link
  to re-enable it instead of a link to a page that would refuse. The card no longer appears as
  "needs an admin's OK" for a moment before it changes.
- **The agent no longer quotes internal state names such as `no_access`.** The `connections_list`
  tool hands the agent each connection's state in plain words, and tells it to show the card in
  the same turn instead of offering to.
