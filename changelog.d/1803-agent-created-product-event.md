### Added
- **Product events record when an agent is created.** A new `agent.created` event
  carries the owner's hashed person id and, when the agent was made in the
  builder, where it came from; the event backfill rebuilds the earlier ones from
  the agents table. An instance's default agent is not counted.
