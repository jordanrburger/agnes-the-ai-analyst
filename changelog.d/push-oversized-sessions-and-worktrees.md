### Fixed
- **A long Claude Code session is no longer lost to the server's per-session
  size limit.** `agnes push` used to treat the server's 413 answer as final: a
  session over 50 MiB landed in `.claude/agnes-sessions-failed.txt` and was
  never uploaded again, even while it kept growing, so that work was missing
  from the Activity center. Now, when the redacted transcript is over the
  limit, push sends a compacted copy: every line stays valid JSON with the same
  keys, long text values are cut and end with a marker saying how many
  characters were removed, and ids, timestamps, `type`, model names and token
  `usage` are never touched. It tries cut lengths of 4000, 1000 and 250
  characters and sends the first that fits; a 413 from the server steps
  down to the next, shorter copy until one is accepted. The local transcript is never modified, an
  unchanged session is not re-sent, and a growing one is re-sent compacted.
  Sessions an older CLI logged as too large (a four-field `413` row) get a fresh
  attempt; 400 and 403 rows stay permanent. A session that does not fit even at
  250 characters is still logged as a permanent failure. `agnes push --json`
  gains a `compacted` count.

### Added
- **`agnes push` also uploads sessions that ran in git worktrees of your
  workspace.** Tools that run each Claude Code session in its own worktree
  keep the transcripts under the worktree's path, which push never looked at.
  Push now also lists the projects folders of every worktree that
  `git worktree list` reports for the workspace's repository (including Claude
  Code's own `<workspace>/.claude/worktrees/<name>`), and `--transcript`
  accepts a file from one of them. A workspace in a subfolder of its
  repository maps to the same subfolder of each worktree, so sessions started
  elsewhere in the repository stay out. A worktree whose folder is a different Agnes workspace is skipped, and
  when the same session id is in two folders the copy that holds a
  conversation, and then the most recently written one, is uploaded. An
  uploaded session is never replaced by a shorter copy. The export policy, `/agnes-private` and
  token redaction apply as for the workspace's own sessions, and a session id
  found in two folders is uploaded once. Without git, or outside a
  repository, push behaves as before.
