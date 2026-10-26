### Added
- **`/agnes-private` can work in every folder, not only in the workspace**, behind
  the new `features.agnes_private_everywhere` switch (off by default, editable in
  Server configuration). With it on, `agnes init`, `agnes onboard` and
  `agnes update` install the command in the Claude Code user configuration
  (`~/.claude/commands/agnes-private.md`, or `$CLAUDE_CONFIG_DIR/commands/`) and
  remove the copy in the workspace's `.claude/commands/` (Claude Code does not
  support one command name at both levels); with it off, the command stays in the
  workspace and a user-level copy Agnes installed is removed. The CLI reads the
  switch from the `agnes-private-everywhere` token of the server's
  `X-Agnes-Accepts` header on its next `agnes update`. The command runs without a
  permission prompt.

### Fixed
- `agnes mark-private` run in a folder outside any Agnes workspace still tells the
  server to erase that session's content from live session telemetry, and no
  longer writes `.claude/` files into that project folder.
