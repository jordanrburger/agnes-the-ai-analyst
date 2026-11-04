# LLM Model Routing, Slice 4 (Fallback) Implementation Plan

**Goal:** When a routed call fails because its model is unreachable, rate-limited, out of quota or failing upstream, rerun that call on the next model the admin listed for the route, record the hop in the `llm_calls` ledger as its own call, and show in the routes view how often each route fell back.

**Spec:** `docs/superpowers/specs/2026-10-29-per-task-model-routing-design.md` → *Slices* item 4, *Resolution order*, *Cascade*, *Call sites*, and R14 under *Built in slice 1*. Issue https://github.com/keboola/agnes-the-ai-analyst/issues/5973. Gated by the existing `llm_model_routing` switch; no new switch.

**Shape:** one PR from `origin/main`.

## Rulings (to confirm before any code)

- **F1. Config shape.** `ai.fallbacks` is a map keyed like `ai.routes` (`workload` or `workload/purpose`). The value is a comma-separated list of tiers or model ids, tried in order: `session_analysis/session_facets: "standard, gemini-2.5-flash"`. Slice 1 turned the spec's per-route `fallback: [...]` into maps, and `_KNOWN_FIELDS` maps hold strings only, so a YAML list would need editor work; `ai.prices` already packs a list into a string. A fallback needs a route under the same key, like a cascade. An entry equal to the route's own model, or a repeat, is dropped when read. Cost if wrong: a later editor change to accept lists.
- **F2. Triggers: a failed call only.** `LLMUpstreamError`, `LLMModelNotFoundError`, `LLMRateLimitError`, `LLMQuotaExhaustedError`, raised after the model's own retries are spent. A plain `LLMTimeoutError`, `LLMAuthError`, `LLMUnsupportedError` and the format errors do not fall back. **The budget trigger is not built:** no routed call reads a per-workload budget. The one workload budget, the memory checks' daily USD cap, parks checks until its daily reset on purpose, and its run turn (`corporate_memory/memory_check_run`) is not routed; moving to another model when it is spent would spend past a cap meant to stop spending. Cost if wrong: one more slice when a workload budget appears. The docs will say that `LLMQuotaExhaustedError` is account-wide, so a fallback on the same provider usually fails the same way until named providers land.
- **F3. Where it applies.** Only to a decision taken from `ai.routes` (`route:<key>`) on call sites that build through `create_routed_extractor`, which is where the cascade runs today. An agent pin has no fallback (the broker's check stays the guard). Claude-only call sites take a model id only and get no fallback, as they get no cascade (routes view warns `fallback_not_followed`). Unrouted and derived call sites ignore it.
- **F4. "Never within a conversation" means per call.** A fallback answers the failed call only. The next call (the next builder turn, the next item of a batch) starts on the route's model again. The one exception is a permanent error (`LLMModelNotFoundError`, `LLMQuotaExhaustedError`): that model is skipped for the rest of the extractor's life, one unit of work (a turn, a batch, a run), as the corporate memory client already does for its default model, so a batch does not log one 404 per item. Chat and agent runs are not routed, so they never fall back. A builder turn is its own call since slice 1 (one extractor per turn), and the cascade already reruns a malformed turn on another model, so a failed turn falls back the same way. **Your call:** the alternative reads "conversation" as every builder and editor-assistant turn and gives those no fallback at all (the turn fails as today). Cost if my reading is wrong: one builder turn answered by another model while the route's model is down.
- **F5. Order and deadline.** Route model, then its cascade on a malformed answer (unchanged), then the fallback models in order on a failed call. The fallback wraps the route's whole chain, so a failed cascade call falls back too; a fallback model runs alone, with no cascade. One deadline covers the whole call; with none left the call raises `LLMTimeoutError` chained to the failure, as the cascade and the memory client do. `max_attempts` and `before_attempt` apply per model. The caller sees the summed usage, and `model` names the model that answered. A fallback model that cannot be built (a non-Claude id after the runtime switch went off) is skipped with one warning and never breaks the route's own model.
- **F6. The ledger labels the hop.** New nullable column `llm_calls.route_hop` (`cascade` or `fallback`, `NULL` otherwise), filled from a new `LlmCallContext.route_hop`, which also becomes the span attribute `agnes.route_hop`. This departs from slice 2's S4 (escalations counted without a column) and slice 1's span-only `route_source`, because a fallback onto the cascade's own model is a natural config (`light`, cascade `standard`, fallback `standard`), and then counting by model cannot tell an escalation from a fallback. Escalations keep their slice-2 definition minus the calls labelled `fallback`. Alternative: no column, count successful calls on fallback models that are neither the route's nor the cascade's model, and warn on an overlap. Cost of the column: one Alembic revision on a PG-only table, nullable, no backfill, no index.
- **F7. R14: the second opinion stays derived.** Slice 4 does not honour a route, cascade or fallback on `store_guardrails/llm_review_second_opinion`; the key stays refused (`ai_route_bad_key`), now also under `ai.fallbacks`. The second opinion can lift a security block, so it must never run on a weaker model, and its model is derived from the first review's for exactly that. When its model fails, the verdict records `second_opinion.error` and the first verdict, a block, stands: the safe outcome. The first review is Claude-only and gets no fallback (F3). The spec's R14 line gets updated. Cost if wrong: a blocked submission waits for an admin retry while the escalated model is down.
- **F8. Save checks mirror the cascade's.** Key shape, known workload, the second-opinion key, a blank item (`ai_route_empty_target`), a tier unset on a gateway, a non-Claude target on a Claude-only workload, a non-Claude model with the runtime off, no route under the same key (new `ai_fallback_without_route`), and, while the switch is on, a fallback model with no price (new `ai_fallback_unpriced`, with the same field attribution as `ai_cascade_unpriced`). In `/admin/server-config`, **Model fallbacks** shows only while **Route AI calls by task** is on, like Admin-set prices.

Out of scope: named providers (being planned in parallel; fallbacks build each model through the same `build()` in `create_routed_extractor`, so they compose), fallback for Claude-only call sites, a circuit breaker for transient errors, fallbacks in the cost preview.

## Tasks

### 1. Resolver and the fallback hop
- `connectors/llm/routing.py`: `RouteDecision.fallback_models: tuple[str, ...] = ()`; `_resolve_route` fills it for a matched route from `ai.fallbacks[<matched key>]` (split on commas, `resolve_target` each, drop blanks, the route's model and repeats, keep order).
- New `connectors/llm/fallback.py`: `FallbackExtractor(chain, fallbacks)`, where `fallbacks` is `(model, build)` pairs built lazily; F2's triggers, F4's skip, F5's deadline, usage and `model`; `llm_context(route_hop="fallback")` around each fallback hop.
- `connectors/llm/cascade.py`: `llm_context(route_hop="cascade")` around the second model's call.
- `connectors/llm/factory.py`: `create_routed_extractor` wraps the chain when `decision.fallback_models` is set; `"fallbacks"` joins `ROUTING_KEYS`.

### 2. Ledger label (F6)
- `src/observability/llm_context.py` (`route_hop`), `src/observability/llm_record.py` (record field, copied from the context).
- `src/models/llm_observability.py`, migration `0469_llm_calls_route_hop` per `.claude/rules/migrations.md` (exact `downgrade()`, `migrations/HEAD`, shipped marker).
- `src/repositories/llm_calls_pg.py`: `_COLUMNS`; `route_stats` adds `fallbacks` (successful calls labelled `fallback`) per row and `ok_fallback_calls` per model.

### 3. Save checks and the editor (F8)
- `app/api/admin.py`: `_KNOWN_FIELDS["ai"]["fallbacks"]` (string map, hint); `_validate_ai_routing` runs when `fallbacks` is touched and checks each list item as it checks a cascade; the unpriced check loops over cascades and fallbacks.
- `app/api/server_config_layout.py`: label, help, shown with the switch.

### 4. Routes view (REST and CLI; no MCP tool, as today)
- `app/api/admin_usage.py`: `LlmRouteRow` gains `fallback_models`, `fallbacks`, `fallback_rate` (`fallbacks / ok_calls`, `None` without completed calls); `escalations` leaves out calls labelled `fallback`; warnings `fallback_without_route` and `fallback_not_followed`; `unknown_model`, `tier_unset_on_gateway` and `claude_only_non_claude` also cover fallback targets; Claude-only rows show no fallbacks, as they show no cascade.
- `cli/commands/admin_usage.py` `llm-routes`: `fb %` after `esc %`, fallbacks in the model cell.
- `make update-openapi-snapshot` (also `web/src/api/schema.d.ts`), `docs/api-reference.md` if it lists the fields.

### 5. Docs and bookkeeping
`docs/llm-routing.md` (Keys, a *Fallback* section after *Cascade*, the refusal table, the routes-view fields and warnings, call-site rules), `docs/CONFIGURATION.md` (`ai.fallbacks` row), `app/user_docs/admin-guide.md` (**Model fallbacks**, the check-routes paragraph), `docs/observability.md` if it lists ledger columns, `GLOSSARY.md` (*Model Route* gains the fallback list), the spec (*Built in slice 4* with F1–F8, R14 line), `changelog.d/llm-route-fallbacks.md`.

## Tests (rule 13: basic coverage of a new feature, extending the owning files)

- `tests/test_llm_routing.py`: `ai.fallbacks` resolves (tiers, order, drops the route's model); ignored with the switch off, a pin, or no route.
- `tests/test_llm_cascade.py`: an upstream error falls back, with an error row for the failed call and an ok row labelled `fallback` in the ledger, summed usage and the fallback's `model`; a non-trigger error is raised as is; a spent deadline raises `LLMTimeoutError`; a permanent error skips the model on the next call.
- `tests/test_admin_ai_routing_validation.py`: one parametrized refusal test (`ai_fallback_without_route`, `ai_fallback_unpriced`, second-opinion key, blank item, Claude-only target) and one accepted save.
- `tests/test_admin_llm_routes.py`: `fallbacks` and `fallback_rate` from seeded labelled rows; escalations stay right when the fallback is the cascade's model.

## Verification

`python3 scripts/verify_syncmap.py`, the smoke lane, the files above, and the triple-surface and api-docs gates by hand. Then a run with no paid calls: local Agnes on Postgres, `ai.provider: openai_compat` pointed at a local stub (allowlisted `127.0.0.1`) that answers 404 for the route's model and valid JSON for the fallback; a real routed call through `create_routed_extractor`; then `agnes admin telemetry llm-routes` shows the error row, the fallback row and `fb %`.

## Review focus

1. A failed cascade call falls back too, since the fallback wraps the whole route chain.
2. A plain timeout, an auth error or a malformed answer never falls back.
3. A fallback that cannot be built never breaks the route's own model.
4. With the switch off, an agent pin or no route, `ai.fallbacks` changes nothing.
5. Escalations stay right when the fallback model is also the cascade model.
