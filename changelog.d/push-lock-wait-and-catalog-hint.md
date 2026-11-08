### Fixed

- **Every session uploads when several Codex or Claude Code sessions end at
  once.** A session upload that found another upload running gave up
  silently, so its session stayed on the laptop until someone ran
  `agnes push` by hand. It now waits up to ten minutes for the running upload
  to finish, then uploads its own session, and it checks the workspace's
  content-export setting again once it gets its turn.
- **A query on a table you cannot see, or one that does not exist, points you
  at `agnes catalog`.** The refusal used to send you to an admin even for a
  mistyped table name.
