### Changed
- **A SharePoint crawl now fails with `CrawlInvariantViolated` when Microsoft
  Graph returns a file with neither a cTag nor an eTag**, instead of indexing
  it without tracking it. Such a file could never be deleted from a folder
  shard, so it would stay searchable after its delete in SharePoint. The run
  is recorded `failed` and its error names the connection, scope, item id and
  the item's keys (never its content; never its name or path on an anonymized
  scope). See `docs/sharepoint-extraction.md` → *Troubleshooting quick table*.
