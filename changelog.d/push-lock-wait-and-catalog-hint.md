### Fixed

- **Every session uploads when several Codex or Claude Code sessions end at
  once.** The SessionEnd hook uploads only its own transcript, and a second
  hook that found another upload running gave up silently, so its session
  stayed on the laptop until someone ran `agnes push` by hand. A push for one
  transcript now waits for the running upload to finish, then uploads its own.
- **A query on a table you cannot see, or one that does not exist, points you
  at `agnes catalog`.** The refusal used to send you to an admin even for a
  mistyped table name.
