### Fixed
- **An inbound agent trigger's redelivery could run its work twice.** If the
  server that first accepted a delivery stalled for more than a minute (a GC
  pause, a starved replica) after claiming it but before queuing the run, the
  sender's automatic redelivery correctly took over the stale claim and
  queued the run. But if the original, stalled attempt then woke up and
  reached the queuing step itself, it could still queue a second, duplicate
  run for the same delivery — because the check that stops a duplicate only
  covered runs still in progress, not ones that had already finished. Queuing
  is now fenced to the exact claim an attempt won, so a stale attempt that
  lost its claim to a takeover can no longer queue a second run; it cleanly
  reuses (or reports) whatever the new attempt produced instead.
