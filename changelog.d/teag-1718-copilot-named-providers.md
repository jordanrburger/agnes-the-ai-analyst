### Added
- **Copilot conversations can run on a model from an OpenAI-compatible named provider**, with no translating
  gateway. Behind the `copilot_model_providers` rollout switch (off by default; it needs `llm_model_routing`), an
  agent on the Copilot chat engine that pins a model an `openai_compat` provider lists in `ai.providers` runs its
  conversations and agent API runs on that provider. The broker sends the calls to the provider's address with the
  provider's own key from the vault, checks the pinned model and the agent's budgets, and records each call in
  `llm_calls` under the provider's name. A provider takes a new optional `reasoning_effort` setting (`low`,
  `medium` or `high`) that is sent with those calls. Automatic model tiers, fast replies and background runs stay
  on Claude. The sandbox image must be of the same release. See `docs/cloud-chat.md`, section *LLM provider: a
  named provider's model (Copilot engine)*.
