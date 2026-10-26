### Added
- **An agent's owner can see every earlier version of its instructions and restore one.** Each change to an
  agent's instructions is now kept as an Instruction Revision: who changed it, when, and whether it was an
  edit, a restore or the starting text. The owner reads them in the new **Instruction history** section of the
  `/agents` builder, with `agnes agent revisions list|show|restore` and on
  `/api/v1/agents/{agent_id}/instruction-revisions`, and restores one as a new revision, so nothing is lost.
  A restore reaches the agent's next conversation. Behind the `agent_instruction_history` switch (off by
  default); revisions are recorded from the upgrade on, whether it is on or off. Postgres only. See
  [Instruction history](app/user_docs/instruction-history.md).
