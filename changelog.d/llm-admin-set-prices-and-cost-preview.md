### Added
- **Admin-set prices and a cost preview for model routing.** With **Route AI
  calls by task** (`llm_model_routing`) on, an admin can give a model the
  built-in price table does not know its price under Instance settings → AI →
  Admin-set prices (`ai.prices`), as `input=0.30 output=2.50`, optionally with
  `cache_read=` and `cache_write=`, so a routed Gemini or gateway model is no
  longer costed at Claude Opus rates. A model the table already prices cannot be
  given another price, and while the switch is on, or in the save that turns it
  on, a cascade onto a model with no price is refused (`ai_cascade_unpriced`).
  `agnes admin telemetry llm-route-preview KEY TARGET`
  (`GET /api/admin/telemetry/llm-routes/preview`) estimates what a route change
  would cost: the last 30 days of recorded tokens of the calls it would move, with their real
  mix of uncached input, cache writes, cache reads and output, priced at the
  target model's rates, and it flags a target that does not cache prompts. With
  the switch off or no `ai.prices` set, every cost is as before. See
  `docs/llm-routing.md`.
