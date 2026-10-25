### Fixed
- **An agent that reaches its run budget is now stopped with a run-budget
  refusal, not a pause that asks you to continue.** When the kai engine
  paused a turn at the agent's execution-profile `run_budget_usd`, Agnes
  reported the generic `turn_paused` ("paused to prevent runaway spend ...
  Send continue"). It now sends the engine a stop and ends the turn as
  `run_budget_exhausted` with the run-budget message. A background or
  scheduled run fails with that code. A synchronous
  `POST /api/v1/agents/{slug}/responses` or `agnes agent ask` answers
  `502 {code: "run_budget_exhausted"}` when the turn wrote no text, and the run
  is recorded failed with a link to raise the run budget; when the turn had
  already written text, that call still returns the text, as for other failed
  turns. In the chat the run-budget notice shows under the answer, also after
  a reload. A pause on an agent without a run budget still answers
  `turn_paused`.
