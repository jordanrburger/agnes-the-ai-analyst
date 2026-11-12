# LLM Model Routing, Slice 2 (Outcomes and Prices) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the LLM cost views tell failed calls from successful ones, show what each cascade really costs, let an admin price a model the price table does not know, and preview what a route change would cost on the workload's real token mix.

**Architecture:** Two PRs, landed in order from `main`, never stacked. PR A (Tasks 1–5) changes read surfaces: the `llm_calls` aggregates in `src/repositories/llm_calls_pg.py`, the `llm-cost` and `llm-routes` endpoints in `app/api/admin_usage.py`, their CLI commands and the web cost table, plus three slice-1 carry-overs. PR B (Tasks 6–8) adds `ai.prices`, read live by `src/llm_pricing.py`, and a cost-preview endpoint built on a new token-mix query.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy Core on Postgres (the `llm_calls` ledger is PG-only), Typer CLI, React + TanStack Query (`web/`), pytest.

**Spec:** `docs/superpowers/specs/2026-10-29-per-task-model-routing-design.md` → *Slices* item 2, *Cascade*, and *Built in slice 1*. Tracking issue https://github.com/keboola/agnes-the-ai-analyst/issues/5973. Failure counts: https://github.com/keboola/agnes-the-ai-analyst/issues/5760 (its acceptance criteria AC-1…AC-4 are binding for Task 1).

## Scope rulings (made while planning)

- **S1. Named providers get their own plan.** `ai.providers.<name>`, its vault key and the subprocessor acknowledgement need a config shape the server-config editor cannot render today (a map whose values are objects; `_KNOWN_FIELDS` maps hold strings only). That is a separate subsystem with its own UI decision, so it is planned after PR B lands. The rulings already made for it are under *Deferred: named providers* at the end. Cost if wrong: one more planning round.
- **S2. Slice 0's remaining half is not in this plan.** Moving the `sonnet` and `opus` entries of `MODEL_TIERS` to 5.5 changes every instance, switch on or off (`guardrails.review_model: sonnet`, the guardrails second-opinion ladder). Slice 1 deliberately replaced that fleet-wide change with `ai.tiers`. It needs Jordan's go-ahead, not a ruling here.
- **S3. Failure counts (Task 1) ship without a switch.** They fix a view that reports failed calls as free successful ones (CONTRIBUTING: "a bug fix that restores intended behaviour" is not a feature). Everything else in this plan is gated by the existing `llm_model_routing` switch: the routes view already 404s while it is off, and `ai.prices` and the preview are read or served only while it is on.
- **S4. Escalations are counted without a new column.** A cascade resolves once per extractor, so within one route key the cascade model is called only when the primary failed. An escalation is a successful call on the cascade model. The cost: after a mid-window config change, the count mixes old and new routes. The view's note says so.
- **S5. `turn_usage` stays as it is.** An error row there makes a turn's usage `complete: false`, which is true: the turn's usage is incomplete. #5760 asked for this check; the answer goes in the PR body.

## Global Constraints

- No comments in added or changed code; the why goes in the PR body (rule 2).
- One `changelog.d/<slug>.md` fragment per PR; never edit `CHANGELOG.md` (rule 3).
- `ai.prices` is read with `get_value("ai", "prices", default=None)` inside the function that prices, on every call; no environment source, no module constant, no `lru_cache` on the read (rule 5, `.claude/rules/configuration.md`). Caching the pure parse of one price string is allowed.
- New config keys are declared in `_KNOWN_FIELDS` in `app/api/admin.py` with a `hint`; the help in `app/api/server_config_layout.py` matches.
- A new route gets `require_admin`, a `READ_POSTURE` entry in `src/audit_posture.py`, a `tests/test_documentation_api_triple_surface.py` classification (CLI, no MCP tool, like `llm-routes`), a `docs/api-reference.md` entry, a PG smoke in `tests/db_pg/test_endpoints_smoke.py`, and `make update-openapi-snapshot` (`.claude/rules/api-auth-audit.md`).
- REST, CLI and the web cost table change together (rule 8). The CLI keeps `--json` output identical to the API body.
- Tests are basic coverage of new behaviour; API tests use the existing `seeded_app_both` + `_seed` pattern in `tests/test_admin_llm_routes.py` (rule 13, memory: PG-only HTTP tests need `seeded_app_both`).
- Words: *Model Tier*, *Model Route* from `GLOSSARY.md`. Say "failed call", "interrupted call", "escalation", "admin-set price", "cost preview".
- Never run `scripts/dev/route_shadow_compare.py` without `--dry-run`: it spends money and needs Jordan's explicit approval.

## Review Focus

1. **A group whose every call failed** (the `claude-haiku-5.5` typo case): it must appear with `calls: 0` and its failure count, not vanish and not show as zero-token successes. Pinned in Task 1.
2. **A route with no successful calls yet** (a new route, or one whose primary always fails): `escalation_rate`, `cost_per_call_usd` must be `null`, never a division error. Pinned in Task 2.
3. **A malformed `ai.prices` value already in the overlay** (hand-edited YAML that the save validator never saw): pricing must skip it with a warning and fall back as before, never raise inside the ledger writer. Pinned in Task 6.
4. **A price for a model the price table already knows** (`claude-haiku-5-5`): it must be refused on save and ignored at read, so an admin cannot quietly re-price the fleet's own models. Pinned in Tasks 6 and 7.
5. **A preview target that does not cache prompts**: cached tokens must be priced as uncached input and the response must say so, or a cheap list price looks cheaper than it is. Pinned in Task 8.

---

## PR A — Outcomes (branch `claude/llm-routing-slice2-outcomes` from `origin/main`, `--no-track`)

### Task 1: Failed and interrupted calls in the cost views (#5760)

**Files:**
- Modify: `src/repositories/llm_calls_pg.py` (`cost_summary`, `totals_for_sessions`)
- Modify: `app/api/admin_usage.py` (`llm_cost` totals and notes)
- Modify: `cli/commands/admin_usage.py` (`llm-cost` table)
- Modify: `web/src/features/admin-telemetry/sections.tsx` (`LLM_COLUMNS`, the totals `FactStrip`), `web/src/features/admin-telemetry/api.ts` types if hand-written
- Modify: `docs/observability.md` (the `llm-cost` fields), `docs/api-reference.md` (`/api/admin/telemetry/llm-cost` response)
- Create: `changelog.d/llm-cost-failed-calls.md`
- Test: `tests/test_admin_llm_cost_api.py`

**Interfaces:**
- Produces: each `cost_summary` group gains `failed_calls: int` (`status = 'error'`), `incomplete_calls: int` (`status = 'incomplete'`), `error_types: list[str]` (sorted distinct non-null `error_type`); `calls` now counts `status = 'ok'` rows only. Tokens, `cost_usd` and `priced_models` still cover every row. The endpoint's `totals` gains `failed_calls` and `incomplete_calls`.
- Produces: `totals_for_sessions` counts only `ok` rows in `llm_run_count` and picks `primary_model`/`provider` from `ok` rows; a session with only failed rows keeps its token and cost totals, `llm_run_count: 0` and `primary_model: None`.

- [ ] **Step 1: Write the failing tests** in `tests/test_admin_llm_cost_api.py`, seeding with the `_seed` helper shape from `tests/test_admin_llm_routes.py` (copy it; do not import across test modules):

```python
def test_llm_cost_counts_failures_apart(seeded_app_both):
    _seed(
        ("session_analysis", "session_facets", "claude-haiku-5-5", 100, "ok", None),
        ("session_analysis", "session_facets", "claude-haiku-5-5", 0, "error", "LLMModelNotFoundError"),
        ("session_analysis", "session_facets", "claude-haiku-5-5", 50, "incomplete", None),
    )
    group = _group(_cost(seeded_app_both, by="model"), "claude-haiku-5-5")
    assert group["calls"] == 1
    assert group["failed_calls"] == 1
    assert group["incomplete_calls"] == 1
    assert group["error_types"] == ["LLMModelNotFoundError"]
    assert group["input_tokens"] == 150


def test_llm_cost_model_with_only_failures(seeded_app_both):
    _seed(("session_analysis", "session_facets", "claude-haiku-5.5", 0, "error", "LLMModelNotFoundError"))
    body = _cost(seeded_app_both, by="model")
    group = _group(body, "claude-haiku-5.5")
    assert (group["calls"], group["failed_calls"]) == (0, 1)
    assert body["totals"]["failed_calls"] == 1
```

and in the existing PG repo tests for `totals_for_sessions` (find them with `grep -rn totals_for_sessions tests/`), one test: two `ok` rows on model A and three `error` rows on model B for one session give `llm_run_count == 2` and `primary_model == A`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_admin_llm_cost_api.py -k "failures" -q`
Expected: FAIL with `KeyError: 'failed_calls'`.

- [ ] **Step 3: Implement** the repository change with `COUNT(*) FILTER (WHERE status = ...)` and `array_remove(array_agg(DISTINCT error_type), NULL)`, the endpoint totals, and `totals_for_sessions` filtering `status = 'ok'` in the count and in the primary-model subquery.

- [ ] **Step 4: CLI and web.** The `llm-cost` table gets `failed` and `interr.` columns after `calls`; when a group has `error_types`, print them indented on the next line (`    errors: LLMModelNotFoundError`). The summary line reads `$X over N calls (F failed, I interrupted)`. The web table gets a `Failed` column showing `F` or `F (type, type)` and the `FactStrip` gets a `Failed calls` fact. Run `pnpm --dir web check`.

- [ ] **Step 5: Docs and changelog.** `docs/observability.md`: what `calls`, `failed_calls`, `incomplete_calls` and `error_types` count, and that tokens and cost cover every row. Fragment: one line saying failed and interrupted LLM calls are now counted apart in `agnes admin telemetry llm-cost` and the admin telemetry page.

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_admin_llm_cost_api.py tests/test_route_shadow_compare.py -q` (the shadow script reads `cost_summary`'s `calls`; Task 5 changes it, but nothing may break here)
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/repositories/llm_calls_pg.py app/api/admin_usage.py cli/commands/admin_usage.py web/src/features/admin-telemetry docs/observability.md docs/api-reference.md changelog.d/llm-cost-failed-calls.md tests/
git commit -m "fix(llm): count failed and interrupted calls apart in the cost views (#5760)"
```

### Task 2: Escalations and cost per call in the routes view

**Files:**
- Modify: `src/repositories/llm_calls_pg.py` (`route_stats`)
- Modify: `app/api/admin_usage.py` (`build_llm_routes`, `LlmRouteRow`)
- Modify: `cli/commands/admin_usage.py` (`llm-routes` table)
- Modify: `docs/llm-routing.md` (the routes view section), `docs/api-reference.md`
- Test: `tests/test_admin_llm_routes.py`

**Interfaces:**
- Consumes: Task 1's meaning of `ok` (`status = 'ok'`).
- Produces: `route_stats` rows keep `workload`, `purpose`, `calls`, `cost_usd`, `max_input_tokens`, `format_failures`, `models`, and add `ok_calls: int` and `by_model: list[dict]`, one entry per `COALESCE(model_response, model_requested)` with `model`, `ok_calls`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens` (summed over every row of that model) and `cost_usd`. One query grouped by workload, purpose and model, folded in Python.
- Produces: each `LlmRouteRow` adds `ok_calls: int`, `escalations: int`, `escalation_rate: float | None`, `cost_per_call_usd: float | None`, `cascade_only_cost_per_call_usd: float | None`, and the warning code `cascade_costs_more`.

Definitions (S4): `escalations` is the `ok_calls` of the `by_model` entry equal to `cascade_model` when `cascade_model` is set and differs from `model`, else 0. `escalation_rate = escalations / ok_calls`. `cost_per_call_usd = cost_usd / ok_calls` (all rows' cost, so escalations and billed failures are included). `cascade_only_cost_per_call_usd` prices the primary model's `by_model` token sums at the cascade model's rates with `aggregate_cost_usd` and divides by `ok_calls`; `None` without a cascade. All three ratios are `None` when `ok_calls == 0`, rounded to 6 places. `cascade_costs_more` is added when both costs are set and `cost_per_call_usd > cascade_only_cost_per_call_usd`.

- [ ] **Step 1: Write the failing tests**

```python
def test_routes_counts_escalations_and_cost_per_call(seeded_app_both):
    ai = {"routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
          "cascades": {"session_analysis/session_facets": "claude-sonnet-5-5"}}
    rows = [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "ok", None)] * 10
    rows += [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "error", "LLMFormatError")] * 2
    rows += [("session_analysis", "session_facets", "claude-sonnet-5-5", 10_000, "ok", None)] * 2
    _seed(*rows)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert (row["ok_calls"], row["escalations"]) == (12, 2)
    assert row["escalation_rate"] == pytest.approx(2 / 12, abs=1e-6)
    assert row["cost_per_call_usd"] == pytest.approx(row["cost_usd"] / 12, abs=1e-6)
    assert row["cascade_only_cost_per_call_usd"] is not None
    assert "cascade_costs_more" not in row["warnings"]


def test_routes_without_successful_calls_has_no_ratios(seeded_app_both):
    ai = {"routes": {"session_analysis/session_facets": "light"},
          "cascades": {"session_analysis/session_facets": "standard"}}
    _seed(("session_analysis", "session_facets", "claude-haiku-5-5", 100, "error", "LLMFormatError"))
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["ok_calls"] == 0
    assert row["escalation_rate"] is None and row["cost_per_call_usd"] is None
```

The `_seed` helper writes 10 output tokens per row; keep it. Add one more test where the cascade is the cheaper model (`routes` → `claude-sonnet-5-5`, `cascades` → `claude-haiku-5-5`, mostly escalated rows) and assert `cascade_costs_more` is in `warnings`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py -k "escalation or ratios or costs_more" -q`
Expected: FAIL with `KeyError: 'ok_calls'`.

- [ ] **Step 3: Implement** `route_stats` and `build_llm_routes` per the definitions above, keeping every existing field and the rows built for configured-but-unseen keys (they get `ok_calls: 0`, `by_model: []`).

- [ ] **Step 4: CLI and docs.** The `llm-routes` table adds `esc %`, `$/call` and `$/call casc.` after `fmt fail`; `-` where `None`. `docs/llm-routing.md` defines the three numbers in one short paragraph each, says an escalation is a successful call on the cascade model, and that a config change inside the window mixes old and new routes. Name the `cascade_costs_more` warning and what to do about it ("send the purpose back to the cascade's tier").

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/repositories/llm_calls_pg.py app/api/admin_usage.py cli/commands/admin_usage.py docs/llm-routing.md docs/api-reference.md tests/test_admin_llm_routes.py
git commit -m "feat(llm): show escalations and cost per call for each model route"
```

### Task 3: The routes view resolves as each call site does (slice-1 R18)

**Files:**
- Modify: `connectors/llm/routing.py` (new registry and lookup)
- Modify: `app/api/admin_usage.py` (`build_llm_routes` passes the call site's legacy model and default tier)
- Modify: every call site that passes `legacy_model=` or `default_tier=` with a literal workload (list: `grep -rn "legacy_model=\|default_tier=" app src services cli --include='*.py'`), so each uses the function the registry names instead of inline logic
- Test: `tests/test_llm_routing_call_sites.py`, `tests/test_admin_llm_routes.py`

**Interfaces:**
- Produces: `CALL_SITE_DEFAULTS: dict[str, tuple[str | None, str | None]]` in `connectors/llm/routing.py`, keyed by `route_key(workload, purpose)`, value `("package.module:function", default_tier)`. The function takes no arguments and returns the legacy model the call site would pass today (`str | None`), reading config live. `auto_title` is `(None, "light")`.
- Produces: `call_site_defaults(workload: str, purpose: str | None) -> tuple[str | None, str | None]` — exact key, then the workload alone; imports and calls the function lazily; an exception is logged at warning and yields `None`.
- Consumes in `build_llm_routes`: `resolve_route(workload, purpose, ai_config=ai, enabled=enabled, legacy_model=..., default_tier=...)` from `call_site_defaults`.

The call sites whose legacy logic is inline today get a small public function in their own module (for example `src/ingest/scan_ocr.py`'s `_legacy_default_model` becomes `legacy_default_model`; session facets gets one that reproduces `model if provider_settings(ai) else None`; corporate memory returns its pinned `corporate_memory_v2.model`, else the model `build_memory_extractor` defaults to). The call site then calls that same function, so the view and the call cannot drift.

- [ ] **Step 1: Write the failing tests**

```python
def test_every_legacy_call_site_is_registered():
    from connectors.llm.routing import CALL_SITE_DEFAULTS
    assert set(_literal_legacy_call_keys()) <= set(CALL_SITE_DEFAULTS)
```

where `_literal_legacy_call_keys()` walks the AST of `app/`, `src/`, `services/` and `cli/` for calls named `route_model`, `create_routed_extractor` or `resolve_route` that pass `legacy_model` or `default_tier` and whose first argument (and second, if a literal) are string constants, yielding `route_key(...)`. Every registered function must import: `assert all(callable(_load(path)) for path, _ in CALL_SITE_DEFAULTS.values() if path)`.

In `tests/test_admin_llm_routes.py`:

```python
def test_routes_view_shows_the_legacy_model(seeded_app_both):
    _seed(("ocr", "scan_ocr", "claude-sonnet-5", 100, "ok", None))
    with patch("src.ingest.scan_ocr.legacy_default_model", return_value="claude-sonnet-5"):
        row = _row(_routes(seeded_app_both, ai={"model": "claude-haiku-5-5"}), "ocr", "scan_ocr")
    assert (row["model"], row["source"]) == ("claude-sonnet-5", "legacy")
```

and one for `auto_title`: seed one `("auto_title", None, "claude-haiku-5-5", 100, "ok", None)` row, no route, `ai.model` set; the row shows `MODEL_TIERS["haiku"]` with source `default_tier:light`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_llm_routing_call_sites.py tests/test_admin_llm_routes.py -k "registered or legacy_model or auto_title" -q`
Expected: FAIL with `ImportError: cannot import name 'CALL_SITE_DEFAULTS'`.

- [ ] **Step 3: Implement** the registry, `call_site_defaults`, the per-call-site functions, and the view change.

- [ ] **Step 4: Run the call-site parity suite and the new tests**

Run: `.venv/bin/pytest tests/test_llm_routing_call_sites.py tests/test_llm_routing.py tests/test_admin_llm_routes.py -q`
Expected: PASS, with the existing switch-off parity tests unchanged.

- [ ] **Step 5: Commit**

```bash
git add connectors/llm/routing.py app/api/admin_usage.py app src services cli tests/test_llm_routing_call_sites.py tests/test_admin_llm_routes.py
git commit -m "fix(llm): resolve the routes view as each call site resolves its model"
```

### Task 4: No second config load for callers that found no `ai:` block

**Files:**
- Modify: `connectors/llm/factory.py` (`create_routed_extractor`)
- Test: `tests/test_llm_routing.py`

**Interfaces:**
- Produces: `create_routed_extractor(..., ai_config: dict | None | _Unset = UNSET)`. Only the default `UNSET` loads config; an explicit `None` means "the caller looked and found none" and is used as is. `UNSET` is a module-level sentinel in `connectors/llm/factory.py`. Existing callers that pass nothing keep loading.

- [ ] **Step 1: Write the failing test**

```python
def test_routed_extractor_trusts_an_explicit_none(monkeypatch):
    calls = []
    monkeypatch.setattr("connectors.llm.factory._load_ai_config_or_none", lambda: calls.append(1) or {"model": "x"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0000000000000000000000")
    create_routed_extractor("builder", ai_config=None)
    assert calls == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_llm_routing.py -k explicit_none -q`
Expected: FAIL, `calls == [1]`.

- [ ] **Step 3: Implement** the sentinel.

- [ ] **Step 4: Run the routing suites**

Run: `.venv/bin/pytest tests/test_llm_routing.py tests/test_llm_routing_call_sites.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add connectors/llm/factory.py tests/test_llm_routing.py
git commit -m "fix(llm): build a routed extractor without reloading config the caller already read"
```

### Task 5: Shadow-compare estimate counts what a real run would call

**Files:**
- Modify: `scripts/dev/route_shadow_compare.py` (`estimate_cost`, `_print_dry_run`, `main`)
- Test: `tests/test_route_shadow_compare.py`

**Interfaces:**
- Consumes: Task 1's `calls` (successful calls only) from `cost_summary`.
- Produces: `estimate_cost(model: str, sample: int, comparable: int) -> dict` with `calls`, `per_call_usd`, `total_usd` and `comparable`. Per-call tokens are the group's token sums (every row, so retries and billed failures count) divided by successful `calls`; `total_usd = per_call_usd * comparable`, where `comparable` is the number of stored rows in the sample that are not probes. `main` computes `comparable` from `_stored_rows(sample)` before printing.

- [ ] **Step 1: Write the failing test** — with a stubbed `cost_summary` returning one `session_facets` group (`calls: 4`, `input_tokens: 200_000`, `output_tokens: 20_000`, cache 0; per call stays under Haiku 5.5's 100,000-token long-prompt threshold) and a sample of 5 stored rows of which 2 are probes:

```python
def test_estimate_prices_retries_and_skips_probes(monkeypatch):
    result = estimate_cost("claude-haiku-5-5", 5, comparable=3)
    assert result["per_call_usd"] == pytest.approx(50_000 * 0.10 / 1e6 + 5_000 * 0.50 / 1e6)
    assert result["total_usd"] == pytest.approx(result["per_call_usd"] * 3)
```

and a dry-run output test asserting the printed line `estimated cost for 3 comparable conversations (2 probes skipped)`.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_route_shadow_compare.py -q`
Expected: FAIL with `TypeError: estimate_cost() got an unexpected keyword argument 'comparable'`.

- [ ] **Step 3: Implement.** The paid path is unchanged and is not run (Global Constraints).

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_route_shadow_compare.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/dev/route_shadow_compare.py tests/test_route_shadow_compare.py
git commit -m "fix(llm): estimate a shadow comparison on comparable conversations, retries included"
```

**PR A close-out:** changelog fragment `changelog.d/llm-routes-escalations.md` for Task 2 (Task 1 has its own). Run `python3 scripts/verify_syncmap.py`, the smoke lane, `pnpm --dir web check`, and by hand `tests/test_documentation_api_triple_surface.py` and the api-reference inventory (memory: those gates are deselected from the lanes). PR body: the S3–S5 rulings, AC-1…AC-3 mapped to tests, `Refs #5973`, `Fixes #5760` only after AC-4 is done. After merge, AC-4: a read-only `agnes admin telemetry llm-cost --window 7d --by model --json` against agnes.keboola.systems (or Jordan runs it), recording the `claude-sonnet-4-5@20250929` error types and their call site in #5760; tick the three carry-overs in #5973.

---

## PR B — Prices and the cost preview (branch `claude/llm-routing-slice2-prices` from `origin/main` after PR A merges)

### Task 6: Admin-set prices in the pricing module

**Files:**
- Modify: `src/llm_pricing.py`
- Test: `tests/test_llm_pricing.py`

**Interfaces:**
- Produces: `ModelPrice.prompt_cache: bool = True`.
- Produces: `parse_admin_price(text: str) -> ModelPrice` — space-separated `name=number` pairs; names `input`, `output`, `cache_read`, `cache_write`, each per million tokens. `input` and `output` are required, `input > 0`, every number `>= 0`, no name twice, `cache_write` only with `cache_read`. With `cache_read`: `cache_read_multiplier = cache_read / input`, `cache_write_multiplier = (cache_write or input) / input`. Without it: both multipliers `1.0` and `prompt_cache=False`, so cached tokens price as uncached input. Raises `ValueError` naming the bad part. The pure parse may be `functools.lru_cache`d.
- Produces: `admin_prices() -> dict[str, ModelPrice]` — while `llm_model_routing` is on, `get_value("ai", "prices", default=None)` parsed per entry, keys stripped and lowercased; an entry for a model the built-in table already knows (checked against `PRICES` directly, never through `_resolve`, which calls `admin_prices()`), or one that fails to parse, is skipped with a `logger.warning`; any error reading config or the switch returns `{}`. Lazy imports of `app.switches.switch_value` and `app.instance_config.get_value` inside the function.
- Produces: `_resolve` order becomes `PRICES` exact → `PRICES` longest prefix → `admin_prices()` exact → `(None, DEFAULT_PRICE)`. An admin match returns key `f"admin:{model}"`, so `known_model`, `resolve_price_key` and the stored `priced_as.price_key` all see it. External `genai_prices` stays after it in `_priced`.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_admin_price_without_cache_prices_cache_as_input():
    price = parse_admin_price("input=0.30 output=2.50")
    assert (price.input_per_mtok, price.output_per_mtok, price.prompt_cache) == (0.30, 2.50, False)
    assert price.cache_read_per_mtok == pytest.approx(0.30)


def test_parse_admin_price_with_cache():
    price = parse_admin_price("input=1.00 output=4.00 cache_read=0.10")
    assert price.prompt_cache and price.cache_read_per_mtok == pytest.approx(0.10)
    assert price.cache_write_per_mtok == pytest.approx(1.00)


@pytest.mark.parametrize("text", ["output=1", "input=0 output=1", "input=1 output=-1",
                                  "input=1 output=1 cache_write=2", "input=1 input=2 output=1", "input=x output=1"])
def test_parse_admin_price_refuses(text):
    with pytest.raises(ValueError):
        parse_admin_price(text)


def test_admin_price_fills_a_gap_only(monkeypatch):
    _prices(monkeypatch, {"gemini-2.5-flash": "input=0.30 output=2.50",
                          "claude-haiku-5-5": "input=9 output=9", "broken": "input=?"}, enabled=True)
    assert resolve_price_key("gemini-2.5-flash") == "admin:gemini-2.5-flash"
    assert resolve_price("claude-haiku-5-5").input_per_mtok == 0.10
    assert resolve_price_key("broken") is None


def test_admin_prices_ignored_with_routing_off(monkeypatch):
    _prices(monkeypatch, {"gemini-2.5-flash": "input=0.30 output=2.50"}, enabled=False)
    assert resolve_price_key("gemini-2.5-flash") is None
```

`_prices` patches `app.instance_config.get_value` to return the map for `("ai", "prices")` and `app.switches.switch_value` to return `enabled`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_llm_pricing.py -k "admin" -q`
Expected: FAIL with `ImportError: cannot import name 'parse_admin_price'`.

- [ ] **Step 3: Implement** per the Interfaces block.

- [ ] **Step 4: Run the pricing and ledger suites**

Run: `.venv/bin/pytest tests/test_llm_pricing.py tests/test_broker_llm_calls.py tests/test_admin_llm_routes.py -q`
Expected: PASS; with no `ai.prices` every existing figure is unchanged.

- [ ] **Step 5: Commit**

```bash
git add src/llm_pricing.py tests/test_llm_pricing.py
git commit -m "feat(llm): price a model the price table does not know from ai.prices"
```

### Task 7: Save `ai.prices`, and refuse an unpriced cascade (slice-1 carry-over)

**Files:**
- Modify: `app/api/admin.py` (`_KNOWN_FIELDS["ai"]["prices"]`, `_validate_ai_routing`)
- Modify: `app/api/server_config_layout.py` (help for `ai.prices` in the *AI provider* group)
- Modify: `docs/llm-routing.md` (an *Admin-set prices* subsection), `docs/CONFIGURATION.md` if it lists `ai.*` keys
- Create: `changelog.d/llm-admin-set-prices.md`
- Test: the existing save-validator tests for `ai.routes` (find with `grep -rln "ai_route_unknown_workload" tests/`)

**Interfaces:**
- Consumes: `parse_admin_price`, `known_model` from Task 6.
- Produces: `_KNOWN_FIELDS["ai"]["prices"]` — `kind: "map"`, `key_kind: "string"`, `value_kind: "string"`, `default: {}`, hint: `Price per million tokens for a model the built-in price table does not know, as "input=0.30 output=2.50", optionally with cache_read= and cache_write=. Without cache_read the model is treated as not caching prompts. Used while the llm_model_routing switch is on.`
- Produces refusals through `_ai_routing_refusal` (422, same shape as slice 1): `ai_price_invalid` (the parse error's text), `ai_price_known_model` (`{model} is already in the price table`), and `ai_cascade_unpriced` (`ai.cascades.{key} sends escalations to {model}, which has no price; add it to ai.prices`). "Priced" means `known_model(model)` after applying the *effective* `ai.prices` (current overlay plus the patch), so a cascade and its price can be saved in one apply. `"prices"` joins the keys that make `_validate_ai_routing` run.

- [ ] **Step 1: Write the failing tests** following the existing refusal tests' request shape:

```python
def test_save_refuses_a_malformed_price(...):            # ai.prices.gemini-2.5-flash = "input=0.30" -> 422 ai_price_invalid
def test_save_refuses_a_price_for_a_known_model(...):    # ai.prices.claude-haiku-5-5 = "input=1 output=1" -> 422 ai_price_known_model
def test_save_refuses_an_unpriced_cascade(...):          # routes x -> light, cascades x -> "gemini-2.5-flash" -> 422 ai_cascade_unpriced
def test_save_accepts_a_cascade_priced_in_the_same_apply(...):  # same, plus ai.prices.gemini-2.5-flash -> 200
```

Each asserts the status, `detail["code"]` and `detail["field"]`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest <the validator test file> -k "price" -q`
Expected: FAIL, saves return 200.

- [ ] **Step 3: Implement** the field, the help text and the three refusals. The cascade check needs `routing_enabled()` treated as on for the price lookup at save time: evaluate with the effective map directly (`parse_admin_price` per entry plus `known_model`), not through `admin_prices()`, which depends on the live switch.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest <the validator test file> tests/test_switches.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin.py app/api/server_config_layout.py docs/llm-routing.md docs/CONFIGURATION.md changelog.d/llm-admin-set-prices.md tests/
git commit -m "feat(llm): save admin-set prices and refuse a cascade onto an unpriced model"
```

### Task 8: Cost preview for a route change

**Files:**
- Modify: `src/repositories/llm_calls_pg.py` (new `token_mix`)
- Modify: `app/api/admin_usage.py` (new `GET /api/admin/telemetry/llm-routes/preview`, `LlmRoutePreviewResponse`)
- Modify: `cli/commands/admin_usage.py` (new `llm-route-preview` command)
- Modify: `src/audit_posture.py` (`READ_POSTURE`: `"GET /api/admin/telemetry/llm-routes/preview": "usage.llm_routes"`), `tests/test_documentation_api_triple_surface.py` (classification like `llm-routes`: CLI `agnes admin telemetry llm-route-preview`, no MCP tool), `tests/db_pg/test_endpoints_smoke.py`, `docs/api-reference.md`, `docs/llm-routing.md`, the OpenAPI snapshot and `web/src/api/schema.d.ts` via `make update-openapi-snapshot`
- Create: `changelog.d/llm-route-cost-preview.md`
- Test: `tests/test_admin_llm_routes.py`

**Interfaces:**
- Consumes: `resolve_target`, `route_key`, `_split_route_key`-style key parsing already in `app/api/admin_usage.py`; `resolve_price`, `aggregate_cost_usd`, `ModelPrice.prompt_cache` from Task 6.
- Produces: `LlmCallsRepository.token_mix(*, workload: str, purpose: str | None, since: datetime | None, long_prompt_tokens: int | None) -> dict[str, Any]` — over every row of the workload (and purpose, when given): `calls` (all rows), `ok_calls`, the four token sums, `cost_usd`, and `long_prompt_input_tokens`, `long_prompt_output_tokens`, `long_prompt_cache_read_tokens`, `long_prompt_cache_creation_tokens` summed over rows whose `input + cache_read + cache_creation` exceeds `long_prompt_tokens` (all zero when it is `None`).
- Produces: `GET /api/admin/telemetry/llm-routes/preview?key=<workload[/purpose]>&target=<tier or model id>&window=30d` (window `7d|30d`, default `30d`), `require_admin`, 404 `llm_model_routing_disabled` while the switch is off, 422 `unknown_workload` for a workload not in `WORKLOADS`. Body: `key`, `window`, `target`, `target_model` (the target resolved through `ai.tiers`), `calls`, `ok_calls`, `recorded_cost_usd`, `estimated_cost_usd`, `estimated_cost_per_call_usd` (`None` without successful calls), `tokens` (the four sums), `cached_input_share`, `no_prompt_cache: bool` (`not resolve_price(target_model).prompt_cache`), `unpriced: bool` (`not known_model(target_model)`; the estimate is then at the default price), and `notes` that always start with `"An estimate: the last {window} of this work's tokens priced at {target_model}'s rates; it assumes the same tokens on the new model."`.

- [ ] **Step 1: Write the failing tests**

```python
def test_preview_prices_the_real_mix(seeded_app_both):
    _seed(*[("session_analysis", "session_facets", "claude-sonnet-5", 50_000, "ok", None)] * 20)
    body = _preview(seeded_app_both, key="session_analysis/session_facets", target="claude-haiku-5-5")
    assert body["calls"] == 20 and body["target_model"] == "claude-haiku-5-5"
    assert body["estimated_cost_usd"] == pytest.approx(1_000_000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)
    assert body["no_prompt_cache"] is False


def test_preview_flags_a_target_without_prompt_cache(seeded_app_both):
    _seed_mix("knowledge", None, "claude-sonnet-5", input_tokens=100_000, cache_read_tokens=900_000, output_tokens=0)
    with _admin_prices({"x-model": "input=1.00 output=1.00"}):
        body = _preview(seeded_app_both, key="knowledge", target="x-model")
    assert body["no_prompt_cache"] is True
    assert body["estimated_cost_usd"] == pytest.approx(1.00, abs=1e-4)


def test_preview_is_hidden_with_routing_off(seeded_app_both):
    assert _preview_status(seeded_app_both, enabled=False) == 404
```

`_seed_mix` is a variant of `_seed` taking explicit cache tokens; `_admin_prices` patches `src.llm_pricing.admin_prices`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py -k preview -q`
Expected: FAIL with 404 from an unknown path (the route does not exist yet; the routing-off test passes for the wrong reason until Step 3, so confirm it again after).

- [ ] **Step 3: Implement** `token_mix`, the endpoint (estimate with `aggregate_cost_usd(model=target_model, ...)` from `token_mix(long_prompt_tokens=resolve_price(target_model).long_prompt_tokens)`), and the CLI command `agnes admin telemetry llm-route-preview KEY TARGET [--window 30d] [--json]`, printing recorded cost, estimated cost, per call, cached share and a `note:` line for `no_prompt_cache` / `unpriced`. Register the route in every surface file listed under **Files**.

- [ ] **Step 4: Run the new tests and the surface gates by hand**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_audit_read_posture.py tests/test_route_auth_guard.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/repositories/llm_calls_pg.py app/api/admin_usage.py cli/commands/admin_usage.py src/audit_posture.py docs tests changelog.d/llm-route-cost-preview.md web/src/api/schema.d.ts
git commit -m "feat(llm): preview what a route change would cost on the work's real token mix"
```

**PR B close-out:** `python3 scripts/verify_syncmap.py`, the smoke lane, the triple-surface and api-reference gates by hand. PR body: S3 for the gate, the price format and why a known model cannot be re-priced, `Refs #5973`. After merge tick the slice-2 price, preview and unpriced-cascade boxes in #5973.

---

## Deferred: named providers (own plan, after PR B)

Rulings already made, so the next plan starts from them:

- **N1. A named provider lists the models it serves.** `ai.providers.<name>` holds `provider` (`anthropic`, `openai_compat`, `vertex`), `base_url`, `vertex`, `structured_output`, `verify_ssl` and `models: [ids]`. A routed decision (source `route:*` or `default_tier:*`, switch on) whose model a named provider lists is built on that provider; everything else stays on the `ai:` provider. A model listed by two named providers is refused on save. This replaces the spec's `provider:` field on a tier or route, which slice 1's string maps cannot carry. Cost if wrong: the same model id cannot be served from two providers for different routes.
- **N2. Its key is the vault row `ai/providers/<name>/api_key`,** set through `PUT|DELETE|GET /api/admin/ai/providers/{name}/key` modelled on `app/api/admin_ai_key.py` (super-admin to write, presence-only read, never MCP), and `agnes admin ai-key set|unset|status --provider NAME`.
- **N3. Acknowledgement.** Saving a provider name the instance has not used before is refused with `ai_provider_needs_acknowledgement` unless the apply carries `acknowledge_subprocessor: [name]`; the audit row records who acknowledged which name. An `openai_compat` host missing from `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` is a warning on save and in the routes view, since the operator sets the allowlist.
- **Open for that plan:** how `/admin/server-config` edits a map of objects (extend the editor, or CLI-only first with a read-only table).
