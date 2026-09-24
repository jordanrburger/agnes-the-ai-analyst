### Fixed
- **Kai engine sessions now pick up a tightened execution ceiling or an
  edited agent execution profile on the very next turn**, not merely on the
  session JWT's own next refresh (up to 12 h later). The cached token is
  re-minted whenever the effective `sandbox_profile` claim it would carry has
  changed, even with plenty of runway left.
- **A webhook trigger delivery can no longer be told `"duplicate"` for a run
  that never existed.** A delivery now holds an internal `dispatching` claim
  between winning its rate-limit slot and its job actually landing in the
  queue; a concurrent redelivery of the same id during that window answers
  retryable `503 delivery_in_progress` instead. A `dispatching` claim whose
  holder crashed before ever enqueueing is taken over by the next redelivery
  once its 60-second lease expires, so a delivery can never get stuck "in
  progress" forever.
- **Two concurrent requests to create a trigger can no longer both land past
  the 20-per-agent limit.** The count and the insert now run in one
  transaction serialized per agent.
- **A cancelled or disconnected git broker request no longer leaks its
  outbound HTTP client.** `asyncio.CancelledError` (and any other exception)
  raised while relaying to the upstream git host now closes the client
  before propagating, matching the existing cleanup for a plain connection
  failure.
