### Fixed
- **Memory improvement runs no longer spend their whole budget embedding.** Each run embedded every memory
  item and rejected proposal again to find related candidates; with the default bge-m3 model on the CPU this
  took about four minutes on a test instance, so the hourly run often stopped before it handled any
  conversation. Candidate vectors are now kept in the worker process (up to 10,000), and a run after the
  first one takes seconds.
- **A requested memory check no longer waits for the next 10-minute tick when another check run is in
  progress.** It tries again every 30 seconds, for up to 13 minutes.
