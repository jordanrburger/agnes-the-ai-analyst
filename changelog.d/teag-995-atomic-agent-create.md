### Fixed
- **Creating or duplicating an agent no longer leaves a half-made agent when a
  step fails.** On Postgres, the new agent, its scope, sign-in modes, action
  policy, preset schedules and the `agent.create` / `agent.duplicate` audit
  record are now written in one transaction, so a failed request leaves
  nothing behind and a retry makes exactly one agent.
