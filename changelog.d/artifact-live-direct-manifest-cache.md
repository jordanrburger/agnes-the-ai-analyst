### Added
- **Live-data artifacts can skip re-checking their queries on every request.**
  With the new rollout switch `artifact_live_direct` (off by default) a server
  checks an artifact version's queries once and keeps the result in memory, so
  opening a per-reader report no longer downloads and parses its query set for
  every query it shows. A new version, a change to the artifact's remote-table
  setting, a SQL size or parameter limit, or a remote table in the catalog
  (seen within 30 seconds) makes it check again. While the switch is on, a
  query that reads a remote table is also refused when it runs if the artifact
  does not allow remote tables.
