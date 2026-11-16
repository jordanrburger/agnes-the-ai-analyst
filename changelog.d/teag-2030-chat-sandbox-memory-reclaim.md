### Fixed
- **Chat starts again when the host's memory budget is full.** When the sandbox runner refused a
  new chat sandbox because the host could not reserve more memory, every new chat failed until a
  parked conversation's sandbox expired days later. Agnes now frees the sandbox of the oldest
  parked conversation and retries, as it already did when the sandbox count limit was reached.
  An admission failure caused by configuration rather than a full host is reported as
  `host_memory_admission_unavailable` and no longer evicts parked sandboxes.
