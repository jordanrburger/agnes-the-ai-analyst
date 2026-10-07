### Changed
- **Notifications separate what needs you from everything else.** The page now
  opens with **Needs you**: access requests, scheduled agents that failed or
  ask something, expiring artifacts, live data held for review and, for admins,
  the admin queues grouped on top. An item stays there until the work is done,
  even after you read it, and then moves to **Updates** with how it ended
  ("Approved by …", "A later run succeeded", "Expiry date changed",
  "Queue cleared", "Agent deleted"). Updates are grouped by Today, Yesterday,
  This week, Last week and Earlier, a handled item sits at the time it was
  handled, and **Mark updates as read** leaves Needs you alone. Every row names its type, has a button named for its
  action and opens on click; on a phone the list is a column of cards.
- **The bell counts what needs you.** Its number is the work waiting on you,
  each admin queue counted once; it is highlighted while something in it is
  new since you last opened Notifications and grey once you have looked. A
  separate dot shows unread updates.

### Added
- `GET /api/notifications` takes `section=needs_you|updates` and returns
  `needs_you` and `resolution` on each item; `GET
  /api/notifications/unread-count` adds `needs_you`, `needs_you_new` and
  `updates_unread`; `POST /api/notifications/read-all` takes `section`.
  `agnes notifications list` gains `--needs-you` and `--updates` and marks
  waiting work with `!`, and `agnes notifications read --all` takes the same
  two flags; the `notifications_list` and `notification_mark_read` MCP tools
  take `section`. The list is ordered by most recent activity, so a handled
  item sorts by when it was handled.
