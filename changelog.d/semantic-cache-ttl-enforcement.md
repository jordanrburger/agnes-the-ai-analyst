### Added
- **`agnes semantic-model cache-status`** checks the local semantic-layer
  cache `agnes pull` writes to `semantic/<slug>/` against its own TTL and,
  once expired, against the server's current `content_hash` — replacing the
  previous prompt instruction asking the agent to compute cache age and
  compare hashes by hand. Reports each slug as fresh, stale-but-unchanged,
  stale-and-changed, verification-failed, or no local cache — labeling
  whether each verdict came from the local cache header alone or included a
  live server round trip — and exits non-zero when a slug is confirmed
  stale and changed, or when live verification itself could not complete.
