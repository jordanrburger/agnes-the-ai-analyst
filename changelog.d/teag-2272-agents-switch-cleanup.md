### Removed
- **Marketplace skills are always delivered into chat sessions.** The
  `chat_bootstrap_marketplace` switch (`chat.bootstrap_marketplace`,
  `AGNES_CHAT_BOOTSTRAP_MARKETPLACE`) is gone: the skills, commands, agents,
  hooks and MCP servers a person may use from the Store reach their chat
  session and its `/` menu on every instance. A leftover
  `chat.bootstrap_marketplace` in `instance.yaml` is ignored and hidden in the
  server configuration; send `null` to remove it.

### Changed
- **`chat_broker_admin_reads` is a permanent setting** (`purpose="config"`)
  instead of an emergency switch. Behaviour is unchanged: an admin's chat
  session may run read-only admin commands unless an admin turns
  `chat.broker_admin_reads` off.
