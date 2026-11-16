### Added
- **AI providers in one list in Instance settings.** Behind the
  `ai_settings_redesign` rollout switch (off by default; **Show AI providers as
  one list** under **AI → Advanced settings**), the AI area lists every AI
  provider of the instance: the main provider that Agnes's own AI calls use,
  each named provider, and chat's provider while chat is on. Each one shows its
  kind, the models it serves, whether its key is saved and what uses it.
  Providers are added, edited and removed through forms instead of the
  **AI company** fields and the **Named providers** JSON. The forms save
  through the same settings and key routes, so `agnes admin config export` and
  `apply` are unchanged and no call is routed differently.
  `GET /api/admin/server-config/overview` returns the list as `ai_providers`
  while the switch is on. See
  [Instance settings](/documentation/admin-guide#ai-providers-in-one-list).
