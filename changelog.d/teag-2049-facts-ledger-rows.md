### Added
- **A switch to keep the fact-extraction ledger in one row per document.** `extraction.facts.ledger_rows_enabled`
  (`extraction_facts_ledger_rows`, off, in `/admin/server-config` under Fact extraction) moves a connection's
  per-document ledger out of one JSON value that every checkpoint rewrote as a whole and into the table
  `sharepoint_facts_docs`, so a checkpoint writes only the documents that changed. A connection moves the
  first time it is read or written while the switch is on and stays on rows afterwards. Postgres only; the
  file backend is unchanged. Space already lost to earlier rewrites is returned to the operating system by a
  one-off table rewrite in a maintenance window, which an operator runs.
