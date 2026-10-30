### Added
- **Issue reports sent to the support tracker can leave the admins' Needs you.** With the new
  setting "Leave reports sent to the support tracker out of Needs you" (rollout switch
  `admin_queue_skips_linked_reports`, off by default, #5736), a report that reached the tracker gets no
  admin item, an item already open for it is marked handled with "Sent to the support tracker", and the
  `/admin` count leaves it out. Clearing its tracker link while it is still open brings it back as new.
  The report stays listed on `/admin/issues`.

### Fixed
- **A queue no longer resets when an item arrives while the admin queue is being checked.** The
  notification run asks for the queue's count again before treating it as switched off, so a report
  filed mid-run no longer folds every open item into a "from before the Inbox" summary.
