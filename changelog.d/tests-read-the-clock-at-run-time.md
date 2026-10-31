### Internal
- Two tests read the clock when they run instead of when pytest collects them:
  the still-claimed promotion case and the release-cut tests' expected
  version. A slow shard, or one that crossed midnight on a Sunday in Prague,
  could otherwise compare a stale time against the real clock.
