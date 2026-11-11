### Added
- **Every Copilot conversation can run on a named provider's model, so chat needs no Claude provider.** Behind the
  `copilot_model_providers` rollout switch, `chat.copilot.conversation.model` (interactive conversations) and
  `chat.copilot.work.model` (agent API runs and delegated work) accept a model an `openai_compat` named provider
  lists. Every conversation whose agent pins no model then runs on it as one fixed model, with no automatic model
  tiers, fast replies or background runs; an agent's pinned model still wins. The broker holds such a conversation
  to that model and refuses it on the Claude path. A save that would leave one of the two settings on a named
  provider's model chat cannot use is refused (`copilot_model_providers_required`,
  `ai_provider_model_still_default`). The settings are read at each turn, so an open conversation moves to the
  model with its next message. See `docs/cloud-chat.md`, section *LLM provider: a named provider's model (Copilot
  engine)*.

### Fixed
- **A Copilot conversation keeps working after its agent gets a pinned model.** A conversation that started with
  a quick first reply answered every later message with "The conversation's fixed executor authority is
  unavailable" once its agent was given a pinned model, until the server restarted. Its executor is now replaced
  before the next turn and the conversation continues on the pinned model.
