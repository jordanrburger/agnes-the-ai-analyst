### Added
- **Session analysis shows the Conversation Taxonomy as a hierarchy.** With
  the new `session_analysis_hierarchy` switch on (off by default), the
  Overview of `/admin/session-analysis` lists every Theme with its
  Categories and their Topics, each with conversations, share, success and
  its 4-week trend, the behavioral share of failures and memory signals per
  conversation; a **What changed** feed of taxonomy events since a chosen
  date; and a drill-through panel per node with its health, members and
  history, where an admin renames, moves, merges or retires it. The
  Conversations tab gains Theme and Topic filters and a text search over
  labels and summaries (`q`, `theme` and `topic` on
  `GET /api/admin/session-analysis/facets`; `trend` on
  `GET /api/admin/session-analysis/taxonomy`).

### Changed
- **The session analysis Conversations and Audit lists page through the
  URL.** The page number is a `?page=` link, so a reload or a shared link
  opens the same page.
- **The Categories search box on session analysis keeps its text in `?find=`
  instead of `?q=`.** `q` now names the Conversations text search, so an old
  link with `?q=` opens the page without the Categories filter.
