### Fixed
- `agnes chat conversations <agent>` and `agnes chat conversation-runs <agent>` for an agent you cannot reach
  now say "Agent not found: <slug>. List your agents with: agnes agent list" instead of printing only the slug.
  `agnes chat topics`, `agnes chat conversation read` and the `agnes channel` commands name the problem the same
  way instead of the bare `agent_not_found` code; a paused agent and the default agent (which keeps separate
  chats) get a sentence too, instead of the slug or a raw error dict.
