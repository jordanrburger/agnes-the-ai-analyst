### Added
- **`agnes semantic-model cache-status`** checks the local semantic-layer
  cache `agnes pull` writes to `semantic/<slug>/` against its own TTL and,
  once expired, against the server's current `content_hash` — replacing the
  previous prompt instruction asking the agent to compute cache age and
  compare hashes by hand. Reports each slug as fresh, stale-but-unchanged,
  stale-and-changed, or no local cache, and exits non-zero only when a slug
  is confirmed stale and changed.
