### Added
- **Ask an agent for a recurring run in chat.** In a web chat with your own
  agent, say "warn me every working day at 9:00" and the agent proposes a
  schedule in your time zone and gives you a link. The page shows the exact
  cadence, the next three run times and the full prompt; the schedule exists
  only after you press **Create schedule** there (or **Decline**). The step is
  browser-only: no chat sandbox, personal access token or connector can confirm
  it, so an agent still cannot grant itself unattended runs. A proposal expires
  after a day. Needs the Postgres app-state backend.

### Changed
- **The 20-schedule limit per agent now holds under concurrent requests.**
  Creating a schedule and confirming a proposal check the limit and the name
  under one lock per agent.
