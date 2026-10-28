### Changed
- **BREAKING** **Publishing an artifact version no longer overwrites a version
  someone published meanwhile.** A publish whose `base_version` is no longer
  the latest live version is now refused with `409 base_not_head` (naming the
  latest) by default on every surface: REST `require_head` defaults to `true`,
  MCP `artifact_update(require_head=True)` is the default, and `agnes artifact
  update` checks it unless given `--no-require-head`. The CLI and MCP clients
  always send the value, so an explicit `require_head: false` /
  `--no-require-head` still publishes from an older version on purpose.
  "Latest" is the newest live version, not a pinned head.
- **An artifact keeps up to 9999 versions by default** (was 50).
  `artifacts.limits.max_live_versions` still overrides it, and a publish past
  the cap is still refused with `409 retention_full`, never silently evicted.
