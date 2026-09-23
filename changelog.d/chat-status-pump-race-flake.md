### Internal
- Two chat tests no longer flake on loaded CI runners, without relaxing what
  they assert. `tests/test_chat_session_status.py`'s `_run_pump` stopped the
  frame pump as soon as a session-state flag flipped, but `_pump_frames` sets
  those flags EARLY in its loop body (a card is registered before the fan-out
  it awaits) and publishes the session's status LAST — so the predicate went
  true with the publish still pending and the cancel could pre-empt it,
  failing `assert [] == [('awaiting_answer', None)]`. It now waits for the
  pump to be quiescent (`FakeHandle.pump_parked` — queue drained and the loop
  back awaiting its next line), which is a state rather than a delay and so
  holds under any load. `tests/test_chat_manager.py`'s stalled-drain test
  raises its wall-clock sanity margin from 1.0s to 3.0s; the margin exists
  only to tell the patched 0.05s bound from the real 5.0s default, and ~0.1s
  of work had stretched to 1.107s under xdist contention. No product code
  changed — the status publish path was correct throughout.
