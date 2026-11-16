### Added
- **Automatic model tiers on named providers' models in Copilot chat.** Behind the `copilot_model_providers`
  rollout switch, `chat.copilot.routing.light.model`, `standard.model` and `heavy.model` accept a model a named
  provider serves to chat. A conversation with no pinned model and no fixed model for its kind then runs on the
  tiers as it does on Claude: it starts on the light tier, the model asks for a higher tier before harder work,
  and the broker picks the tier's model for each call, ties the call to the active turn and records it in
  `llm_calls`. The three tiers are all Claude models or all named providers' models that speak one wire
  (`openai_compat` and `vertex` together, or `openai` on its own); a mix is refused on save
  (`copilot_policy_invalid`). A tier's `reasoning_effort` is sent with that tier's calls, otherwise the
  provider's own. Fast replies and background runs stay on Claude and are off while the tiers are not Claude
  models. A save that turns the switch off while the tiers are named providers' models, or removes a tier's
  model from its provider, is refused. See `docs/cloud-chat.md`, section *LLM provider: a named provider's model
  (Copilot engine)*.
