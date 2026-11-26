### Added
- **A contract for document sources.** A connector that hands over documents (a wiki, Confluence, a file share) implements
  two methods, `changes(cursor)` and `download(stable_id)`, and `sync_documents` writes the documents into a collection,
  chunks and embeds them, removes deleted ones and returns the cursor to continue from. A failing document is reported and
  retried on the next run. See `docs/document-sources.md`. SharePoint keeps its own writer for now.
