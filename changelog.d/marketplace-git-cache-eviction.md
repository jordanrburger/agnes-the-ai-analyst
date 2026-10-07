### Fixed

- **The marketplace git cache no longer grows until the data disk is full.**
  `/marketplace.git` keeps one bare repo per distinct plugin set under
  `DATA_DIR/marketplaces/git-cache/`, and a content or permission change
  creates a new one beside the old, which was never removed. Building a new
  repo now also starts a background sweep that removes abandoned in-flight
  builds, repos idle for 7 days, and then the least recently served repos
  until the cache fits `marketplace.git_cache_max_mb` (default 5120, editable
  in `/admin/server-config`). A repo served or built in the last 30 minutes is
  never removed, and a removed repo is rebuilt on its next request. The first
  sweep after upgrading clears the backlog an instance has accumulated.
