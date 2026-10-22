### Added
- **Agents read and comment on the artifacts their owner can reach.** Behind the
  `features.agent_artifact_reach` switch (off by default), an agent profile no longer
  gets "not found" on an artifact its owner owns, was shared with, or that everyone on
  the instance can see. It can read it and comment after approval; a shared agent or a
  channel only reaches what everyone involved can open, and it never edits or
  publishes on an artifact it did not publish itself.
