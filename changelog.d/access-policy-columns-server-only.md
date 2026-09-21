### Fixed
- **Access Policy modal column samples for a table beyond the post-sync profiler's
  per-source limit no longer stay permanently empty.** `GET
  .../policy/columns` now fires a one-table background profile the first
  time it finds none, and the builder polls briefly (twice, up to 9s total)
  before offering a manual retry; saving a policy never waits on this.

### Changed
- **Saving an access policy from the Access Policy modal on a distributed
  table** now sets `server_only=true` in the same save instead of requiring
  a separate "Set server_only=true" step first. The standalone toggle
  remains available as a manual fallback.
- **`agnes snapshot create` against a policied table now defaults to a 4h
  expiry** when `--ttl` is omitted, instead of no expiry at all — pass `--ttl
  none` to opt out. Unpolicied tables and any other explicit `--ttl` behave
  as before.
- **`agnes pull` now hints at `agnes snapshot create`** for any table that
  drops out of its auto-sync this run because it just flipped to
  `server_only` while the caller remained authorized.
