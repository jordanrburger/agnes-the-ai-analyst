### Fixed
- **A generated file now stays attached to its chat message after a
  reload.** Reopening or refreshing a conversation used to drop the
  download chip a chat agent's answer had just shown — the file was
  still there, but only reachable through the side "Session files"
  drawer. The chat history now carries which files each turn produced,
  and the chip reappears on the right message every time.
- **Helper scripts no longer crowd a chat agent's file chips.** When an
  agent leaves scripts (`.py`, `.sh`, `.js`…) in `outputs/` next to its
  real deliverable, only the deliverable gets a chip under the answer; the
  scripts stay stored and downloadable from the **Files** panel. The agent
  is also told to keep scratch scripts in `/tmp` and no longer points
  people at a side panel.
