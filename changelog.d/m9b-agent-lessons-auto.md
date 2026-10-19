### Added
- **An agent set to auto memory now saves the lessons it learns without
  waiting, when a check passes.** With `agent_memory_capture` on and an
  agent's memory mode on `auto`, a lesson captured from its conversations is
  saved when a model check of the lesson alone finds a fact about the work,
  not an instruction, not about a specific person and not sensitive; any
  other answer, an error or a timeout leaves it waiting for the owner, as
  every lesson does under `propose`. The owner gets one Inbox item per agent,
  and `agnes agent memory list` shows lessons saved this way. Lessons still
  come only from private conversations and only when they are meant for the
  whole organization and hold no personal details, and erasing a person's
  data removes a lesson saved automatically from their conversation, as it
  removes one still waiting. See
  `/documentation/agents`.
