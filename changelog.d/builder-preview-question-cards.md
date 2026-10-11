### Fixed
- **Preview in the agent and skill builders shows an agent's question.** When
  the previewed agent asked a clarifying question, Preview showed "Running
  AskUserQuestion…" indefinitely and the test could not continue. The question
  card, and a tool-approval card, now render in Preview as they do in the full
  chat, and answering resumes the turn. Applies to `/agents` and to agent and
  skill templates on `/skills`.
- **A builder answer refused at the conversation cap keeps its question
  card.** When too many conversations were open, the answer was refused but
  the card disappeared, leaving the turn parked with nothing to answer. The
  card now comes back with the reason and your picks kept, in Preview and in
  the builder's own conversation.
