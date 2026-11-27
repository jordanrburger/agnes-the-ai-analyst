### Fixed
- **The daily ops export now runs shortly after midnight UTC on every instance.**
  A run used to be due 24 hours after the previous attempt, so each instance
  exported at whatever hour it was set up and slipped a few minutes later every
  day, and the previous day's numbers could arrive in the afternoon. With
  `ops_export.interval_hours` set to a whole number of days (24, 48, …) a run is
  now due at a fixed slot between 00:10 and 01:10 UTC, the minute chosen per
  instance name, and starts by about 02:10 UTC. Other intervals and the retry
  backoff are unchanged. After the upgrade an instance may run once at its next
  hourly check and then keeps to its slot. A daily table's window now reaches
  back to the UTC date of its last success, so a run less than a day after the
  previous one re-sends that day instead of leaving its totals partial.
