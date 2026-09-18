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

- **A report that keeps failing no longer blocks the ones behind it.** A
  transient send failure now records the attempt and schedules the next one
  with bounded exponential backoff (migration `0126_issue_send_backoff`).
  Before this the window was oldest-first with a limit and a transient failure
  wrote nothing, so reports the tracker kept refusing held the head of the
  queue indefinitely and newer reports were never attempted at all — outbound
  support stopped entirely, silently.
- **A report whose screenshot is still uploading is no longer filed without
  it.** The expectation is persisted, so the retry worker defers the same way
  the write path does instead of racing the upload and recording a key the
  attachment can never be added to. Bounded, so a capture that never arrives
  costs a delay rather than the report.
- The admin unlink route also releases the report's comments from their own
  permanent send failures (`released_comments` in the response). That stamp was
  documented as clearable and had no route back short of SQL.

- **A stuck comment thread no longer starves newer ones.** The mirror of the
  report backoff, for the half the first fix missed (migration
  `0127_issue_comment_send_backoff`): threads whose oldest reply the tracker
  keeps refusing filled every tick and a newer thread's reply was never
  attempted. The schedule governs which threads are offered, never the order
  within one — a reordered thread is permanent.
- **Resolving a report while it is being filed now wins.** The outbound
  request can take 30 seconds and the local Resolve was free to commit during
  it, after which the tracker took ownership of a report Agnes had closed and
  its next snapshot reopened it. The filing UPDATE and `resolve()` now guard on
  each other, so exactly one lands.

- A backed-off comment thread now stands down as a whole. Holding back only
  its oldest reply left the later ones in the window, where delivery refused
  every one for not being the thread's oldest unsent comment — so a stalled
  thread still consumed its slice of every tick without sending anything.
- A report can no longer end up both filed and permanently failed. Two senders
  in flight, one answered with a key and one refused, used to be able to write
  both markers: the report then looked filed (so the local Resolve was
  refused) while its comment thread was dropped from the outbound queue for
  ever. The two writes now guard on each other.
