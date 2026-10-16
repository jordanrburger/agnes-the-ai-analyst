### Changed
- **`/agnes-private` now works in every folder, not only in the workspace.**
  `agnes init`, `agnes onboard` and `agnes update` install the command in your
  Claude Code user configuration (`~/.claude/commands/agnes-private.md`, or
  `$CLAUDE_CONFIG_DIR/commands/`) and remove the copy they used to put in the
  workspace's `.claude/commands/` (Claude Code does not support one command name
  at both levels), so every existing user gets it on the next `agnes update`.
  In a session started outside the workspace, `agnes mark-private` still tells
  the server to erase that session's content from live session telemetry; it
  records the mark in the workspace's private list when a workspace is set up
  on the machine and writes no file into the project folder otherwise. The
  command runs without a permission prompt in any folder. Other Agnes slash
  commands stay in the workspace. A template repository that ships its own
  `.claude/commands/agnes-private.md` loses that copy on the next update.
