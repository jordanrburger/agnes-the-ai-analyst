### Changed
- **Collections chunks without a vector get one much sooner.** The
  `corpus-chunks-embed` backfill used to run for one minute every 15 minutes
  on a single thread. Now, while chunks are still missing a vector, each run
  queues the next one, at a lower priority than other queued jobs, so the
  backfill runs back to back until done. The model also encodes on half the
  container's CPUs, up to four threads. A corpus of a million chunks now takes
  about a day instead of one to two weeks.
