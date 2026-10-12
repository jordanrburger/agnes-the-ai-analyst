### Fixed
- **The admin session list no longer opens on a page of empty sessions.** On
  Postgres, sorting by start time newest-first put every session without a
  start time (an uploaded transcript holding no messages) on top, and sessions
  that shared a sort value could repeat or go missing between pages. Sessions
  without a value now sort last on both backends, with a stable tie-break.
- **`agnes push` no longer uploads a Claude Code transcript that holds no
  messages** (an empty file, or one with only Claude Code's bookkeeping lines).
  Such uploads showed up as zero-length, zero-token sessions. The transcript is
  uploaded as soon as it gets its first message.
