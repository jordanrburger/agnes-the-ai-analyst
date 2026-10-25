### Fixed
- **An agent that reaches its run budget is now stopped with a run-budget
  refusal, not a pause that asks you to continue.** When the kai engine
  paused a turn at the agent's execution-profile `run_budget_usd`, Agnes
  reported the generic `turn_paused` ("paused to prevent runaway spend ...
  Send continue"). It now ends the turn as `run_budget_exhausted` with the
  run-budget message: `POST /api/v1/agents/{slug}/responses` and
  `agnes agent ask` answer `502 {code: "run_budget_exhausted"}`, the run is
  recorded failed with that error code and the fix link to the run budget,
  and the chat shows the run-budget wording. A pause on an agent without a
  run budget still answers `turn_paused`.
