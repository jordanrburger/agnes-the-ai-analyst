### Added
- **Fallback models for routed AI calls.** With **Route AI calls by task**
  (`llm_model_routing`) on, Instance settings → AI → Model fallbacks
  (`ai.fallbacks`) lists, for a route key, the tiers or models a call moves to
  when the route's model is unreachable, rate-limited, out of quota or failing at
  the provider, comma-separated and tried in order. A fallback answers only the
  call that failed, and the next call starts on the route's model again, unless
  that model is missing or out of quota, in which case the rest of the batch or
  run stays on the fallback. Each attempt is recorded as its own call in the LLM
  ledger, and `agnes admin telemetry llm-routes` shows how often each route fell
  back (`fallbacks`, `fallback_rate`). Fallbacks need a route under the same key
  and, while the switch is on, a priced model (`ai_fallback_without_route`,
  `ai_fallback_unpriced`). With the switch off nothing changes. See
  `docs/llm-routing.md`.
