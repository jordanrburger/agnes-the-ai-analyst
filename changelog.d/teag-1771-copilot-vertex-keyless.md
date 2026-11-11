### Added
- **Copilot chat runs on Gemini through Vertex AI with no API key.** Behind the `copilot_model_providers` rollout
  switch, a model a `vertex` named provider lists that is not a Claude model is accepted wherever a named
  provider's model already is: as an agent's pinned model and in `chat.copilot.conversation.model` and
  `chat.copilot.work.model`. The broker forwards such a conversation to Vertex AI's OpenAI-compatible endpoint of
  the provider's project and region and signs each call with a Google access token from the server's Application
  Default Credentials, so nothing is stored in the vault and nothing reaches the sandbox. A listed id with no
  publisher is sent as `google/<id>`. Calls are checked against the agent's budgets and recorded in `llm_calls`
  with `provider` `vertex`. Without usable Google credentials the broker answers
  `503 chat_provider_credentials_unavailable`. A `vertex` provider also takes `reasoning_effort` now. A `vertex`
  provider's Claude models are not served to chat this way; Claude stays on `chat.llm.provider`. See
  `docs/cloud-chat.md`, section *LLM provider: a named provider's model (Copilot engine)*.

### Fixed
- **Reasoning tokens a provider reports apart from its completion tokens are counted as output.** Vertex AI's
  OpenAI-compatible endpoint, unlike OpenAI, leaves reasoning tokens out of `completion_tokens`, so a call through
  an OpenAI-compatible provider that points there was recorded and priced without them.
