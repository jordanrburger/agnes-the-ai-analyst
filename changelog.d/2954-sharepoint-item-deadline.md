### Fixed
- **A SharePoint crawl no longer sits on a single file for hours.** The per-item
  time bound (`extraction.crawler.item_timeout_s`) only covered the conversion
  child, so a stalled download or a blocked ingest kept a shard on one file with
  no checkpoint while its job kept heartbeating, which left the parent run open
  and made webhook-triggered crawls refuse to start. The setting now bounds the
  whole per-item path: when it expires the file is counted as an error with
  reason `item_timeout`, queued for retry as a `timeout`, and the shard moves on.
  `0` still disables the bound. See `docs/sharepoint-extraction.md`.
