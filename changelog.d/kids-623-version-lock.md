### Added
- **Version lock for certified queries in artifacts.** An owner or Editor can keep a certified query entry on the
  version that is certified now, when publishing (`"lock": true` on the entry) or later in the artifact's Data
  settings, with `agnes artifact data-settings --lock/--unlock`, `certified_locks` in REST and MCP. The entry keeps its
  SQL, parameters and MCP inputs; once a newer version exists its numbers are shown as unverified, *locked to an
  earlier definition*, and they are hidden when the locked certification is revoked. Unlocking follows the newest
  version again.
