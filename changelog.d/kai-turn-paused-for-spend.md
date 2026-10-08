### Fixed
- **A chat answer the kai engine pauses to prevent runaway spend now says so,
  instead of looking stuck.** The engine's per-turn spend fuse stops a turn
  that uses an unusually large amount of AI in one go and stops its
  background subagents with it; Agnes used to end that turn as an ordinary
  answer whose last line was a dangling "*Compacting conversation...*". The
  turn now ends on a notice that it was paused, that background tasks were
  stopped, and that "continue" resumes it: a warning with a **Continue**
  button in the web chat, a reply in Slack, and a `RUN_ERROR` with code
  `turn_paused` on the AG-UI stream. The notice is persisted, so it is still
  there after a reload. See `docs/cloud-chat.md` → *Which engine events reach
  the client*.

### Changed
- **The engine's compaction status lines are no longer part of the answer.**
  "*Compacting conversation...*" is now an `activity` frame of the new kind
  `compacting` ("Compacting the conversation…" beside the waiting dots), and
  "*Conversation compacted.*" returns the label to "Thinking…". Neither is
  streamed as text or persisted in the answer.
