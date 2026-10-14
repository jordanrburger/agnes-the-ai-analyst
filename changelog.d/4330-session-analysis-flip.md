### Changed
- **`/admin/session-analysis` is now the React page.** The same numbers,
  conversations, audit checks and topics, with Overview, Conversations and
  Audit as tabs, the conversation detail and a topic's members in side panels,
  and the prompt and vocabularies in a dialog. The window, corpus, tab, filters,
  audit check and category ordering and search are kept in the URL. On an
  instance that runs the DuckDB app-state backend the page says it needs
  Postgres instead of drawing an empty dashboard. The previous page stays
  available at `/_legacy/admin/session-analysis` for comparison.
