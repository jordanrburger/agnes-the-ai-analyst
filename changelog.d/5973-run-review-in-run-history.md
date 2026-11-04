### Added

- **The run review now shows in an agent's runs.** Behind the `llm_model_routing` switch, the run history on
  `/agents` and the builder's Runs section mark a run whose review revised its answer, flagged it again, sent it back
  without a finished revision, or failed or was skipped; opening any reviewed run, there or in the agent panel, shows
  the review's outcome, the reviewer model, what the review cost (part of the run's cost) and how long it took. The
  same `review` object (status, verdicts, revised, reviewer, cost, duration, never the reviewer's reasons) is on
  `GET /api/v1/agents/{slug}/runs` and the run detail, the MCP `agent_runs` and `agent_run_get` tools,
  `agnes agent runs` and `agnes agent run show`.
