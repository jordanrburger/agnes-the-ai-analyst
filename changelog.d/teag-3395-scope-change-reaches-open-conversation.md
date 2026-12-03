### Fixed
- **A connection attached to an agent after its conversation started now reaches that conversation.** An agent's
  main conversation or topic kept the tools it had when it started, so a new agent whose chat opened before its
  connections were added never saw their tools. Now any change to what the agent works with (connections, data,
  plugins, memory domains, the fact graph), from the builder, `agnes agent update` or the chat, renews the
  conversation's sandbox at the next message, with the recent messages restored. The agent's note about tools that
  do not work for you, and the line about them above the conversation, are worked out again for the new set
  instead of being kept from the conversation's start. See
  [Long conversations](/documentation/agent-conversations#long-conversations).
