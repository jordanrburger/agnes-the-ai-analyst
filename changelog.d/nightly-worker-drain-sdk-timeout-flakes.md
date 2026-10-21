### Fixed
- **The worker's idle wakeup keeps working in every event loop of a process.**
  The wakeup event was created once at import and bound to the first event loop
  that waited on it, so in any later loop every idle wait raised and the lane
  slot fell back to its error path with a logged traceback. The event is now
  kept per running loop.

### Internal
- **Two tests that failed the nightly full suite on a starved 1-CPU runner get
  hang guards with headroom.** The worker shutdown-drain tests wait up to 20 s
  (was 5 s) for the handler to start and for the drain, and the real-SDK Bash
  timeout test allows 40 s (was 15 s) per turn; a healthy run returns as soon
  as the condition holds, so neither change slows the suite.
