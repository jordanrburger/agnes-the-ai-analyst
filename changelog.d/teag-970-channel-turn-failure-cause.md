### Fixed
- **A team-channel agent turn that cannot start now says why.** Instead of a
  bare `turn_failed`, its system note names the cause:
  `turn_failed:sandbox_capacity` when the host has no free sandbox,
  `turn_failed:seat_unavailable` when the channel's agent session could not be
  reached, `turn_failed:seat_undelivered` when the question was stored but
  never reached the agent, and the chat runtime's own code (for example
  `turn_failed:session_runtime_unavailable`) when the runtime is down.
