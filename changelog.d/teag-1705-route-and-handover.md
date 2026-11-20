### Added
- **Ask who handles something, and an unanswered question moves on.** With
  the People section on, `agnes directory route TOPIC`, `GET
  /api/directory/route` and the `directory_route` MCP tool (offered in every
  chat and to every agent) say who answers for a topic and why, an agent you
  may run that can take it now, the backup and the line above them. A person's
  card lists their colleagues (the people with the same manager). An agent may now ask its
  owner directly (`ask_contact` with the owner's email, no contact row needed). A question an
  agent asked its owner that stays unanswered for `people.handover_after_hours`
  working hours (default 4) goes to the agent's backup, then up the owner's
  manager line, as a card in the person's chat and an inbox item that says
  why; everyone it reached may answer, the first answer counts and who
  answered is recorded. See People and Tasks an agent keeps for you in the
  user docs.

### Fixed
- **Question handover and route.** A paused agent's question keeps its remaining handover
  time when the agent resumes; a handover never names a manager in a hidden group; a reminder
  for a recipient without a card no longer links the previous recipient's chat; route reads
  every page of matches, so a Responsibility past the first 200 rows is still found.
