### Fixed
- **A file support attaches that keeps failing to arrive is no longer retried
  for ever.** After 17 failed attempts, about two days of backoff, the next
  failure of the file itself (a bad piece, a fetch cut at the end of its time,
  a request failing after the tracker answered) stamps it the way a refusal
  does, so nothing keeps downloading it from byte 0. A tracker that answers
  nothing (an outage, a wrong secret) or a full disk still only backs off and
  never gives a file up. From the 10th failure each one is logged as a
  warning, and the give-up as an error, naming the attachment and its attempt
  count. See `docs/issue-reporting.md`, "Files support attaches".
