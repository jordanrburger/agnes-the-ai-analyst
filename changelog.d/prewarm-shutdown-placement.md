### Internal
- The pre-warm cancellation now runs once at the top of the chat shutdown, bounded by the drain
  budget, rather than once per session inside the per-session drain. The lifespan drain wiring
  (#2480) split `ChatManager.shutdown()` into a budgeted orchestrator and a per-session
  `_drain_one_on_shutdown`, and git merged this branch's block cleanly into the wrong half of that
  split — a textual merge with the wrong meaning. The wait is `asyncio.wait`, not
  `wait_for(gather(...))`, whose timeout awaits the cancellation it just requested and would
  therefore be held open by the very task the bound exists to escape.
