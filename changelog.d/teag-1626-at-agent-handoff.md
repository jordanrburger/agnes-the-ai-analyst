### Added
- **Hand a request to an agent with `@` in the chat.** Where agent chains are
  on (`agent_handoff_chains`), the `@` menu in the composer lists the agents you
  may run under **Agents**, except the one you are talking to; picking one
  hands the rest of the message to it through the existing handoff, with the
  same permission card and limits, and the result comes back as for any
  handoff. A handoff that would loop back, or a mention of the agent itself,
  answers with a warning.
