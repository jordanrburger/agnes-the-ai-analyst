### Fixed
- **Token totals from uploaded Claude Code sessions were over-counted, and
  every cost derived from them with it.** Claude Code writes one assistant
  message as several transcript lines (one per content block: thinking, text,
  each tool call) and repeats the same `message.id` and the same usage on each
  of them. The usage processor added the usage of every line, so a message
  split over three lines was billed three times: measured on 15 real
  transcripts, 603.1M tokens against 343.0M actually used (1.76×; 2,627 lines
  for 1,455 messages). Affected: the token columns of the session summary and
  the per-turn rows, and so the cost column of the admin sessions browser,
  admin adoption cost, `/api/me/stats/tokens`, and the `agnes_sessions` /
  `agnes_turns` tables. Usage is now counted once per `message.id` (the line's
  own `uuid` when a line has no id) by one helper that the session summary,
  the per-turn rows and the transcript viewer's header all read, so the three
  can no longer disagree. A turn row is keyed by the `uuid` of the message's
  first line, which stays put when a session uploaded mid-message grows. The
  session's assistant-message count and its primary model were skewed the same
  way and follow the same rule now: a message is counted once however many
  lines it spans, and the primary model is the one that wrote the most
  messages, not the most lines.
  Chat-exported sessions were never affected. **Existing data corrects
  itself:** the usage processor version moves 11 → 12, so every session on
  disk is reprocessed over the following scheduler ticks; each reprocess
  rewrites the session's summary and, on Postgres, deletes the per-line turn
  rows the old version wrote for it (never a row the current version wrote). Expect token and cost figures for Claude
  Code sessions to drop as the backlog drains, one session at a time, with a
  session's summary and its turn rows always corrected together. No operator
  step is needed, and `agnes admin telemetry reprocess` is not: it would only
  empty the summaries first. Turn rows of a session whose file is no longer
  on disk are not reprocessed and keep their old values.
