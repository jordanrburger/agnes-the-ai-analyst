### Added
- **The Agnes Ops package has a daily table of chat turn outcomes.** `agnes_ops_turn_outcomes_daily` has one row
  per UTC day, outcome (completed, failed, interrupted, not answered) and outcome reason, with the turns, how many of them had a
  failed model call, and their calls and cost, retries included. Totals no longer depend on the 2000-turn window
  of `agnes_ops_turn_outcomes_recent`. Turns of private conversations and a person's own memory calls are left out,
  and nothing names an account or carries text. Rows exist only where durable chat turns are on, and the ops
  export sends the table once its destination table exists.
