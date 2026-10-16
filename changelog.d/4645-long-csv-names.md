### Fixed
- **A CSV or Excel file with a long name uploaded to a collection becomes a
  table you can query again.** A file name of 24 characters or more, or a
  workbook whose sheet names made the name longer, gave a table name over 64
  characters, so the table was saved but never got its query view and the file
  ended `needs_review` with `table_view_unavailable`. Table names are now cut to
  fit, and a name that still would not fit is refused before anything is
  written. Files already stuck recover with a re-ingest.
- **A re-ingest that fails the same way no longer asks for another re-ingest.**
  When the same query views are still missing for the same reason after a
  re-ingest, and the reason is not an unavailable analytics database or a
  failed rebuild, the file page and the collection's file list say that
  re-ingesting will not help and to contact the operator. The file's
  `processing_detail` names why each view check failed (`view_errors`:
  `view_missing`, `view_unreadable`, `analytics_db_unavailable` or
  `rebuild_failed`; the full error stays in the server log).
