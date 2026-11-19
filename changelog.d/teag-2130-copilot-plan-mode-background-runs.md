### Added
- **Plan mode on the Copilot chat engine.** The agent can propose a plan before a non-trivial change, and you
  approve it, ask for a change or reject it on the same plan card as on the Claude engine; a change you type on
  the card comes back to the agent, which revises the plan. Inside the `copilot_conversations` rollout.
- **Background runs in more Copilot conversations, with an admin-set model and time limit.** Conversations with
  an agent you own now offer background runs whether the model is chosen automatically, by you or by the agent's
  own Claude model, not only in quick-reply conversations. Admins set the model with
  `chat.copilot.background_run_model` (default `claude-opus-5-5`) and the time limit with
  `chat.copilot.background_run_time_limit_seconds` (default 600, 60 to 3600) in the server configuration; both
  apply to the next run without a restart, and an agent's own Claude model wins. See
  [Keep talking while work continues](/documentation/background-runs).
