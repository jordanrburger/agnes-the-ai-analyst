### Changed
- **The Inbox badge and Needs you count only what waits on you by name, one per row.** Shared
  admin work (admin queues, service problems, overdue crawls, connection access requests and the
  other workspace upkeep kinds) no longer counts toward an admin's badge, Needs you tab or Home
  count, and admin checks are no longer added to it. A rolled-up row (a queue's backlog, a repeated
  item) counts once instead of at its full size, so a busy workspace stops showing 99+. Admins still
  see that work: in the Inbox it sits in a separate Needs fixing group after their own items, and
  Home's Needs you card links to the admin checks to fix. `GET /api/notifications/unread-count` adds
  `needs_fixing` (the upkeep items, one per queue) and each item carries `upkeep`; the phone app
  icon follows the same personal count.
