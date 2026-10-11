### Fixed
- **Preview in the agent and skill builders shows an agent's question.** When
  the previewed agent asked a clarifying question, Preview showed "Running
  AskUserQuestion…" indefinitely and the test could not continue. The question
  card, and a tool-approval card, now render in Preview as they do in the full
  chat, and answering resumes the turn. Applies to `/agents` and to agent and
  skill templates on `/skills`.
