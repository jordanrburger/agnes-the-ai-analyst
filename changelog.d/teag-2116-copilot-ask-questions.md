### Fixed
- **On the Copilot chat engine the agent can ask several questions in one
  card.** Each question can allow several answers and each option carries a
  description, as on the Claude engine. Skipping the questions no longer
  stops the turn: the agent hears that you skipped them and finishes its
  answer with its best judgment. A question nobody answers in time still
  ends the turn and waits for your reply. Part of the `copilot_conversations`
  rollout.
