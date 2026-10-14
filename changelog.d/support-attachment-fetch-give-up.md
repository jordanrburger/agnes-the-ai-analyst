### Fixed
- **A file support attaches that keeps failing to arrive is no longer retried
  for ever.** The file's own failures (a bad piece, a fetch cut at the end of
  its time, a request failing after the tracker answered) are counted apart,
  and the 17th, about two days of backoff, stamps it the way a refusal does,
  so nothing keeps downloading it from byte 0. A tracker that answers nothing
  (an outage, a wrong secret) or a full disk still only backs off and never
  counts toward giving a file up. From the 10th failed attempt each one is
  logged as a warning, and the give-up as an error, naming the attachment and
  its counts. Adds the `fetch_faults` column (migration `0297`). See
  `docs/issue-reporting.md`, "Files support attaches".
