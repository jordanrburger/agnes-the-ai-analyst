### Added
- **The model routes view shows how often each route escalates and what a
  call costs.** `agnes admin telemetry llm-routes` and
  `GET /api/admin/telemetry/llm-routes` add the escalation rate, the cost per
  successful call, the cost per call had the cascade model answered every call,
  and a `cascade_costs_more` warning. The view now resolves each route the way
  its call site does, so a feature that keeps its own legacy model or default
  tier shows that model. Behind the `llm_model_routing` switch.

### Fixed
- Failed and interrupted LLM calls are now counted apart from completed ones in `agnes admin telemetry llm-cost` and the admin telemetry page, instead of passing for free successful calls. The conversation-corpus export counts completed calls only in `llm_run_count` and `primary_model`.
