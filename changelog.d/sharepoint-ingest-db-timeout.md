### Fixed
- **A SharePoint crawl no longer waits indefinitely on the database while
  storing a document.** The crawl's ingest, rename and delete steps now run
  their Postgres transactions with a lock and statement timeout equal to
  `extraction.crawler.item_timeout_s` (default 300 s, `0` disables). A
  blocked write is cancelled and rolled back: the document fails as
  `ingest_failed` and stays in the retry backlog (never marked doomed, given
  up after five attempts like any failure) instead of holding its shard open. Other Postgres work in the process is unaffected. See
  `docs/sharepoint-extraction.md`.
