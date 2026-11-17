### Added
- **Add a connection to your agent without asking it.** On an agent you own, **+ → Connection** in the
  chat box and **Add** on the agent panel's **Works with** card open a picker of the services set up in
  Agnes. The service you pick shows the same card the agent offers: connect it, ask an admin for access,
  or learn that only an admin can add it. Behind the `agent_chat_setup` switch.

### Changed
- **Connections show their service's logo and name.** The connection picker, the connection card in chat and
  the **Works with** chips show the service's logo (a monogram when none ships) and its display name,
  such as `Slack`, instead of its internal name, behind the `agent_chat_setup` switch. `GET /api/v1/chat-connections` and its card carry a new
  `logo`, and the agent reach items of connections a new `display_name`.
