### Fixed
- **Memory checks wait out the runner's session cap instead of failing.** When
  the memory-check runner was at its concurrent-session cap, the chat turn was
  refused before a session existed. That refusal counted as an engine error,
  so two evaluations started back to back could end `unverified: error` with
  no attempt recorded. The position now waits and retries within the tick's
  time and budget, as a full sandbox host already did, and the worker log
  names the runner user, the check, the arm and the position.
