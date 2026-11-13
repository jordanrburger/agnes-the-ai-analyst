### Added
- **Chat can use the main AI provider.** A new value `chat.llm.provider: main`
  sends chat's Claude calls to the instance's main AI provider (the `ai:`
  section) when it is Anthropic or Google Cloud (Vertex AI): with the main AI
  key, or in the main provider's Google Cloud project, so one provider and one
  key serve both Agnes's own AI calls and chat. Behind the
  `ai_settings_redesign` rollout switch, **Use the main provider…** on the
  **Chat's provider** card in the AI area switches chat over after a
  confirmation, and **Give chat its own provider…** on the main provider's card
  switches it back; both apply after a restart. The action is unavailable, with
  the reason, when the main provider can't run chat. Saving `main` is refused
  while the switch is off, beside another main provider kind, beside
  `chat.llm.auth: workload_identity` or with `LLM_DISPATCHER_URL` set, and chat
  does not start on such a configuration. Nothing changes for an instance that
  does not choose it: unset still means Anthropic with the chat key.
  `GET /api/admin/server-config/overview` returns `ai_chat_main`, and the chat
  readiness response adds `follows_main`. See
  [Instance settings](/documentation/admin-guide#ai-providers-in-one-list).
