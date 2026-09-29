### Changed
- **The artifacts reader menu is reorganised for readers.** The corner button
  is now a hamburger "Document menu" and the panel is grouped instead of one
  long, scrolling list: a status block (version, draft/final, "Available until",
  "Reads are recorded", live-data freshness), then Copy link and Comment, a
  *Read* group (Present as slides, Version history, Download Markdown), an *AI*
  group (one chat row — Ask Agnes, or Open in Agnes chat — and Copy for an AI
  assistant) and a footer with Manage document and About artifacts. The inert
  "Suggest changes" row, the developer instructions, the owner-facing footer
  and the reader-host "Sign out" row are gone. See `docs/artifacts.md` →
  *The reader menu*.

### Added
- **Authors choose which shortcuts the reader menu shows.** A new
  `reader_menu_hidden` setting (a deny-list of `copy_link`, `comment`,
  `present`, `versions`, `markdown`, `chat`, `copy_for_ai`, `about`) is
  editable in the artifact's *For readers* panel, on
  `PATCH /api/artifacts/{id}`, with `agnes artifact settings
  --reader-menu-hide`, and through the MCP `artifact_settings` tool. Hiding a
  shortcut does not restrict access through its URL; the status block cannot
  be hidden. Postgres migration `0173`.
