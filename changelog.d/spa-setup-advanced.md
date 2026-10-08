### Changed
- **The advanced setup guide (`/setup-advanced`) is now a React page.** It
  renders the same guide — VS Code layout, recommended plugins, second
  opinions, skills, rules and hooks, project workflows, cost tips — with an
  "On this page" contents list, each section in its own card, and every
  command in a click-to-copy field. The
  section anchors other pages link to (`#vscode`, `#yolo`, `#claude-plan`)
  are unchanged. The text now comes from the new `GET /api/setup-advanced`,
  which returns it as Markdown with the instance's brand and workspace
  folder name filled in. The old server-rendered page is removed.
- **Code blocks in React documentation pages wrap long lines** instead of
  scrolling sideways, so a long command is readable in full and keyboard
  users no longer meet a scroll area they cannot focus.
