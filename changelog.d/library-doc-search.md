### Changed
- **Library search looks inside files.** Searching the Library (Overview and Files) now also shows "Found inside
  files": passages from every collection the person can open, in the same documents block as chat answers (link to
  the source or the file page, folder, passage, where it searched, and the same failed / stopped early / still
  indexing / no match states). When no name matches, the message says "No name in the Library matches …" instead of
  "Nothing matches", so it no longer contradicts the files found inside.
- A collection page's "Found inside other files" uses the same block, so its hits link to the source, show their
  folder, and say honestly when the search failed or the collection is still indexing.
- **Ask about these from the Library.** Choosing files in Library search and picking "Ask about these" opens a new
  chat with "About <files>:" ready in the message box; the sent question carries the chosen files to Agnes as
  context.

### Added
- `GET /api/collections/search` hits carry `collection_slug`.
- Chat messages accept a `documents` item (`title`, `files`) as the thing a question is about, like a meeting or an
  issue from Home. It does not depend on the Home dashboard switch.
- `IndexBody` takes `keepFooter`, which keeps the page's footer under the "nothing matches" state.
