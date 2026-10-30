### Fixed
- **An agent opened from a link (`/agents?open=…`) shows the agent list at
  once again**, instead of after the conversation's messages have painted.
  The list loads alongside the conversation; schedules, templates, topics,
  recent runs and the agent panel still wait for the messages, so the
  conversation keeps its head start.
