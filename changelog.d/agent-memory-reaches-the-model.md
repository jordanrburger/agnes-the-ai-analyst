### Fixed
- **A named agent now uses its memory notes.** Approved notes (and notes saved
  in `auto` mode) were written to a file Claude Code never reads, so no agent
  ever had them in context, on the native sandbox or the kai-agent engine. They
  now arrive as `.claude/rules/agent_memory.md`, marked as saved notes rather
  than instructions. Who gets which note is unchanged, with one exception: a
  conversation in a Slack channel bound to the agent uses only the notes its
  owner shared, because everyone in the channel reads the replies.
- **Your personal chat notes stay out of Slack channels.** If you bound your
  own default agent to a Slack channel, a reply in that channel could use the
  notes the chat keeps about you, and everyone in the channel reads that
  reply. A channel thread now uses no personal notes and cannot save one.
