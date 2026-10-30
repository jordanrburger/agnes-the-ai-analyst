### Added

- **An agent's answers can be reviewed by a stronger model before they are delivered.** Behind the
  `llm_model_routing` switch, the owner of an agent on the tools runtime chooses `off` (the default), `background`
  (schedules, triggers and background API calls) or `always` under Review answers before delivery in the builder,
  with `agnes agent update --run-review` or `run_review` in the agent API. The reviewer sees what the agent did and
  sends the answer back once when it finds a problem; only the final answer is delivered, and a reviewer that fails
  never holds it back. The review is paid from the run's budgets, kept on the run and returned as `review` in the
  synchronous API answer and a background job's result. The reviewer model follows a model route for `agent_review/run_review`, then
  `agent_review.reviewer_model`.
