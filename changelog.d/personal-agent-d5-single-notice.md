### Fixed
- **A mention or a share no longer reaches a person with a personal artifact
  agent twice.** The inbox, the live notice and Slack/Telegram used to carry both
  the standard mention or share notice and the agent's own message about it.
  Now, when the recipient's agent is active at the moment of the mention or
  share, one of them arrives: the agent's message, or the standard
  notice when no agent message covered it within five minutes (at once when the
  agent decides not to message about it), sent by the personal-agent sweep even
  while the agent is paused or the switch is off. When the agent is not active
  at that moment, the standard notice is sent as before and the agent leaves
  that mention or share alone for good. An agent message that also covers
  other changes is still sent and may repeat the mention. Email is unchanged.
  New Postgres table `personal_agent_notices` (migration `0330_pa_notices`); see
  `docs/artifacts.md` → *Personal artifact agent*.
