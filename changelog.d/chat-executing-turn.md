### Fixed
- **An agent-session message no longer ends with the previous turn's answer.**
  When a `POST /api/v1/sessions/{id}/messages` stream idle-timed out while its
  turn kept running, the next message's stream could finish with that earlier
  turn's answer, and its own answer then arrived with nobody listening. Each
  stream now returns only its own turn's output, and a message delivered while
  another turn is still running waits behind it as before.
- **Losing the turn lease now stops the right turn.** A request whose lease
  was lost cancelled nothing once a competing request had sent its message, and
  when its own message was still waiting behind an earlier turn, the cancel
  interrupted that earlier turn while its own turn ran to completion anyway. A
  lease-loss cancel now stops exactly its own turn, dropping it unstarted when
  it is still queued, and a request whose lease was lost while the sandbox was
  starting is refused (`409 turn_in_flight`) instead of sending its message.
- **One @delegation per turn is enforced again when a message arrives
  mid-turn.** A message delivered while a turn was still running gave that
  running turn a second delegation; the budget now resets only when the next
  turn actually starts.
