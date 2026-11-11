### Fixed
- **Replying after "Stopped early: this turn hit its tool-call budget" now
  continues the task.** On the docker chat provider the stop used to leave the
  turn running in the background. Each reply then showed another batch of that
  turn's tool calls and stopped again, and the agent never saw the reply. The
  stop now interrupts the turn and finishes it, so the next message starts a new
  turn. Tool calls made by a subagent no longer count toward the per-turn
  budget (`chat.tool_calls_per_turn_budget`), so a task that sends work to
  several subagents is not cut off after a few of their reads.
