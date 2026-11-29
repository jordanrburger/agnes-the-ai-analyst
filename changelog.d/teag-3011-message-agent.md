### Added
- **Agents can message each other with one tool, everywhere.** `message_agent` sends a message to another
  agent's conversation: one of your own agents, an agent shared with you, or a colleague's agent when their
  Sharing Rules allow it. The message arrives like a person's message, marked as from that agent, and starts
  a normal turn; the other agent answers with the same tool, and its answer arrives as a new message in the
  sender's conversation. It is asynchronous, needs no switch, and is limited per conversation by
  `agent_messages.max_per_hour` and `agent_messages.max_depth`. Every agent sees the person's other agents with
  their roles in its prompt and sends a request that is another agent's job to that agent. See
  `/documentation/messaging-agents`.

### Changed
- **Agents always know their core tools.** Chat tool search is always on: the data tools, `tool_docs`,
  `remember`, `message_agent` and the posting and task tools stay loaded on both chat harnesses, every other
  Agnes tool is found with tool search, and the workspace prompt names each group of tools in one sentence.
  On Copilot the core tools come from their own `agnes-core` server, so they are no longer deferred.
- `agent_ask` is no longer offered inside chat; it stays for external MCP clients and data app assistants.

### Removed
- **BREAKING** Synchronous delegation (`delegate_to_agent`), Agent Handoffs with handoff chains and handoff
  permissions, and Agent Exchanges with Agent Channels are removed, with their tools, routes, CLI commands and
  tables, together with the `agent_handoffs`, `agent_handoff_chains`, `agent_exchanges` and `chat_tool_search`
  switches. `message_agent` replaces all of them. Sharing Rules and the colleague lookup stay and no longer
  need a switch.
