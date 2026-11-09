### Fixed
- **Handoff permission requests nobody answers no longer block an agent's
  handoffs for good.** With handoff chains on, a request waiting for the
  person's OK counts toward the agent's open-handoff limit only during its
  wait window (`agent_handoffs.wait_hours`, 12 hours by default); after that
  the agent can hand work on again.
