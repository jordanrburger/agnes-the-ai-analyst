### Fixed
- **A background job whose worker dies right after claiming it is retried after
  its own lease, not after up to 30 minutes.** The worker now sets a claimed
  job's lease to that job kind's own lease at once, instead of keeping the
  longest lease of its lane until the first heartbeat.
