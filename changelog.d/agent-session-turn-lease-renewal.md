### Fixed
- **A long-running interactive agent-session turn no longer loses its
  in-flight lock while streaming.** `POST /api/v1/sessions/{id}/messages`
  renews the turn's lease every 60s while its SSE response stays open, so a
  turn that outlives the lease's TTL (a paused human-input gate, a long tool
  chain) does not let a competing `POST` onto the same runner. If the lease
  is ever actually lost, the stream ends with a terminal
  `RUN_ERROR{code: "lease_lost"}` event instead of continuing without the
  exclusivity the lock represented.
</content>
