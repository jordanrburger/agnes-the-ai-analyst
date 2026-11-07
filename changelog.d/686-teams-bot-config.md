### Added
- **Admins can prepare a Microsoft Teams bot.** The new `teams_bot` switch
  (off by default) adds a Microsoft Teams card to the integrations settings,
  where admins store the bot's app password in the vault and copy the
  messaging endpoint to give their Azure Bot, and the `teams.app_id`,
  `teams.tenant_id` and `teams.app_type` settings (single or multi tenant).
  The same is available through `/api/admin/teams-secrets` and
  `agnes admin teams-secret status|set|clear`. The bot does not answer in
  Teams yet; chatting with Agnes in Teams follows in the next releases.
