### Fixed
- **Session analysis no longer analyses empty Claude Code transcripts.** A
  transcript with no user or assistant text (older `agnes push` clients
  uploaded files holding only Claude Code's bookkeeping lines) used to cost
  one LLM call and land in `/admin/session-analysis` as a failed "other" task.
  This could inflate the "other" share and drag down the success rate. Such
  files are now skipped before the call, on both the analyst and chat
  corpora. A data migration removes the rows they already produced: analyst
  rows with no user turn whose last message is not a user, assistant or tool
  message, with no memory signal or proposal evidence attached.

### Changed
- **Analyst session facets now count only real messages.** Claude Code
  bookkeeping lines (`attachment`, `last-prompt`, `cost-state`, …) no longer
  count as messages, so `message_count` drops to the actual conversation
  length and `last_message_role` is the last speaker. On real analyst
  sessions this lets two verdict checks fire that were silent before: the
  "ended on a tool result with no reply" rule and the "final assistant message
  complete" check. Rows extracted earlier keep their old values until the
  conversation is re-extracted.
