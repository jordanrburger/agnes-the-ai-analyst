### Changed
- **Push alerts carry the recipient's new Needs you count and when it was
  read.** Every alert now includes `agnes_badge`, the recipient's count of items
  newly waiting on them, and `agnes_badge_as_of`, the database time it was read
  in epoch milliseconds; `GET /api/notifications/unread-count` returns that time
  as `needs_you_new_as_of`, so a client can keep the newest count. Alerts keep
  their existing badge.
