### Changed
- **An out-of-date number keeps its last value.** When a followed number's data
  or definition changes after its last check, Home used to replace the number
  with "Last check is out of date". The card now shows the last value, faded,
  with **Out of date** and when the next check runs, and its panel offers
  **Check again**. The last value is shown only while the check's audience is
  the same, no access was taken away, every source is still readable and no
  time-limited access rule has been crossed; otherwise it stays hidden as
  before. The evaluation API returns it as `last_known`, without assessments
  or findings.
