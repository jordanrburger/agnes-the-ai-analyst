### Changed
- **The chat-first agents experience is on for every instance without an admin turning it on.** These
  switches are now on by default: `answer_card` (a data answer shows as a card), `quick_choices`
  (number keys answer question and approval cards), `agent_opens_ready` (a new agent opens with its
  greeting), `chat_artifact_sharing` (share an artifact from your own chat, with Undo),
  `agent_surface_parity` (manage your agents' approval level, settings changes and connection requests
  from the CLI and Claude), `chat_merge_follow_ups_enabled` (messages sent while the agent answers are
  answered together) and, where Home is on, `home_usage_numbers` and `home_numbers_guided_add`. An
  admin can still turn each one off in Server config. `approval_levels` and
  `home_semantic_metric_numbers` keep their defaults.
- **An agent you have not talked to yet greets you with suggested prompts on every instance.** The
  `agent_first_prompts` switch is gone; a leftover `features.agent_first_prompts` value is ignored.
