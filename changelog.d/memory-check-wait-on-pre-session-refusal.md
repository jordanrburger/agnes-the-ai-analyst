### Fixed
- **Memory checks wait out a per-user session cap instead of failing.** When
  the runner user was at its concurrent-session cap, or the host had no free
  sandbox, the chat turn was refused before a session existed. That refusal
  counted as an engine error, so two evaluations started back to back could
  end `unverified: error` with no attempt recorded. The position now waits and
  retries within the tick's time and budget, the same as a full sandbox host,
  and the worker log names the refusal, the check, the arm and the position.
