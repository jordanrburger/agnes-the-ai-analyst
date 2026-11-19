### Added
- **One LLM gateway, one row in the AI providers list.** An "Other compatible service" provider can also speak
  the Anthropic format (`ai.providers.<name>.anthropic_base_url`), and chat's Claude calls can go to it
  (`chat.llm.gateway.provider`) with the provider's own key, so a LiteLLM-style gateway no longer needs a second
  address and key. The provider's row says which formats it speaks and carries "Chat's Claude calls"; no
  separate chat row appears. The Add and Edit provider form has an "Also speaks the Anthropic format" control and
  the row a "Send chat's Claude calls here" action. Existing gateways keep working unchanged.

### Changed
- **A change of chat's AI provider applies from the next message, without a restart.** `chat.llm` (Anthropic,
  Vertex AI, your LLM gateway or the main provider) and, while chat follows it, the main provider are read on
  every call in every process. A save that would leave chat unable to call its provider is refused before it is
  saved: an unknown provider, Vertex AI without its project or region, or Anthropic without the chat key while
  chat needs Claude. On the Claude Code engine a conversation started on Vertex AI asks for a new conversation
  after chat leaves Vertex AI.
- **AI providers in one list is on by default.** Instance settings show every AI provider of the instance as one
  list with forms, and the chat models as pickers in the AI area. An instance that turned it off keeps it off,
  and an unset chat provider still means Anthropic with the chat key.

### Fixed
- **Chat without a Claude provider:** every process now sees that chat's start was refused for a missing Claude
  credential (it is recorded in the audit trail), so "starts only when Agnes restarts" shows on a split role too.
- **Claude models are refused while chat has no Claude provider:** saving "Models people can choose" with a Claude
  model, and creating, changing or copying an agent pinned to a Claude model.
- **The AI provider list no longer shows chat's own Anthropic row** on an instance that runs chat without Claude.
