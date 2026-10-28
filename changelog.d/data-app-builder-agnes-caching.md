### Changed
- **The data-app builder skill now explains caching the Agnes way.** The vendored
  caching guide only covered Keboola Snowflake workspaces, so an agent asked to
  cache an app's queries had no recipe. `data-app-builder` 1.1.0 adds
  `references/caching.md` to `agnes-data-apps-extras`: a TTL cache around
  `runQuery`, keyed per viewer in viewer data identity, with refresh and
  freshness-check guidance.
