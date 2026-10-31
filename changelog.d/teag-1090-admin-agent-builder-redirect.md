### Fixed
- An admin opening another person's agent in the agent builder is sent to its
  row in Admin → Agents without first loading the owner-only schedules, tools,
  triggers and runs, so the browser no longer logs four `agent_not_found`
  errors on the way.
