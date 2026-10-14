### Fixed
- **A file support attaches that keeps failing to arrive is no longer retried
  for ever.** After 17 failed attempts in a row, about two days of backoff,
  the instance stops and stamps the file the way a refusal does, so nothing
  keeps downloading it from byte 0. From the 10th failure each one is logged
  as a warning, and the give-up as an error, naming the attachment and its
  attempt count. See `docs/issue-reporting.md`, "Files support attaches".
