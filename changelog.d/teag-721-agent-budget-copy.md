### Fixed
- **Chat names the agent's own monthly token budget when it is used up.** A
  turn refused because the agent spent its monthly token budget said the whole
  workspace had used its AI budget and that an admin can raise it. The chat and
  the agent builder's Preview now say that this agent has used up its monthly
  token budget and that the agent's owner can raise the monthly token cap in
  the agent's boundaries settings. A refusal for the run budget that arrives as
  a refused request, or names its code only in the message, now gets the
  run-budget sentence; it showed the monthly-budget sentence before.
