### Fixed
- `POST /api/v1/agents/{slug}/responses` now answers `429` with the limit that stopped the request (`daily_budget_exhausted`, `max_session_tokens_exhausted` or `rate_limit_exceeded`) and says the prompt was not sent. Before, it answered `502 outcome_unknown` ("the prompt may or may not have run"), so a caller could not tell a limit from an engine failure or know that a retry is safe.
