### Added
- **Copilot chat runs on an OpenAI named provider.** Behind the `copilot_model_providers` rollout switch, a model
  an `openai` named provider lists is accepted wherever an `openai_compat` provider's model already is: as an
  agent's pinned model and in `chat.copilot.conversation.model` and `chat.copilot.work.model`. Such a conversation
  is spoken to OpenAI with the Responses API through the new broker route `POST /api/broker/openai/responses`,
  with the provider's own key from the vault; the wire follows the provider's kind, so an admin picks none. The
  broker sets `store: false` on every call, checks the model and the agent's budgets and records each call in
  `llm_calls` with `provider` `openai`, cached input counted as cache reads. Each of the two provider routes
  serves only the models of its own kind of provider. An `openai` provider also takes `reasoning_effort` now, and
  needs `inprocess_llm_runtime` on as before: the broker answers `503 chat_provider_runtime_off` without it, and
  a save that turns it off while one of the two chat settings names such a model is refused
  (`copilot_model_providers_required`). See `docs/cloud-chat.md`, section *LLM provider: a named provider's model
  (Copilot engine)*.
