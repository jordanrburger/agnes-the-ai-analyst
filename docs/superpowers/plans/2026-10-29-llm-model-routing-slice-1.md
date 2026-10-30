# LLM model routing, slice 1 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One resolver picks the model for every server-side LLM call from its workload and purpose, with provider-neutral tiers and a one-hop cascade, behind the `llm_model_routing` switch.

**Architecture:** A pure resolver in `connectors/llm/routing.py` turns (workload, purpose, agent pin, legacy model, default tier, `ai:` config) into a `RouteDecision`. `create_routed_extractor` in the factory builds the extractor for that decision, wraps it in a `CascadeExtractor` when the route has a cascade, and in a `LabelledExtractor` that pushes the `llm_context` labels around every call. Call sites move onto that entry point one group at a time; with the switch off every call site resolves exactly as today.

**Tech Stack:** Python 3.12, FastAPI, Typer CLI, Postgres (`llm_calls`, PG-only), pytest.

**Spec:** `docs/superpowers/specs/2026-10-29-per-task-model-routing-design.md` (PR #5962). Tracking issue: #5973.

## Global Constraints

- Switch: `name="llm_model_routing"`, `purpose="rollout"`, `issue=5973`, `introduced="2026-10-29"`, `config_keys=("features", "llm_model_routing_enabled")`, `env_var=""`, `kind="bool"`, `default=False`, `effect="live"`, `category="product"`, `editable=True`. It needs a `_KNOWN_FIELDS` `features` entry with `"kind": "bool"` and a `server_config_layout` toggle in the `ai` area.
- Config is read live on every call (`app.instance_config.get_value` / `load_instance_config`). No new environment variable.
- No comments, `TODO`s or commented-out code on added or changed lines.
- One changelog fragment, `changelog.d/llm-model-routing.md`. Never edit `CHANGELOG.md`.
- `llm_calls` is Postgres-only. No DuckDB code and no migration in this slice.
- Tests: basic coverage of the new feature only (rule 13). API tests use `seeded_app`.
- Tier names: `light`, `standard`, `heavy`. Aliases: `haiku` → `light`, `sonnet` → `standard`, `opus` → `heavy`.
- **With the switch on and `ai.tiers` unset, each tier resolves through today's `MODEL_TIERS`** (`light` = `claude-haiku-4-5-20251001`, `standard` = `claude-sonnet-4-6`, `heavy` = `claude-opus-4-7`). Turning the switch on changes no model. An admin moves a tier by setting `ai.tiers`. This replaces the spec's slice 0: no fleet-wide default change.
- Resolution order: agent pin → `ai.routes` (`workload/purpose` beats `workload`) → the call site's legacy model → the call site's default tier → `ai.model` → `DEFAULT_MODEL`. An explicit route beats a legacy key (the spec's default for open ruling 1).
- The cascade triggers on `LLMFormatError` (which includes `LLMTruncatedError`) and `LLMRefusalError` only. One hop; the cascade result is not checked again.
- Workloads that accept only Claude routes: `auto_title`, `readiness`, `extraction`, `ocr`, `vision`, `anonymization`, `store_guardrails`.

## Deliberate departures from the spec

These are build-level decisions; the spec should be updated to match in the same PR.

- **Routes are two maps, not a list of objects.** The config schema has `map` (string → string) but no list-of-objects kind. So: `ai.routes` maps `"<workload>"` or `"<workload>/<purpose>"` to a tier or a model id, and `ai.cascades` maps the same keys to the cascade target. `ai.tiers` is a map too.
- **The cascade is a wrapper extractor, not a branch inside `PydanticAIExtractor._attempt_extraction`.** It composes two extractors after each has run its own retries, so it works with the legacy extractors as well and needs no runtime switch.
- **The read surface lives next to `llm-cost`:** `GET /api/admin/telemetry/llm-routes` and `agnes admin telemetry llm-routes`, not `/api/admin/llm/routes`.
- **The route source goes on the span as `agnes.route_source`,** through a new `LlmCallContext.route_source` field (spans only, never a ledger column).
- **Unknown models, context windows and unseen purposes produce warnings in the read surface, not refusals at save.** Config apply has no warning channel. Hard refusals at save are kept for invalid shapes.
- **"Once per unit of work" is "once per extractor".** A route is resolved when the call site builds its extractor. Worker jobs build one per job, as the cache rule asks. The builders build one per turn, so a config change reaches a builder conversation at its next turn, not at its next conversation. That costs one cold prefix per conversation per config change, which is accepted for slice 1.
- **Escalations are counted from the ledger:** failed rows on the route's primary model with `error_type` in `LLMFormatError`, `LLMTruncatedError`, `LLMRefusalError`. The comparison against the cascade model's cost is slice 2 (it needs repricing).

## Not in this plan

The server-config page display of the routes table (follow-up in slice 1b, React rules apply); named providers, admin-set prices and the cost preview (slice 2); the end-of-run review (slice 3, Adam); fallback chains (slice 4).

## Review Focus

1. **Switch off is byte-for-byte today's behaviour.** Every migrated call site must resolve the same model with the switch off as on `main`, including the corporate-memory Haiku 5.5 404/403 fallback and approvals' `openai_compat` pass-through. Pinned by Task 7's and Task 8's parity tests.
2. **Callers that read private extractor attributes.** `editor_assistant.py` reads `extractor._model`, `session_analysis.llm_model.extractor_model` reads the model, the workflow approver reads `last_usage`. The wrappers must delegate these. Pinned by Task 3's and Task 4's tests.
3. **A cascade must not double-spend the caller's deadline.** The second attempt gets only the time left on `timeout_s`. Pinned by `test_cascade_passes_remaining_timeout`.
4. **Budget sums by purpose must still see cascade calls.** The cascade call keeps the route's own `purpose`, so `cost_usd_for_memory_checks_since(purposes=CHECK_PURPOSES)` still counts it. Pinned by `test_cascade_call_keeps_purpose`.
5. **A typo in a route key does nothing silently.** `session_analysis/session_facet` would never match. The read surface flags a purpose with no calls in 30 days. Pinned by `test_llm_routes_flags_unseen_purpose`.

---

### Task 1: The `llm_model_routing` switch

**Files:**
- Modify: `app/switches.py` (new `Switch(...)` after `inprocess_llm_runtime`)
- Modify: `app/api/admin.py` (`_KNOWN_FIELDS["features"]`, next to `inprocess_llm_runtime_enabled`)
- Modify: `app/api/server_config_layout.py` (next to `features.inprocess_llm_runtime_enabled`)
- Create: `changelog.d/llm-model-routing.md`
- Test: `tests/test_switches.py` (existing registry checks), `tests/test_admin_server_config_known_fields.py`, `tests/test_server_config_layout.py`

**Interfaces:**
- Produces: `connectors.llm.routing.routing_enabled() -> bool`, which reads `switch_value("llm_model_routing")` and treats a read failure as off, as `runtime_enabled()` does.

- [ ] **Step 1:** Add the `Switch` with the values from *Global Constraints*. Description: "Model routing: each server-side LLM call takes its model from `ai.routes` by workload and purpose, `ai.tiers` names the light, standard and heavy models, and `ai.cascades` reruns a failed structured answer once on a stronger model. Off: every call uses its feature's model setting or `ai.model`, as before. Read on every call."
- [ ] **Step 2:** Add the `_KNOWN_FIELDS` bool entry `llm_model_routing_enabled` (hint: the description's first two sentences, plus "Turn on only once every API process and worker runs a release that carries it.") and the layout entry: label "Route AI calls by task", area `ai`, group "AI provider", tier `advanced`, control `toggle`.
- [ ] **Step 3:** Write the changelog fragment: one paragraph naming the switch, the three keys and that nothing changes until an admin sets `ai.routes` or `ai.tiers`.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_switches.py tests/test_admin_server_config_known_fields.py tests/test_server_config_layout.py tests/test_changelog_integrity.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(llm): add the llm_model_routing rollout switch`.

### Task 2: The resolver

**Files:**
- Create: `connectors/llm/routing.py`
- Test: `tests/test_llm_routing.py`

**Interfaces:**
- Consumes: `connectors.llm.factory.MODEL_TIERS`, `DEFAULT_MODEL`; `src.observability.llm_context.WORKLOADS`.
- Produces:
  - `TIERS: tuple[str, ...] = ("light", "standard", "heavy")`
  - `TIER_ALIASES: dict[str, str] = {"haiku": "light", "sonnet": "standard", "opus": "heavy"}`
  - `CLAUDE_ONLY_WORKLOADS: frozenset[str]` (the seven names in *Global Constraints*)
  - `@dataclass(frozen=True) class RouteDecision: model: str; cascade_model: str | None; source: str`
  - `route_key(workload: str, purpose: str | None) -> str` → `"workload"` or `"workload/purpose"`
  - `resolve_tier(name: str, ai_config: dict | None) -> str | None`: a tier or alias resolves through `ai_config["tiers"]`, else through `MODEL_TIERS`; anything else returns `None`.
  - `resolve_target(target: str, ai_config: dict | None) -> str`: a tier or alias resolves via `resolve_tier`, anything else is a concrete id, returned stripped.
  - `resolve_route(workload: str, purpose: str | None = None, *, ai_config: dict | None, agent_model: str | None = None, legacy_model: str | None = None, default_tier: str | None = None, enabled: bool) -> RouteDecision`
  - `routing_enabled() -> bool` (Task 1)

- [ ] **Step 1: Write the failing tests**

```python
def test_switch_off_ignores_routes():
    d = resolve_route("builder", ai_config={"model": "m-ai", "routes": {"builder": "heavy"}}, enabled=False)
    assert (d.model, d.source, d.cascade_model) == ("m-ai", "ai.model", None)

def test_agent_pin_beats_route():
    d = resolve_route("agent_api", ai_config={"routes": {"agent_api": "light"}}, agent_model="claude-opus-5-5", enabled=True)
    assert (d.model, d.source) == ("claude-opus-5-5", "agent_pin")

def test_purpose_route_beats_workload_route():
    cfg = {"routes": {"session_analysis": "heavy", "session_analysis/session_facets": "light"}, "tiers": {"light": "claude-haiku-5-5"}}
    d = resolve_route("session_analysis", "session_facets", ai_config=cfg, enabled=True)
    assert (d.model, d.source) == ("claude-haiku-5-5", "route:session_analysis/session_facets")

def test_route_beats_legacy_model():
    d = resolve_route("session_analysis", ai_config={"routes": {"session_analysis": "claude-sonnet-5-5"}}, legacy_model="claude-haiku-4-5", enabled=True)
    assert d.model == "claude-sonnet-5-5"

def test_legacy_then_default_tier_then_ai_model_then_default():
    assert resolve_route("x", ai_config={"model": "m"}, legacy_model="L", default_tier="light", enabled=True).source == "legacy"
    assert resolve_route("x", ai_config={"model": "m"}, default_tier="light", enabled=True).source == "default_tier:light"
    assert resolve_route("x", ai_config={"model": "m"}, enabled=True).source == "ai.model"
    assert resolve_route("x", ai_config=None, enabled=True).model == DEFAULT_MODEL

def test_unset_tiers_fall_back_to_model_tiers():
    assert resolve_tier("light", {}) == MODEL_TIERS["haiku"]
    assert resolve_tier("opus", {"tiers": {"heavy": "claude-opus-5-5"}}) == "claude-opus-5-5"
    assert resolve_tier("claude-x", {}) is None

def test_cascade_resolves_through_tiers():
    cfg = {"routes": {"verification": "light"}, "cascades": {"verification": "standard"}, "tiers": {"standard": "claude-sonnet-5-5"}}
    assert resolve_route("verification", ai_config=cfg, enabled=True).cascade_model == "claude-sonnet-5-5"

def test_switch_off_keeps_legacy_and_ignores_default_tier():
    d = resolve_route("auto_title", ai_config={"model": "m"}, legacy_model="L", default_tier="light", enabled=False)
    assert d.model == "L"
```

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_llm_routing.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `connectors/llm/routing.py` with the interfaces above. With `enabled=False` the order is agent pin → legacy model → `ai.model` → `DEFAULT_MODEL` (no routes, no cascades, no default tier), which is today's behaviour. Sources: `agent_pin`, `route:<key>`, `legacy`, `default_tier:<tier>`, `ai.model`, `default`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(llm): resolve a model route from workload, purpose and tiers`.

### Task 3: The cascade wrapper

**Files:**
- Create: `connectors/llm/cascade.py`
- Test: `tests/test_llm_cascade.py`

**Interfaces:**
- Consumes: `StructuredExtractor` (`connectors/llm/base.py`), the `LLM*` exceptions.
- Produces: `class CascadeExtractor` with `__init__(self, primary: StructuredExtractor, secondary: StructuredExtractor) -> None`, `extract_json(...)` with the protocol's exact signature, `last_usage` (the sum of the attempts the last call made, in the primary's `last_usage` shape), and `__getattr__` delegating to the primary.

- [ ] **Step 1: Write the failing tests** with two fake extractors (one raising, one answering; each with a `last_usage` dict and `_model`):
  - `test_cascade_returns_primary_answer_when_it_passes`: the secondary is never called.
  - `test_cascade_reruns_on_format_error` and `test_cascade_reruns_on_refusal`: the secondary's answer is returned.
  - `test_cascade_does_not_rerun_on_rate_limit`: `LLMRateLimitError` propagates; the secondary is never called.
  - `test_cascade_passes_remaining_timeout`: with `timeout_s=10` and a primary that takes 3 s on a fake clock, the secondary gets `timeout_s` ≤ 7. With nothing left it raises `LLMTimeoutError` without calling the secondary.
  - `test_cascade_sums_last_usage`: after an escalation, `last_usage["input_tokens"]` is the primary's plus the secondary's.
  - `test_cascade_delegates_private_model`: `CascadeExtractor(p, s)._model == p._model`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_llm_cascade.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Pass `system`, `max_tokens`, `max_attempts` and `before_attempt` through unchanged to both attempts; measure elapsed time with `time.monotonic()`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(llm): rerun a failed structured answer once on a stronger model`.

### Task 4: `create_routed_extractor`

**Files:**
- Modify: `connectors/llm/factory.py` (new function after `create_extractor_from_env_or_config`)
- Modify: `connectors/llm/__init__.py` (export it)
- Modify: `src/observability/llm_context.py` (add `route_source: str | None = None` to `LlmCallContext`)
- Test: `tests/test_llm_routing.py` (append)

**Interfaces:**
- Consumes: `resolve_route`, `routing_enabled` (Task 2), `CascadeExtractor` (Task 3), `create_extractor_from_env_or_config`, `_load_ai_config_or_none`.
- Produces:
  - `create_routed_extractor(workload: str, *, purpose: str | None = None, legacy_model: str | None = None, default_tier: str | None = None, agent_model: str | None = None, ai_config: dict | None = None) -> StructuredExtractor`. `ai_config` defaults to the live `ai:` block. It resolves once, builds the primary as `create_extractor_from_env_or_config({**ai, "model": decision.model} if ai else None, model=decision.model)`, builds the secondary the same way when `cascade_model` is set, and returns a `LabelledExtractor`.
  - `class LabelledExtractor` (in `connectors/llm/routing.py`): `__init__(self, inner: StructuredExtractor, decision: RouteDecision, workload: str, purpose: str | None)`; `extract_json` runs `with llm_context(workload=workload, purpose=purpose, route_source=decision.source)`; `decision` attribute; `__getattr__` delegates to `inner`.

- [ ] **Step 1: Write the failing tests:**
  - `test_routed_extractor_labels_the_call`: a fake inner records `current_llm_context()` inside `extract_json`; afterwards workload, purpose and `route_source` are the expected ones.
  - `test_routed_extractor_switch_off_matches_overlay`: with the switch off, `create_routed_extractor("session_analysis", legacy_model="claude-haiku-4-5-20251001", ai_config={"provider": "anthropic", "api_key": "sk-ant-x"})._model` equals the model of `create_extractor_from_env_or_config({..., "model": "claude-haiku-4-5-20251001"})`.
  - `test_cascade_call_keeps_purpose`: on an escalation, both attempts see `purpose == "memory_check_grade"`.
  - `test_route_source_reaches_the_span`: `LlmCallContext(route_source="route:x").span_attributes()["agnes.route_source"] == "route:x"`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Check that `build_record` in `src/observability/llm_record.py` maps context fields explicitly, so the new field never reaches the ledger insert.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_llm_routing.py tests/test_llm_connector.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(llm): build extractors through the model route`.

### Task 5: Refuse invalid routing config on save

**Files:**
- Modify: `app/api/admin.py` (new `_validate_ai_routing(sections)` called next to `_validate_ai_section` at the config-apply entry; `_KNOWN_FIELDS["ai"]` gains `tiers`, `routes` and `cascades` as `"kind": "map"`, `"key_kind": "string"`, `"value_kind": "string"`, `"default": {}`)
- Test: `tests/test_admin_ai_routing_validation.py`

**Interfaces:**
- Consumes: `TIERS`, `TIER_ALIASES`, `CLAUDE_ONLY_WORKLOADS` (Task 2), `WORKLOADS`, `runtime_enabled()`.
- Produces: a 422 with `detail={"error": "<code>", "field": "ai.<key>.<entry>", "message": ...}` for each refusal.

- [ ] **Step 1: Write the failing tests** through the config apply endpoint on `seeded_app`, one per refusal, each asserting status 422 and `detail["error"]`:
  - `ai_tier_unknown`: `tiers: {"medium": "x"}`
  - `ai_route_unknown_workload`: `routes: {"bilder": "light"}`
  - `ai_route_bad_key`: `routes: {"builder/a/b": "light"}`
  - `ai_route_empty_target`: `routes: {"builder": " "}`
  - `ai_route_not_claude_runtime_off`: `routes: {"builder": "gemini-2.5-flash"}` while `inprocess_llm_runtime` is off
  - `ai_route_claude_only_workload`: `routes: {"ocr": "gemini-2.5-flash"}` with the runtime on
  - `ai_cascade_without_route`: `cascades: {"builder": "heavy"}` with no `routes.builder`

  Plus `test_valid_routing_config_saves`: `tiers`, `routes` and `cascades` that pass are stored and read back.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_admin_ai_routing_validation.py tests/test_admin_server_config_known_fields.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. A target counts as "Claude" when it is a tier or alias, or starts with `claude-`. A concrete id with `ai.provider: openai_compat` is not checked for being Claude (a gateway names its own models).
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(llm): validate ai.tiers, ai.routes and ai.cascades on save`.

### Task 6: The routes read surface

**Files:**
- Modify: `src/repositories/llm_calls_pg.py` (new `route_stats(self, *, since: datetime) -> list[dict[str, Any]]`)
- Modify: `app/api/admin_usage.py` (new `GET /llm-routes`, mirroring `llm_cost`: `require_admin`, the same `window` parameter and audit posture, action `usage.llm_routes`)
- Modify: `cli/commands/admin_usage.py` (new `llm-routes` command mirroring `llm-cost`)
- Modify: `docs/api-reference.md` (endpoint inventory), `tests/test_documentation_api_triple_surface.py` (`_COHORT` entry: REST + CLI; MCP exempt with the reason "admin telemetry, as llm-cost")
- Test: `tests/test_admin_llm_routes.py`

**Interfaces:**
- Consumes: `resolve_route`, `route_key`, `routing_enabled`; `llm_calls_repo()`.
- Produces:
  - `route_stats` rows: `workload`, `purpose`, `calls`, `cost_usd`, `max_input_tokens` (max of `input_tokens + cache_read_tokens + cache_creation_tokens`), `format_failures` (rows with `status = 'error'` and `error_type` in `LLMFormatError`, `LLMTruncatedError`, `LLMRefusalError`), `models` (sorted distinct `COALESCE(model_response, model_requested)`).
  - The response `LlmRoutesResponse`: `enabled: bool`, `window: str`, `tiers: dict[str, str]` (resolved), and `routes: list[LlmRouteRow]`. A row has `workload`, `purpose`, `model`, `cascade_model`, `source`, `calls`, `cost_usd`, `format_failures`, `max_input_tokens` and `warnings: list[str]`. There is one row per workload/purpose seen in the window, plus one per configured route key with no calls.
  - Warning codes: `unseen_purpose` (a configured key with no calls in the window), `unknown_model` (the resolved model is not priced by `src/llm_pricing.py` and not in `CURRENT_CLAUDE_MODELS`), `context_window` (`max_input_tokens` above the model's window in `CONTEXT_WINDOWS`).
  - `CONTEXT_WINDOWS: dict[str, int]` in `connectors/llm/routing.py`, keyed by model-id prefix. Its values come from the provider's published model pages, checked when this step is built; there is no entry for a model whose window was not verified.

- [ ] **Step 1: Write the failing tests** on `seeded_app` with `llm_calls` rows inserted through `insert_batch`:
  - `test_llm_routes_requires_admin`: a non-admin gets 403.
  - `test_llm_routes_lists_seen_purposes`: two purposes seen produce two rows with their calls and cost.
  - `test_llm_routes_counts_format_failures`
  - `test_llm_routes_flags_unseen_purpose`: a route `session_analysis/session_facet` with no calls produces a row with `"unseen_purpose"` in `warnings`.
  - `test_llm_routes_flags_unknown_model`: a route to `claude-haiku-5.5` produces `"unknown_model"`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_admin_llm_routes.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement the repo method, the route, the CLI command (a table: route key, model, source, calls, cost, failures, warnings) and the docs entry.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_admin_llm_routes.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q` and `.venv/bin/pytest tests/db_pg/ -k "parity or sweep" -q`. Expected: PASS. A parameter-free PG-only route may need a `_PG_ONLY_ROUTE_EXEMPTIONS` entry; add it if the sweep asks.
- [ ] **Step 5:** Commit `feat(llm): show each model route with its calls, cost and warnings`.

### Task 7: Move the `ai.model` call sites

**Files (each now calls `create_routed_extractor(<workload>, purpose=<purpose>)` in place of `create_extractor_from_env_or_config(...)`):**

| File | Workload / purpose |
|---|---|
| `app/api/package_builder.py:436`, `app/api/mcp_builder.py:379`, `app/api/semantic_model_builder.py:639`, `app/api/agent_builder.py:713`, `app/api/entity_builder.py:524` | `builder` / the purpose each file already labels |
| `app/api/ontology.py:439` | `semantic_layer` / its existing purpose |
| `app/api/home_brief.py:123` | `knowledge` / `home_brief` |
| `src/knowledge_digests.py:166` | `knowledge` / its existing purpose |
| `src/wallet/intent.py:53` | `wallet` / its existing purpose |
| `src/artifacts/summaries.py:183` | `artifacts` / its existing purpose |
| `app/worker/kinds_voice.py:45` | its existing workload / purpose |
| `cli/commands/admin_autodoc.py:41` | `knowledge` / `autodoc` (this module labels no workload today) |

Where a file already wraps the call in `llm_context(...)`, take the workload and purpose from that wrapper and keep the wrapper. Read each file's labels before editing; the table names the expected workload where it is not obvious.

- Test: `tests/test_llm_routing_call_sites.py`

- [ ] **Step 1:** Write `test_ai_model_call_sites_resolve_as_before`: for each module's builder function, with the switch off, monkeypatch `_load_ai_config_or_none` to an Anthropic config with `model` M and assert the built extractor's `_model == M`. Add `test_ai_model_call_sites_follow_routes`: with the switch on and `routes: {"builder": "claude-sonnet-5-5"}`, the package builder's extractor model is `claude-sonnet-5-5`.
- [ ] **Step 2:** Run it. Expected: the follow-routes test FAILS.
- [ ] **Step 3:** Migrate the call sites in the table.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_llm_routing_call_sites.py -q` and `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`. Expected: PASS.
- [ ] **Step 5:** Commit `refactor(llm): route the ai.model call sites through the resolver`.

### Task 8: Move the legacy-key call sites and delete the overlay helpers

**Files:**

| File | Workload / purpose | `legacy_model` passed |
|---|---|---|
| `app/worker/kinds_session_facets.py` (`resolve_ai_config`, line 463) and `services/session_processors/facets.py:510` | `session_analysis` / `session_facets` | `session_analysis.model` |
| `app/worker/kinds_session_taxonomy.py:124` | `session_analysis` / its existing purpose | `_model(policy)` as today |
| `app/api/admin_session_analysis.py:514,1107-1126` | `session_analysis` / its existing purpose | `session_analysis.model` |
| `src/corporate_memory/llm_client.py` (`_with_model`, `_build`) | `corporate_memory` / the caller's purpose | the model `_build` receives today; the Haiku 5.5 404/403 fallback stays in this module unchanged |
| `src/workflows/approvals.py:151-231` | `verification` / `workflow_approval` | today's `_approver_model(...)` result, so `openai_compat` keeps the raw id |
| `src/artifacts/editor_assistant.py:100,303` | `artifacts` / `editor_assistant` | `artifacts.editor_assistant_model` |
| `src/artifacts/code_review.py:681` | `artifacts` / its existing purpose | the model it passes today |
| `src/standing_instructions/capture.py:224-233` | its existing workload / purpose | `settings.extractor_model()` |
| `src/issue_triage.py:299` | `issue_triage` / its existing purpose | `issue_triage.model` |

Delete `resolve_ai_config` and `_with_model` and the three inline overlays once nothing uses them. A call site with an agent passes `agent_model=agent.get("model")` (approvals).

- Test: `tests/test_llm_routing_call_sites.py` (append)

- [ ] **Step 1:** Write `test_legacy_call_sites_resolve_as_before`, parametrised over the table: with the switch off and the legacy key set to L, the built model is L; with the key empty, it is `ai.model`. Add `test_memory_haiku_fallback_unchanged`: the corporate-memory build with a blank model and a provider answering 404 for `claude-haiku-5-5` still switches once to the earlier model. Reuse the existing test's fake if one exists in `tests/`. Add `test_route_overrides_legacy_key`: with the switch on, `routes: {"session_analysis/session_facets": "claude-haiku-5-5"}` and `session_analysis.model: claude-sonnet-5`, facets builds on `claude-haiku-5-5`.
- [ ] **Step 2:** Run it. Expected: the override test FAILS.
- [ ] **Step 3:** Migrate the table and delete the helpers.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_llm_routing_call_sites.py -q`, the impacted lane, and `grep -rn "def resolve_ai_config\|def _with_model" app src services`. Expected: tests pass and grep prints nothing.
- [ ] **Step 5:** Commit `refactor(llm): route the per-feature model settings through the resolver`.

### Task 9: Calls that use the Anthropic SDK directly

**Files:** `app/chat/auto_title.py` (`default_tier="light"`, legacy model = today's hard-coded Haiku), `src/store_guardrails/llm_review.py` and `craft_review.py` (legacy model = `get_guardrails_review_model()`), `src/ingest/scan_ocr.py:309`, `src/ingest/vision.py:33`, `src/anonymization_ner.py:503`, `connectors/sharepoint/facts_extraction.py:1068`. Each keeps its client code and replaces only the model it resolves with `resolve_route(<workload>, <purpose>, ai_config=..., legacy_model=<today's value>, enabled=routing_enabled()).model`. Workloads: `auto_title`, `store_guardrails`, `ocr`, `vision`, `anonymization`, `extraction`.

- Test: `tests/test_llm_routing_call_sites.py` (append)

- [ ] **Step 1:** Write `test_direct_sdk_sites_resolve_as_before` (switch off: each resolves today's model) and `test_auto_title_follows_light_tier` (switch on, `tiers: {"light": "claude-haiku-5-5"}`: auto-title uses `claude-haiku-5-5`).
- [ ] **Step 2:** Run it. Expected: the tier test FAILS.
- [ ] **Step 3:** Migrate. Do not change `second_opinion_model`'s escalation over `MODEL_TIERS` in guardrails; it is slice 4's fallback.
- [ ] **Step 4:** Run the test file and the impacted lane. Expected: PASS.
- [ ] **Step 5:** Commit `refactor(llm): direct Anthropic calls take their model from the route`.

### Task 10: Documentation and glossary

**Files:** `docs/llm-routing.md` (new section *Model routing (`llm_model_routing`)*: keys, resolution order, cascade, read surface), `docs/CONFIGURATION.md` (rows for `ai.tiers`, `ai.routes`, `ai.cascades`), `docs/feature-flags.md` (switch row), `GLOSSARY.md` (*Model Tier*, *Model Route* under a new *LLM* heading, *Avoid: model policy, model mapping, tier policy*), the admin page under `app/user_docs/` that documents AI settings, and the spec (*Deliberate departures* above).

- [ ] **Step 1:** Write the sections.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py`. Expected: 0 blocking.
- [ ] **Step 3:** Commit `docs(llm): document model routing`.

### Task 11: Shadow comparison for the first route

**Files:** Create `scripts/dev/route_shadow_compare.py`.

**Interfaces:** `python3 scripts/dev/route_shadow_compare.py --purpose session_facets --model claude-haiku-5-5 --sample 50 [--dry-run]`. It re-extracts facets for the N most recent conversations through `src.session_analysis.extract.extract_facets` on the given model, compares them with the stored `session_facets` rows, and prints agreement on task category, outcome and success verdict, plus the summed cost. `--dry-run` prints the sample size and an estimated cost from the last 30 days' average tokens per `session_facets` call, and makes no LLM call.

- [ ] **Step 1:** Implement it, and run it with `--dry-run` against a local stack.
- [ ] **Step 2:** **Stop and ask Jordan before any run without `--dry-run`**: it spends money on a live instance.
- [ ] **Step 3:** Commit `chore(dev): compare a purpose's verdicts on another model`.

### Finish

- [ ] Run `python3 scripts/verify_syncmap.py`, `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`, and the hand-run gates from Task 6, Step 4.
- [ ] Open the PR ready (the switch keeps it inert), naming the rule-13 case "new feature, basic coverage" and listing *Deliberate departures*, with `Refs #5973`.
