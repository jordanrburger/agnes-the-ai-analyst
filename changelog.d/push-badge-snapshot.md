### Changed
- **The iPhone app can show one badge across several Agnes servers.** Every
  push alert and every retract now carries that server's count of items newly
  waiting on you (`agnes_badge`) and the server time it was read
  (`agnes_badge_as_of`), and `GET /api/notifications/unread-count` returns the
  same time as `needs_you_new_as_of`, so the app can keep the newest count per
  server and sum them. Alerts keep their existing badge for older app builds.
