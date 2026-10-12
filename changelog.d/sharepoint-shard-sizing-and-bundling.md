### Fixed
- **Large SharePoint connections no longer turn a small incremental crawl
  into a day-long run.** A folder scope used to be sized against its whole
  drive, so on a large drive holding hundreds of folder scopes every scope
  was split into several shards. One connection planned 996 shards for 982
  changed documents, and at a few minutes of fixed cost per shard the run
  took most of a day. Each folder scope is now sized from the files the
  crawler already holds under it, even when many scopes share one
  collection. Small shards are packed several to a job,
  up to `extraction.crawler.shard_target_docs` expected documents and 25
  targets each. Each target keeps its own scope and crawl state. A shard
  that ingested nothing no longer queues a streamed facts pass. A sharded
  run no longer clears the cTag record the crawler kept from before
  sharding. That clearing ran even on failed runs, and it made the next
  re-plan download every unchanged file again. A file matched through that
  record is now copied into its shard's own state. An existing
  connection adopts the new plan on its next run triggered with
  `force_replan`.
