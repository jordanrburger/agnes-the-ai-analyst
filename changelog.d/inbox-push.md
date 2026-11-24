### Added
- **The iPhone app gets a push notification for every Inbox notification**, not only for chats. It names the agent or
  area and a fixed line, with the title of an artifact or workflow you can open at that moment, never the
  notification's own text. Work that needs you comes with a sound, updates silently; reading, handling or deleting the
  item removes the push notification again. It needs an app version that registers for it, each phone can be set to
  Everything or Only what needs me, and items older than `push.inbox_max_age_minutes` (30) are not pushed. Beyond
  `push.inbox_burst_limit` (5) per phone and minute the rest arrive as one summary. Same
  `push_notifications` switch. `GET /api/notifications/{id}` and `agnes notifications show <id>` read one item.
