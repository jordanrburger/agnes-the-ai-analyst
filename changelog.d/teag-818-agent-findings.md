### Added
- **Topic Findings can flag an agent, not just a Topic.** With the new
  `agent_instruction_proposals` switch on (off by default), the daily Topic
  Findings job compares each named agent's success rate with the rest of the
  instance on the same Conversation Topics and records an agent finding when
  it sits well below it. Each finding also records whether it could become an
  Instruction Proposal: the failures span several Topics, come from at least
  three people with none above a third, wait for no open knowledge or skill
  proposal on the same conversations, and the agent's instructions can be
  edited. Private, co-session, memory-off and Slack-channel conversations are
  left out. Admins see them on the Improvement page's Topic Findings tab,
  `agnes admin session-analysis findings list --level agent` and the
  `admin_session_taxonomy` MCP tool. Nothing is drafted or changed yet. Needs
  Topic Findings on and Postgres; thresholds under
  `session_analysis.findings.agent`. See `docs/session-analysis.md`.
