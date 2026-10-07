### Fixed
- **A SharePoint crawl no longer sits on a single file whose download never
  finishes.** The per-item time bound (`extraction.crawler.item_timeout_s`) only
  covered the conversion child, and the download's own timeout applies per read,
  so a response that kept trickling bytes held its shard on one file with no
  checkpoint while the job kept heartbeating, which left the parent run open and
  made webhook-triggered crawls refuse to start. The same setting now also caps
  the whole download, retries included, at the size-scaled conversion budget:
  when it expires the file fails as `download_failed`, stays in the retry
  backlog, and the shard moves on. `0` still disables the bound. See
  `docs/sharepoint-extraction.md`.
