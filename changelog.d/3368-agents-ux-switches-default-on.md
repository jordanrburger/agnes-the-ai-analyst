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
- **Quick search, an agent's first prompts and the semantic drafter's access list no longer have a
  switch.** Ctrl/Cmd K opens quick search, an agent you have not talked to yet greets you with suggested
  prompts, and semantic layer Health lists the tables the auto-draft sweep cannot read, on every
  instance. A leftover `features.quick_search`, `features.agent_first_prompts` or
  `features.semantic_drafter_access` value is ignored.
