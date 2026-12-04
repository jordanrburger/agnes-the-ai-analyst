### Changed
- **A new agent no longer asks what to check with you before acting.** Its
  conversation opens with its greeting and it is ready to use; a New agent made
  with **+** asks only what it should do. Until you say otherwise, it checks with
  you before any write, send or delete. The numbered 1 to 4 / S choices are gone
  from the web chat, and an agent still waiting for that answer stops asking.

### Removed
- The `agent_opens_ready` switch: opening ready is how every new agent works. A
  leftover `features.agent_opens_ready` value is ignored.
