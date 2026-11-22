### Changed
- **An out-of-date number keeps its last value.** When a followed number's data
  or definition changes after its last check, Home used to replace the number
  with "Last check is out of date". The card now shows the last value, faded,
  with **Out of date**, and its panel says when the next check runs and offers
  **Check again**. The last value is shown only for a check under 30 days old
  whose audience is the same, with no access taken away, no time-limited
  access rule crossed (including on a shared artifact that refreshed since),
  no artifact rows withheld now (such as after a metric approval is revoked),
  and each number's source read with the same access
  (for a metric, the same tables and row filters); otherwise it stays hidden
  as before. The evaluation API returns it as `last_known`, without assessments
  or findings, and `agnes monitoring` text output lists it under the outdated
  notice.
