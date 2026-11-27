### Changed
- **A paused app frees its memory after four hours, and an app nobody opened
  goes to sleep.** An app asleep in pause mode used to keep its memory until
  the next redeploy or host restart. Now the idle sweep removes its container
  after "Free a paused app's memory after" (`data_apps.stop_paused_after_s`,
  default 4 hours, 0 keeps paused apps paused), and its next visit starts it
  again, as in recreate mode. An app can carry its own time
  (`stop_paused_after_s` in `PATCH /api/data-apps/{slug}`, `agnes app set
  --stop-paused-after`, MCP `data_app_set_settings` and the app's Settings
  tab): an owner may set a shorter one, an admin any (`403
  stop_paused_after_above_limit`). Idle time now counts from the last request
  or the last deploy, whichever is newer, so an app nobody has opened since its
  deploy goes to sleep too, and a fresh deploy gets its full idle time.
