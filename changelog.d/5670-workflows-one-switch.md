### Changed
- **Every workflow capability is now on wherever workflows are on.** Email in a person's
  name, Jira issues, data and web reads, rework loops, other people's agents and phone calls
  no longer have a switch each: `features.agent_workflows` covers them all, and
  `features.agent_workflows_engine` still runs workflows without showing them. Each
  capability still needs its own configuration: a mail relay (and the reply mailbox for
  replies), an Atlassian connection, a collection or table the owner may read, and voice calls
  with Twilio for `phone.call`. The seven switches `workflow_email_send`,
  `workflow_jira_actions`, `workflow_data_reads`, `workflow_web_reads`,
  `workflow_rework_loops`, `workflow_shared_agents` and `workflow_phone_calls` are gone; a key
  left in `instance.yaml` is ignored, hidden from the server configuration and can be cleared
  with null. `voice.say_voice_follow_agent` and `voice.transcription_language_hint` stay, with
  the same defaults, as permanent tuning settings of a call.
- **Before you upgrade, check those seven keys.** On an instance where
  `features.agent_workflows` is on and one of the seven keys is `false`, that capability turns
  on with this release, because the key is now ignored. If a capability must stay unavailable,
  leave out what it needs (the mail relay, the Atlassian connection, voice calls) or turn
  `features.agent_workflows` off.
