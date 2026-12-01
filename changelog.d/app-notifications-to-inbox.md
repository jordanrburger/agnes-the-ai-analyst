### Added
- **A hosted app can send a notification to the Inbox of its owner or of the admins, and Needs you on Home counts the
  ones that need a person.** The app calls `PUT /api/data-apps/{slug}/notifications/{key}` with its own token (the
  `AGNES_TOKEN` of the running app or of a job), naming a title, an optional body, a severity, who gets it (`owner`, or
  `admins` for an app an admin owns), a tab to open and whether it needs a person. The same key updates the same item and
  `DELETE` closes it; `agnes app notifications send|close` and the MCP tools `data_app_notify` and
  `data_app_notification_close` do the same. The `data-app-builder` skill explains how to add it to an app. It is part of
  "Agent access to data apps".

### Removed
- **The Signals section of an app page and the `signals` kinds in `agnes-config/views.json`.** They are replaced by the
  notification endpoint above; the signals tables are dropped and their Inbox items are deleted.
  An app whose job still publishes signals must be updated to call `PUT /api/data-apps/{slug}/notifications/{key}` and
  redeployed: until then its signals stop reaching the Inbox.
