### Added
- **`knowledge_search` finds your own notes, labelled.** Every `knowledge` hit
  now carries `origin` and `origin_label`: `organisation`, `your note` (your
  own Memory Notes, found only by you) or `agent note` (the session's agent).
  Notes are never recorded as retrieved.
- **`agnes pull` copies your notes to your workspace** as
  `.claude/rules/agnes_memory.md`, for Claude Code on your computer. In a git
  repository it adds the file to a `.claude/rules/.gitignore` and checks with
  git that the file is ignored and untracked; when it is tracked or a rule
  re-includes it, the pull leaves the notes out and reports why instead of
  risking a commit. The notes come from
  `GET /api/memory/bundle?include=personal`, which answers them only to the
  person's own sign-in or personal access token, never to a chat session's
  token, a connector token or an admin viewing as the person.

### Fixed
- **An admin viewing as someone no longer sees that person's Memory Notes** on
  `GET /api/me/memory/notes`; the route answers `403 view_as_not_allowed`.
