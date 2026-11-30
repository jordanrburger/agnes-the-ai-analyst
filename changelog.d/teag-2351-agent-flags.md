### Added
- **An agent can flag a finding or an action for a person.** A running agent puts it in the Inbox
  and under Needs you on Home of its owner, of a person in a group it is shared with, or of such a
  group, with the accounting document number, the report and line it concerns and a link to the run
  that raised it, and resolves it when the problem is gone; the same key updates or reopens it.
  MCP `flag_raise`, `flag_resolve`, `flags_list`, CLI `agnes agent flag list|show`, behind the
  `agent_flags` switch (off by default). See [Findings and actions an agent flags for
  you](/documentation/agent-flags).
