### Fixed
- Opening a scheduled agent you haven't messaged yet shows its recent run
  cards (findings, failures, a run that is taking too long) instead of only
  its greeting. `GET /api/chat/agents/{agent}/runs` without `session_id`,
  `agnes chat conversation-runs` without `--session` and the
  `agent_conversation_runs` tool without `session_id` return those runs.
- Runs that finished before runs recorded what they found read "Finished"
  instead of "Found something", so a quiet day from before the upgrade is not
  shown as a finding.
- A template everyone can already use no longer also reads "Waiting for
  approval" for the groups it was shared with; those requests stay in its
  Share dialog to withdraw.
- The built-in Month-end close template is now called "Month-end close review",
  so it no longer has the same name as templates people saved themselves.
- A run stuck past its time tells an admin that stopping runs is turned off
  in Server config, instead of asking them to ask an admin.
