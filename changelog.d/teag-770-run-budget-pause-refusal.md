### Fixed
- **An agent that reaches its run budget is now stopped with a run-budget
  refusal, not a pause that asks you to continue.** When the kai engine
  paused a turn at the agent's execution-profile `run_budget_usd`, Agnes
  reported the generic `turn_paused` ("paused to prevent runaway spend ...
  Send continue"). It now stops the engine's turn and ends it as
  `run_budget_exhausted` with the run-budget message. A turn that wrote no
  text makes `POST /api/v1/agents/{slug}/responses` and `agnes agent ask`
  answer `502 {code: "run_budget_exhausted"}`, and its run is recorded failed
  with that error code and a link to raise the run budget. A turn that had
  already written text still returns that text, as other failed turns do. In
  the chat the run-budget notice shows under the answer, also after a reload.
  A pause on an agent without a run budget still answers `turn_paused`.
