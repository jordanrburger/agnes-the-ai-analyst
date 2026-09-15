### Fixed
- **Cloud-chat sessions are now actually drained when the server shuts down.**
  A restart used to cut every live session off mid-flight: a turn that was
  generating simply stopped with no explanation and the composer stayed wedged
  in the "running" state, and `on_detach: pause` instances never paused their
  sandboxes, so the replacement process found nothing to resume. `ChatManager`
  implemented all of that from the start but the lifespan teardown never called
  it, so it ran only in tests. The drain is bounded by what is left of the
  shared shutdown budget (`AGNES_DRAIN_TIMEOUT_S`) — sessions it cannot reach
  in time are left exactly as before, and both modes degrade safely (a paused
  session resumes from its persisted sandbox refs; an unkilled sandbox is
  reclaimed by the successor's startup orphan sweep). Non-gateway replicas have
  no manager and so nothing to drain.
- **A failed sandbox pause during shutdown no longer kills the session
  silently.** The fallback to kill now sends the in-flight turn its "please
  resend" notice first, which the old path skipped whenever the provider's
  `pause()` raised (a sidecar already going down being the obvious case).
- **Starting the drain closes chat to new work.** Creating, attaching to, or
  delivering a message to a session once shutdown has begun is refused
  outright, so an in-flight background agent job cannot leave a session with a
  running sandbox behind the drain and past the database close.
- **A restart no longer destroys sessions that were already paused.** Under
  `chat.on_detach: pause` the drain now leaves a PAUSED session exactly as the
  linger task parked it — sandbox paused, refs persisted — instead of killing
  it, which is the state a pause-mode restart exists to preserve.
- **A cross-gateway message can no longer un-pause a session mid-shutdown.**
  Each session's inbound consumer is stopped as part of the drain; it outlives
  a pause by design and would otherwise resume a session seconds before the
  databases close.
