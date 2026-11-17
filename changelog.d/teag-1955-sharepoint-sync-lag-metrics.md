### Added
- **Operators can alert when a SharePoint connection stops catching up.** `/metrics` now reports, per
  connection, how long ago its oldest drive committed a content round
  (`agnes_sharepoint_content_stale_seconds`) or whether a drive has none yet
  (`agnes_sharepoint_content_unsynced`), read its permission changes
  (`agnes_sharepoint_acl_stale_seconds`), and whether a running crawl has stopped making progress
  (`agnes_sharepoint_crawl_stalled`). The values are read from the database at scrape time, so a
  stall that logs nothing still shows. The Datadog agent ships them as `agnes.sharepoint.*`.
