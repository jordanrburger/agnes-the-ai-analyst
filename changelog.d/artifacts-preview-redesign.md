### Changed
- **The new Artifacts list (`/artifacts-preview`) is redesigned to the approved
  layout.** One framed library panel: a sidebar (Library with counts, Topics,
  My labels, Trash, plus My watches and Design systems), a list with a header
  bar (search, explainer, feedback, New artifact), All · Final · Drafts with
  counts, a Live data filter and sorting, and an inline detail pane beside the
  list. The detail pane shows status (Mark as final / Reopen), owner, agent,
  access with a link to change sharing, Ask Agnes and reading-stats switches,
  comments and their settings, version history, topics and your labels, with
  Open, Copy link, Watch and Move to trash. Rows keep titles on one line, show
  an owner avatar ("You" for your own), plain-language access with an icon, and
  reveal Watch / Copy link / Open on hover or keyboard focus. Keyboard: ↑/↓,
  Enter, Esc and "/". The preview stays behind
  `features.artifacts_list_preview`.
- `GET /api/artifacts` rows carry `capabilities` (`edit`, `share`, `ask_agnes`)
  so a client can tell which settings the caller may change.
