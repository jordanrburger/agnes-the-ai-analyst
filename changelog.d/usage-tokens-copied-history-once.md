### Fixed
- **Token usage of a forked Claude Code session was counted twice for its
  user.** Forking a session (`--fork-session`, or the desktop app's fork)
  starts the new transcript with a copy of the earlier history, and the copied
  lines keep the same `message.id`, `requestId`, line `uuid` and usage. Each
  uploaded file was summed on its own, so a user who had both files on the
  instance was charged for the copied messages once per file: one fork run
  against the API reported 145,348 tokens where 87,255 were billed. How much
  this adds up to depends on how often people fork. Measured on 602 real
  transcripts, 515 of 60,462 messages sat in more than one file (1.03 % of all
  tokens) across every project folder of one machine, and 75 messages (0.08 %)
  within a single workspace folder, which is what one `agnes push` uploads;
  the forked sessions themselves were over-stated by 1 % to 88 %. On Postgres
  the usage processor now records each message under one session file per
  user. A forked session reports only the calls it made itself (a fork that
  was never continued has none, which the sessions browser shows as a dash),
  and its history stays with the session file that was recorded first, which
  in the normal flow is the original. A user's sessions therefore add up to
  what was billed on every surface that sums them: the admin sessions browser,
  admin adoption cost, `/api/me/stats/tokens`, and the `agnes_sessions` /
  `agnes_turns` tables. The transcript viewer's header and per-turn costs
  leave the copied history out too, so they agree with the session's summary.
  **Existing data corrects itself:** the usage processor version moves 12 →
  13, so every session on disk is reprocessed over the following scheduler
  ticks, and where two files both hold a message the one whose name sorts
  first keeps it. Not changed: the summary's message, tool and duration
  columns still describe the whole file; instances on the DuckDB app-state
  backend, which has no per-turn table to consult, keep counting the copied
  history in both files; a session whose file is no longer on disk is not
  reprocessed.
