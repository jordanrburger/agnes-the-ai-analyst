### Changed
- **A per-reader report with certified numbers from your connected tools opens with your last numbers at once.**
  It no longer waits for a fresh fetch: your own last good numbers show
  straight away, one refresh runs behind them, and the numbers update when it
  finishes. When the shown numbers are older than one refresh period, from an
  earlier day, or the last update failed, the status bar and the artifact
  viewer's data menu say **Numbers as of** the time the oldest shown number was
  fetched (and **The last update failed.**), and name numbers not computed yet
  or not shown. Numbers
  from an earlier day keep the period they were computed for. A refresh that
  fails for a passing reason (timeout, busy or rate-limited tool, daily fetch
  limit, partial answer, upstream error) keeps your last numbers with a note
  instead of blanking them. Last numbers are kept for that reader only, for
  `artifacts.limits.viewer_result_retention_s` (72 hours by default), and every
  open re-checks access, so a revoked grant, changed query or new
  certification still hides them on the next read.
