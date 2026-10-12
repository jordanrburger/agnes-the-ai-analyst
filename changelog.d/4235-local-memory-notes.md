### Added
- **A Claude Code or Codex session can offer "shall I remember this in Agnes?" and save
  the note once you say yes.** `agnes memory notes add|suggest|list|remove` and
  `POST /api/me/memory/notes` write to the same notebook your web chat uses, accept the
  token `agnes auth login` stores, and record which laptop session a note came from; the
  hosted `remember` MCP tool takes a personal access token too. The generated workspace
  `CLAUDE.md` carries the recipe (ask once, write only after a yes, repeat the undo line)
  wherever user memory is turned on. Closes #4235.
