### Changed
- **Slack answers are always native cards** with fields, tables, charts and
  next-step buttons. The `slack_rich_replies` switch is gone.
- **The Microsoft Teams bot is available on every instance.** It answers once
  an admin sets it up (`/documentation/admin-teams`); the `teams_bot` switch
  (`teams.enabled`) is gone.
- **Chat can go through an LLM gateway whenever `chat.llm.provider` is
  `gateway`.** The `chat_llm_gateway` switch is gone; choosing the provider is
  the opt-in.
- **On the Copilot engine people choose a conversation's model, and agents use
  models of named providers, wherever `copilot_conversations` is on** (named
  providers also need `llm_model_routing`). The `copilot_model_choice` and
  `copilot_model_providers` switches are gone.
- **Readers of an artifact can always change the period of its SQL live-data
  queries** that declare `parameters`. The `artifact_reader_parameters` switch
  is gone.

### Removed
- **Six rollout switches:** `slack_rich_replies`, `teams_bot`,
  `chat_llm_gateway`, `copilot_model_choice`, `copilot_model_providers` and
  `artifact_reader_parameters`. A leftover key of theirs in `instance.yaml` is
  ignored and hidden in the server configuration; send `null` to remove it.
