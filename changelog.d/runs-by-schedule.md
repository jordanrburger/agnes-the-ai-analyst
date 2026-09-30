### Added

- `GET /api/v1/agents/{slug}/runs` accepts `trigger_ref`, narrowing a run list
  to the single cause that produced it — "how has this schedule been doing",
  as opposed to "how has this agent been doing".
