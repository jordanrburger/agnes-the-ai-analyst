### Added
- **Chat can run without a Claude provider.** Behind the
  `ai_settings_redesign` rollout switch, chat on the Copilot engine starts
  with no Anthropic key when every model it picks by itself (**Model for
  chat**, **Model for agent runs**, and the three models **Automatic** picks
  from when either is left on it) is a named provider's model that can run
  now, so an instance whose only AI provider is OpenAI or OpenAI-compatible
  can run chat. While chat has no Claude provider, the chat model pickers show
  Claude models as unavailable with the reason, a save that would make chat
  need Claude again is refused next to the setting that does it
  (`422 chat_no_claude_provider`), the **Chat key** card says no key is
  needed, and a Claude call that still reaches the broker answers
  `503 chat_no_claude_provider` instead of going upstream without a key. The
  chat readiness response adds `runs_without_claude`. The `kai-agent` and
  `claude-code` engines still need Claude. See
  [Instance settings](/documentation/admin-guide#ai-providers-in-one-list).
