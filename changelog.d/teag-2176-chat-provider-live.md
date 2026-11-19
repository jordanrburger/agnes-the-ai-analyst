### Changed
- **A change of chat's AI provider applies from the next message, without a
  restart.** `chat.llm` (anthropic, Vertex AI, your LLM gateway or the main
  provider) and, while chat follows it, the main provider are read on every
  call in every process. A save that would leave chat unable to call its
  provider is refused before it is saved: an unknown provider, Vertex AI
  without its project or region, or Anthropic without the chat key while chat
  needs Claude. On the Claude Code engine a conversation started on Vertex AI
  asks for a new conversation after chat leaves Vertex AI.
- **AI providers in one list is on by default.** Instance settings show every
  AI provider of the instance as one list with forms, and the chat models as
  pickers in the AI area. An instance that turned it off keeps it off, and an
  unset chat provider still means Anthropic with the chat key.
