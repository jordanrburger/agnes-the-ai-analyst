### Added
- **Alerts for the owner of an app.** The owner of a hosted app is told when a deploy succeeds or fails and
  when the app errors, on the Agnes bell, their own Telegram chat, any number of Slack channels and signed
  webhooks, chosen per app in a new Alerts section of the app's page. Repeats of the same app error, and of the same
  deploy failure on Telegram, Slack and webhooks, alert once per cooldown. Also `agnes app alerts`, the MCP tools `data_app_alerts` and `data_app_alert*`, and
  `GET`/`PUT /api/data-apps/{slug}/alerts` with its Slack channel, webhook, test and delivery log routes.
  Off by default behind the `data_app_owner_alerts` switch (`features.data_app_owner_alerts_enabled`);
  `data_apps.alerts.cooldown_minutes` and `data_apps.alerts.tests_per_hour` tune it.
