### Fixed
- **A named agent now uses its memory notes.** Approved notes (and notes saved
  in `auto` mode) were written to a file Claude Code never reads, so no agent
  ever had them in context, on the native sandbox or the kai-agent engine. They
  now arrive as `.claude/rules/agent_memory.md`, marked as saved notes rather
  than instructions. Who gets which note is unchanged, with one exception: a
  conversation in a Slack channel bound to the agent uses only the notes its
  owner shared, because everyone in the channel reads the replies.
