### Added
- **Skills can say what they do for you.** The skill builder has optional
  "What it does" (one outcome sentence, up to 120 characters) and "Try asking"
  (one example question) fields, read from a skill's `SKILL.md` frontmatter and
  from a plugin's `plugin.json` or `marketplace-metadata.json`.
  `agnes store publish-md` / `edit-md` and the `store_publish_markdown` /
  `store_edit_markdown` MCP tools take matching `what_it_does` / `try_asking`
  options. No migration needed.
- `GET /api/library/page` returns the data behind the Library page (tabs,
  sections with rows, definitions, add-menu availability, and for each row the
  caller's own agents that use it as `used_by`) for an interactive session.
  `GET /api/library/folders/{collection_id}/files` returns a collection's files
  as Library rows, with search, and `GET /api/library/facets/{facet}` is a
  typed facet typeahead that rejects a `limit` outside 1 to 200.
- A personal connection's sign-in can return to the page that started it
  (`?origin=library` on the authorize link).

### Changed
- Connection status reads Connected, Sign-in expired or Sign in needed on the
  connections page. Reconnect and Replace token are secondary once you're
  connected, Disconnect and Remove are quieter, a saved token confirms "Token
  saved.", and dates show as readable dates.
- Dialogs built on the shared dialog pattern (confirmations, result dialogs
  and form dialogs) use the design-system modal, the same look as the Share
  dialog.

### Fixed
- The marketplace delete and plugin disable confirmations show the labels of
  their checkboxes again.

### Internal
- The React Library page is built and staged behind the server-rendered one
  (`web/pages/library.json` state `staged`): Overview, Skills, Data, Files,
  Apps and Connections tabs, saved views, a details panel with Used by,
  connection sign-in and sharing, folders with drag and drop, and upload,
  move and new-folder dialogs. `/library` keeps serving the current page until
  a later PR flips it.
