### Fixed
- An agent's run budget below 0.0001 USD is now refused with
  `invalid_run_budget` instead of being saved as 0, which left the run
  uncapped or stopped every run at once. The turn, timeout, run-minute and
  budget fields of `PUT /api/v1/agents/{agent_id}/execution-profile` also no
  longer accept `true` or a quoted number.
