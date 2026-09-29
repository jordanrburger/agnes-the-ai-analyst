### Fixed
- **Kai engine sessions now pick up a tightened execution ceiling or an
  edited agent execution profile on the very next turn**, not merely on the
  session JWT's own next refresh (up to 12 h later). The cached token is
  re-minted whenever the effective `sandbox_profile` claim it would carry has
  changed, even with plenty of runway left.
- **Native (docker/E2B) sessions now pick up a tightened execution profile on
  the very next turn too**, instead of keeping the turn cap and per-tool
  timeout the sandbox booted with until it crashed or was restarted: the
  runner is transparently respawned before the turn is delivered whenever
  the effective profile has changed since spawn, with conversation history
  preserved. A profile lookup failure at that check leaves the running
  sandbox untouched and never blocks the turn.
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
- **Retrying a trigger delivery whose claim expired is no longer
  rate-limited by that same stale claim.** At a rate limit of 1 the retry
  used to count its own abandoned row and answer `429`.
- **A background agent run that resumes after an error-only turn already
  ended reports that error at once** instead of waiting out the job timeout
  and reporting `wait_exhausted`.
- **The native sandbox's git relay now caps a request body at 512 MiB
  itself** (the broker's own limit), answering `413` rather than streaming
  an oversize push through the Agnes process first.
- **An agent with its own credential for an MCP source that was switched to
  OAuth uses that credential, never its owner's OAuth token**; an
  unreadable one fails the call.
- **A filtered, rate-limited or unrenderable redelivery can no longer clear
  an in-flight dispatch's run id**, so a later retry of that delivery still
  answers `duplicate` with the run it created. A resumed background run
  whose errored turn persisted only an empty assistant message now reports
  the error instead of an empty success.
- **A webhook retry after a crash between enqueue and acknowledgement no
  longer runs the agent twice.** The retry now finds the job the first
  attempt enqueued (even one that already finished), binds the delivery's
  run to it and answers `accepted`; recovering it is not refused by a full
  rate-limit window either.
- **An execution profile's wildcard egress host can no longer exceed the
  operator's allowance.** `*.example.com` is accepted only under an operator
  pattern that admits every such host (`*`, `*.example.com`, `*example.com`,
  or a wider `*.`-suffix), never under `?.example.com` or `api-*.example.com`.
- **An execution profile's egress host must be one the kai engine accepts**:
  a DNS name of at least two labels (two after a leading `*.`), never an IP
  literal (nor a wildcard-DNS alias of one such as `127.0.0.1.nip.io` or
  `10-0-0-1.sslip.io`), a bare `*`, `*.com` or a single label like `localhost`. Such a
  host is refused with `invalid_egress_host` and dropped from an already
  stored profile, instead of making the engine reject the session.
- **An external outcome reported while an agent run is still active is no
  longer erased when the run closes** with its own structured output; run
  history keeps both, as the session-feedback row already did.
- **A background agent job whose turn ended on an engine error with no
  answer now fails**, instead of completing with an empty answer: `GET
  /api/v1/jobs/{id}` reads `failed` with a structured error (`code` = the
  engine's kind, `message`, `session_id`, `usage`), the `job.failed`
  webhook fires rather than `job.completed`, and `agnes agent ask` names the
  kind. The run record keeps the session and the tokens spent.
- **A retry of an already accepted webhook delivery answers `duplicate` with
  its run** even after the owner narrowed the trigger's event filter; it
  used to answer `ignored`, contradicting the run it had started.
