### Changed
- **A SharePoint connection in document mode shows when its content last
  synced, not its last crawl.** With `sharepoint.read_model: document`, the
  content delta keeps documents current and the crawl stops running on a
  schedule, so the card's "Last run" kept showing an old crawl date and read
  as a stopped sync. When every drive of a connection is managed by the
  content delta, the source card and the Data sources list show **Last sync**
  (the oldest drive's last completed content round) and hide the crawl's
  Last run and Next run; its Crawls list keeps only crawls from the last
  7 days, so a crawl started by hand still shows. Connections in the
  collection model are unchanged.
- **No more "SharePoint crawl overdue" for a connection in document mode.**
  The crawl-overdue watcher now skips a connection whose drives the content
  delta all manages, because it is not crawled on a schedule; an open item for
  it is resolved as "No longer crawled on a schedule".
