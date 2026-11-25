### Fixed
- **The daily ops export now runs shortly after midnight UTC on every instance.**
  A run used to be due 24 hours after the previous attempt, so each instance
  exported at whatever hour it was set up and slipped a few minutes later every
  day, and the previous day's numbers could arrive in the afternoon. With
  `ops_export.interval_hours` of 24 or more a run is now due at a fixed slot
  between 00:10 and 01:10 UTC, the minute chosen per instance name, and starts by
  about 02:10 UTC. Shorter intervals and the retry backoff are unchanged. An
  instance moves to its slot at the first UTC midnight after the upgrade.
