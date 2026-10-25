### Fixed
- **An agent that reaches its run budget is now stopped with a run-budget
  refusal, not a pause that asks you to continue.** When the kai engine
  paused a turn at the agent's execution-profile `run_budget_usd`, Agnes
  reported the generic `turn_paused` ("paused to prevent runaway spend ...
  Send continue"). It now sends the engine a stop and ends the turn as
  `run_budget_exhausted` with the run-budget message. A turn that wrote no
  text fails with that code: `POST /api/v1/agents/{slug}/responses` and
  `agnes agent ask` answer `502 {code: "run_budget_exhausted"}`, a job fails
  with it, and the run is recorded failed with a link to raise the run
  budget. A turn that had already written text also fails that way when the
  `agent_job_durable_runs` switch is on; with it off (the default) it still
  returns the text as its answer, as other failed turns do. In the chat the
  run-budget notice shows under the answer, also after a reload. A pause on an
  agent without a run budget, or with one above the engine's own $15 per-turn
  spend fuse, still answers `turn_paused`.
