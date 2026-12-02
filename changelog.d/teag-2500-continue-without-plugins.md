### Fixed
- **A conversation whose plugins can't be checked no longer locks.** A broken
  or unreadable plugin record now starts the conversation on a fresh sandbox,
  and an agent that moved to a new owner continues with the new owner's
  plugins. When the check can't run at all, for example because the account the
  conversation runs as was deactivated, it pauses with a short notice whose
  **Details** say why and who can fix it, and offers **Continue without
  plugins** and **Retry** instead of asking you to start a new conversation. An agent whose owner's account is deactivated stays
  paused, so its conversations offer only **Retry**, and a conversation whose agent
  was deleted says so and stays readable. The same choice is in the API
  (`session_plugins_unverifiable`, `POST /api/chat/sessions/{id}/continue-without-plugins`),
  the CLI (`agnes chat sessions continue-without-plugins`) and MCP
  (`chat_continue_without_plugins`). See
  [Chats](/documentation/chats#if-your-plugins-change-while-a-conversation-waits).
