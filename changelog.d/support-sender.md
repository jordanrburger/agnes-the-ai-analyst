### Added
- **Issue reports are mirrored out to a configured support tracker.** The
  outbound half of the mirror whose receiver shipped earlier: a report filed
  after `support.cutover_at` is sent to `support.intake_url`, and the
  reporter's own follow-up comments go with it. There is no queue table — a
  report with no `external_key` and a comment with no `external_comment_id`
  are what the retry path looks for — so a send that fails is picked up again
  rather than lost. `external_error` records only failures a retry cannot fix
  and is clearable, so one bad afternoon cannot strand a report permanently.
  An instance that configures no tracker sends nothing and the feature is
  absent. Off unless `AGNES_SUPPORT_INTAKE_SECRET` and an intake URL are set.

- **A `support-sync` worker retries what the immediate send did not
  complete.** Runs on `support.retry_interval` (default 15 min) and calls the
  same delivery path the write paths do, so the two cannot drift. Reports
  before comments (a comment cannot land until its report has filed); one
  issue's thread stops at its first failure so a tracker reading it backwards
  is impossible, while other issues continue; and a tick stops at a deadline
  rather than overrunning its own interval when the tracker is unreachable.
  The scheduler row is omitted entirely on an instance with no tracker
  configured.

### Internal
- Two partial indexes back the outbound send queue (migration
  `0125_issue_send_queue_indexes`). Rows leave the pending set permanently
  once sent, so the queue stays near-empty while `issue_reports` /
  `issue_comments` grow — without these, every retry tick was a full scan of
  both tables to find nothing.

### Fixed
- The admin unlink route (`POST /api/admin/issues/{id}/unlink-external`) now
  also releases a report the outbound sender stamped with a permanent failure,
  not only one holding a tracker key. Such a report never got a key, so the
  old condition refused exactly the rows that most needed releasing — a
  mistyped intake URL could stamp a backlog with raw SQL as the only way back.
