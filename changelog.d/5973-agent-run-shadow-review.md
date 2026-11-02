### Added

- **Shadow runs measure cheaper models on your own agent runs before anyone switches.** With the `llm_model_routing`
  switch on and `agent_review.shadow.sample_rate` and `agent_review.shadow.daily_budget_usd` set above 0, a sample of
  finished agent runs on the tools runtime that only read data is repeated in the background on other models: by
  default Claude Haiku 5.5 with a run review by a stronger model before it answers, and Claude Sonnet 5.5 without one.
  A judge model compares each answer with the real one. Shadow runs refuse every tool that is not read-only, are never
  delivered or shown to the run's user and are not charged to the agent's or the person's budgets; their calls are in
  `llm_calls` under the `agent_review` workload and the comparisons in the new `agent_run_shadows` table, read with the
  query in `docs/agents.md`. Nothing changes until both values are set.
