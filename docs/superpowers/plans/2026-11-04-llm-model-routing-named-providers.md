# LLM Model Routing, Slice 2 (Named Providers) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an admin add AI providers next to the instance's own `ai:` provider (`ai.providers.<name>`, each with its key as its own vault row), send routed models to them, and make saving a provider the instance does not already use an explicit, audited acknowledgement of a new subprocessor for customer data.

**Architecture:** One PR from `origin/main`. `ai.providers` is a map of objects under `ai:`, read live. Each provider lists the model ids it serves; a routed decision whose model a provider lists is built on that provider, with that provider's key and nothing else. The save path validates the block, refuses an `openai_compat` host outside `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, and answers 409 when the save adds an endpoint the instance does not use yet, until the admin acknowledges it. The routes view, the server-config overview, the CLI and the docs say which provider serves each route and what a provider still lacks.

**Tech Stack:** Python 3.13, FastAPI, Typer CLI, Pydantic AI runtime (`connectors/llm/runtime.py`), the `system_secrets` vault, React (`web/`, one small change), pytest.

**Spec:** `docs/superpowers/specs/2026-10-29-per-task-model-routing-design.md` → *Slices* item 2 (named providers) and *Configuration*. Rulings N1–N3 in `docs/superpowers/plans/2026-10-30-llm-model-routing-slice-2.md` → *Deferred: named providers*. Tracking issue https://github.com/keboola/agnes-the-ai-analyst/issues/5973.

## Rulings for Adam (confirm before Task 1)

Each one names what the plan builds, what it departs from, and the cost if it is wrong.

- **A1. A provider lists its models (N1); there is no `provider:` field on a tier or route.** The spec and the task brief say "a `provider:` field on a tier or route"; Jordan's N1 replaced it while planning slice 2. This plan keeps N1:

  ```yaml
  ai:
    provider: vertex
    model: claude-haiku-5-5
    providers:
      openai:
        provider: openai
        models: [gpt-5-mini]
      eu-gateway:
        provider: openai_compat
        base_url: https://llm.eu.example.com/v1
        structured_output: json
        models: [mistral-large-2]
    routes:
      knowledge: gpt-5-mini
      corporate_memory: mistral-large-2
  ```

  Why: slice 1 and PR B made `ai.tiers`, `ai.routes` and `ai.cascades` string maps, and every reader assumes it (the routes view's `_string_map` drops a non-string value without a word, the save validator, the cost preview, the guardrails tier ladder, the shadow script). A `provider:` field turns every value into "string or object" across all of them. With N1 a model id names one endpoint on an instance, which is what `ai.prices`, the context-window table, `observed_models` and the cost preview already key on. The block uses the same keys as `ai:` itself (`provider`, `base_url`, `structured_output`, `verify_ssl`, `vertex`), so the factory builds it with the code that builds `ai:`.
  Cost if wrong: one model id cannot be served by two providers for different work (Claude on Vertex `global` for most calls and on Vertex in the EU for one workload). An object value `{target, provider}` can be added later on top of this, without changing what is built here.

- **A2. "Already uses" compares endpoints, not provider names, and the acknowledgement is one flag.** Each provider has an identity: `anthropic`, `vertex` (Google Cloud), `google` (Gemini API), `openai`, or `openai_compat:<host[:port]>`. The instance already uses the identities of `ai.provider` (with `ai.base_url` for `openai_compat`), of `chat.llm.provider`, and of every named provider stored before the save. A save whose resulting `ai.providers` holds any other identity is answered `409 ai_provider_needs_acknowledgement`, naming each new provider and its company or host, until it is sent again with `acknowledge_subprocessor: true`. The `instance_config.update` audit row then records `subprocessors_acknowledged: [{name, identity}]` with the admin who saved.
  N3 asked for the names (`acknowledge_subprocessor: [name]`) and decided by name. By name needs a stored list of acknowledged names that the same editor cannot write, and it misses an existing provider repointed at a new host. By endpoint needs no new state and catches both. The flag is a boolean because the editor's confirmation retry (`CONFIRMATIONS` in `web/src/features/admin-server-config/api.ts`) and the CLI's `--confirm-widen` are booleans, and the 409 lists every provider the save adds, so the admin confirms exactly those.
  Cost if wrong: removing a provider and adding it back asks again; a provider written into the static `instance.yaml` by an operator is never asked about, as with every other save-time check.

- **A3. A host outside the allowlist is refused on save, not only warned (N3 said warn).** A named `openai_compat` provider whose `base_url` host is not in `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` is refused with the error `ai.base_url` gets today (`422 llm_base_url_host_not_allowed`, its message naming the variable and that the server's operator sets it), with the field `ai.providers.<name>.base_url`. A stored provider whose host later leaves the list (the operator removed it, a hand-edited overlay) shows as an attention item on the server-config overview and a `provider_host_not_allowed` warning in the routes view, and the factory refuses to build it, as it does for `ai.base_url`.
  Why: a provider the factory will not build makes every call routed to its models fail, and `ai.base_url` is already refused this way. The refusal is where server config "says so".
  Cost if wrong: an admin cannot stage a provider before the operator allowlists its host; they save it afterwards.

- **A4. Provider keys are set through REST and the CLI in this PR; the page shows what is missing.** `ai.providers` is edited as JSON in AI → AI provider (as `ai.routes` is), shown while **Route AI calls by task** is on. A provider with no key, or with a host outside the allowlist, is an attention item on the overview that says how to fix it (`agnes admin ai-key set --provider <name>`, or ask the operator for the host). A key field per provider on the page is a `ConnectionCard` per provider in the AI area: a UI change of its own under the frontend rules, left for a follow-up.
  Cost if wrong: until that follow-up, an admin sets a provider key with the CLI or the REST call.

## Scope rulings (made while planning)

- **S1. Only routed decisions use a named provider (N1).** Source `route:<key>` or `default_tier:<tier>`, with `llm_model_routing` on. An agent pin, a feature's legacy key, `ai.model` and the default stay on the `ai:` provider even when a named provider lists the same model, so adding a provider changes no call until a route or a tier points at one of its models. A cascade model is looked up the same way, so a cascade can escalate onto another provider.
- **S2. Claude-only workloads never use a named provider.** `CLAUDE_ONLY_WORKLOADS` call the Anthropic SDK with the instance's own credentials and take only a model id from the route. A save that routes or cascades one of them onto a model a named provider lists is refused (`ai_provider_claude_only_workload`), because the call would otherwise go to the `ai:` provider's account without a word, the opposite of what a residency provider is for. A default tier that lands there (auto-titles on `light`) is a `provider_not_followed` warning in the routes view, not a refusal. Making these call sites provider-aware is a sweep of their own credential code, recorded in the PR body, not built.
- **S3. Kinds.** `anthropic`, `vertex` and `openai_compat` always; `google` and `openai` only while `inprocess_llm_runtime` is on (refused on save with `ai_provider_runtime_off`; the factory raises at build, as for `ai.provider`). Fields: `provider` and `models` (a non-empty list of model ids) always; `base_url` (required), `structured_output` and `verify_ssl` for `openai_compat`; `vertex.project_id` (required) and `vertex.region` (default `global`) for `vertex`.
- **S4. Keys come only from the provider's vault row** `ai/providers/<name>/api_key` (rule 5). A block carrying `api_key` or a `${…}` reference is refused (`ai_provider_key_in_config`). A named provider never falls back to `ai/api_key`, `ai.api_key` or the environment: otherwise a provider pointed at a new host would carry the instance's own key there. A missing key fails the build with a message naming the provider and the command that sets it. Vertex uses Google ADC, as the `ai:` provider does.
- **S5. A named Vertex provider keeps its own region and project.** `vertex_region_for_model` applies the instance's `ai.vertex.model_regions` to every Vertex client, and `resolve_vertex_settings` falls back to `ANTHROPIC_VERTEX_PROJECT_ID` and `CLOUD_ML_REGION`. Neither may move a named provider's calls: its region is used as given and a missing project is a save refusal, never an environment lookup.
- **S6. Names** match `^[a-z][a-z0-9_-]{0,31}$` (they appear in the vault row and the URL path). A model id listed by two providers is refused on save (`ai_provider_model_duplicate`); in a hand-edited overlay the call fails with a message naming both rather than picking one. A model a named provider lists may also be `ai.model` (S1 says which calls go where).
- **S7. Recording.** `LlmCallContext` gains `named_provider`, so the span carries `agnes.named_provider`, and the ledger's `upstream` column records the provider's name for calls made on a named provider (today it repeats `provider` for server-side calls). "Which calls went to provider X" is then answerable from `llm_calls` without a migration.
- **S8. Not covered:** changing `ai.provider` or `chat.llm.provider` itself to a company the instance did not use. That path exists today without the switch; asking for an acknowledgement there changes an ungated flow, so the PR body records it.
- **S9. Rollout (rule 19).** The existing `llm_model_routing` switch: with it off, `ai.providers` is ignored at call time and the overview's provider attention items are not computed; the routes view is already 404. Saves are validated whatever the switch says, like `ai.routes`. Its description in `app/switches.py` gains named providers.
- **S10. On-prem parity (rule 1).** No new dependency and no cloud service: the five kinds already exist in `connectors/llm/runtime.py`. An on-prem instance adds its own endpoint as an `openai_compat` provider, with the host in its operator's allowlist; nothing in `infra/` changes, since the allowlist variable already exists in `infra/modules/customer-instance/variables.tf` (rule 14: adding a host on Keboola's instances is an operator step in their infra repository).
- **S11. C4: no new outside system.** Anthropic API, Vertex AI, the OpenAI-compatible endpoint, the Gemini API and the OpenAI API are all in `docs/c4/model/external-systems.dsl`. The worker's LLM client (`docs/c4/l3/worker/relationships.dsl`) has had no edges to the Gemini API and the OpenAI API since #5659 (only the L1 `agnes ->` edges exist) and no edge to App state, where it reads its keys from `system_secrets`; this PR adds those three edges and regenerates (rule 15, fixed in passing).

## Global Constraints

- No comments in added or changed code; the why goes in the PR body (rule 2).
- One `changelog.d/llm-named-providers.md` fragment; never edit `CHANGELOG.md` (rule 3).
- `ai.providers` is read with `get_value("ai", default=None)` (through `_load_ai_config_or_none`) inside the function that builds, on every build; no module constant, no `lru_cache` (rule 5).
- The key is the vault row only, read with `system_secrets_repo().get(...)` on every build; write-only endpoints, value never returned or audited (`.claude/rules/configuration.md` 4).
- New routes: `require_admin` to read, `require_super_admin` to write (as `/api/admin/ai/key`), `src/audit_posture.py` entries, a `tests/test_documentation_api_triple_surface.py` classification (CLI, never MCP: a credential write), `docs/api-reference.md`, `make update-openapi-snapshot` (`.claude/rules/api-auth-audit.md`).
- REST, CLI, the server-config page and docs change together (rule 8).
- Tests: basic coverage of the new feature in the owning files, a handful in all (rule 13); API tests on `seeded_app`.
- Words (rule 17): *Model Tier*, *Model Route*, *Admin-set Price*, and the new *Named Provider* (Task 5). Say "acknowledge", "subprocessor", "the `ai:` provider".
- `web/` changes run `pnpm --dir web check` and the `agnes-reviewer-ui` pass the UI gate asks for.
- No paid calls: verification uses a local stub endpoint, never a real provider key.

## Review Focus

1. **A named provider never receives the instance's own key** (`ai/api_key`, `ai.api_key`, the environment). With no vault row the build fails naming the provider. Pinned in Task 1.
2. **A named Vertex provider's region and project are used as given**; `ai.vertex.model_regions` and the Vertex environment variables never replace them (S5). Pinned in Task 1.
3. **The acknowledgement compares endpoints, not names**, on the prospective config the apply writes: renaming a provider asks nothing, repointing one at a new host asks again. Pinned in Task 3.
4. **Adding a provider changes no call** until a route or tier points at one of its models, and nothing at all with the switch off (S1, S9). Pinned in Task 1.
5. **A Claude-only workload never reaches a named provider**, and a save that would route one there is refused instead of going quietly through the `ai:` provider (S2). Pinned in Task 3.
6. **An ambiguous model in a hand-edited overlay fails the call** instead of picking a provider (S6). Pinned in Task 1.

---

## Task 1: The provider model and how a routed call is built on it

**Files:**
- Create: `connectors/llm/providers.py`
- Modify: `connectors/llm/routing.py` (`RouteDecision`, `resolve_route`, `LabelledExtractor`)
- Modify: `connectors/llm/factory.py` (`create_routed_extractor`, an explicit key through `create_extractor` / `_create_runtime_extractor` / `_runtime_spec`, `ROUTING_KEYS`)
- Modify: `connectors/llm/runtime.py` (`ModelSpec.region_pinned`), `connectors/llm/vertex_provider.py` (`VertexExtractor` with a pinned region)
- Modify: `src/observability/llm_context.py` (`named_provider`), `src/observability/llm_tracing.py` (`upstream`)
- Test: `tests/test_llm_routing.py`

**Interfaces:**
- Produces in `connectors/llm/providers.py`: `PROVIDER_KINDS = ("anthropic", "vertex", "openai_compat", "google", "openai")`, `PROVIDER_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")`, `provider_key_secret(name) -> str` (`f"ai/providers/{name}/api_key"`), `@dataclass(frozen=True) NamedProvider(name, kind, models: tuple[str, ...], settings: dict)` where `settings` is the block without `models`, `named_providers(ai_config) -> dict[str, NamedProvider]` (skips a malformed entry with one warning, never raises), `provider_for_model(model, ai_config) -> NamedProvider | None` (exact stripped id; two providers listing it raise `ValueError` naming both), `provider_identity(kind, base_url) -> str` and `subprocessor_label(identity) -> str` ("Anthropic", "Google Cloud (Vertex AI)", "Google (Gemini API)", "OpenAI", or the host).
- Produces: `RouteDecision(model, cascade_model, source, provider: str | None = None, cascade_provider: str | None = None)`. `resolve_route` fills them only when `enabled`, the source is `route:*` or `default_tier:*`, and the workload is not Claude-only.
- Produces: `create_routed_extractor` builds a decision whose `provider` is set through `create_named_extractor(provider: NamedProvider, model: str)`: `{**provider.settings, "model": model}` through the same factory path as `ai:`, with `api_key=system_secrets_repo().get(provider_key_secret(name))` passed explicitly (no `page_ai_key()`, no `ai_config["api_key"]`), `region_pinned=True` for `vertex`, and `ValueError("ai.providers.<name> has no key; set it with agnes admin ai-key set --provider <name>")` when a non-Vertex provider has none. The allowlist check is the existing `_require_allowed_base_url`, its message naming `ai.providers.<name>.base_url`. Each model's extractor binds `llm_context(named_provider=...)` around its own calls, so a cascade hop onto another provider is recorded on that provider.
- Produces: `trace_generation` records `upstream=context.named_provider or provider`.

- [ ] **Step 1: Write the failing tests** in `tests/test_llm_routing.py`, reusing its switch and config helpers:

```python
def test_a_route_to_a_listed_model_builds_on_its_provider(monkeypatch, vault):
    _routing_on(monkeypatch)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    system_secrets_repo().upsert("ai/providers/gw/api_key", "sk-gw-0000")
    system_secrets_repo().upsert("ai/api_key", "sk-ant-instance-0000")
    ai = {
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "providers": {"gw": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1", "models": ["mistral-large-2"]}},
        "routes": {"knowledge": "mistral-large-2"},
    }
    routed = create_routed_extractor("knowledge", ai_config=ai)
    assert routed.decision.provider == "gw"
    assert _client_key(routed) == "sk-gw-0000"
    assert create_routed_extractor("builder", ai_config=ai).decision.provider is None


def test_a_named_provider_never_takes_the_instance_key(monkeypatch, vault):
    _routing_on(monkeypatch)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    system_secrets_repo().upsert("ai/api_key", "sk-ant-instance-0000")
    with pytest.raises(ValueError, match=r"ai\.providers\.gw has no key"):
        create_routed_extractor("knowledge", ai_config=_GW_AI)


def test_a_named_vertex_provider_keeps_its_region(monkeypatch):
    _routing_on(monkeypatch)
    monkeypatch.setattr("connectors.llm.vertex_provider._configured_model_regions", lambda: {"claude-sonnet-5-5": "us-east5"})
    ai = {"provider": "anthropic", "providers": {"eu": {"provider": "vertex", "vertex": {"project_id": "p-eu", "region": "europe-west1"}, "models": ["claude-sonnet-5-5"]}},
          "routes": {"knowledge": "claude-sonnet-5-5"}}
    assert _vertex_region(create_routed_extractor("knowledge", ai_config=ai)) == "europe-west1"


def test_named_providers_are_inert_with_routing_off(monkeypatch):
    _routing_off(monkeypatch)
    assert create_routed_extractor("knowledge", ai_config=_GW_AI).decision.provider is None
```

`_client_key` and `_vertex_region` read the built client the way the existing tests in this file do; `vault` is the fixture from `tests/test_admin_ai_key.py`, moved to `tests/conftest.py` only if both files need it (otherwise copied).

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_llm_routing.py -k "provider" -q`
Expected: FAIL, `RouteDecision` has no attribute `provider`.

- [ ] **Step 3: Implement** per the Interfaces block. `"providers"` joins `ROUTING_KEYS` so `provider_settings` keeps it out of the `ai:` provider's own block.

- [ ] **Step 4: Run the routing and factory suites**

Run: `.venv/bin/pytest tests/test_llm_routing.py tests/test_llm_routing_call_sites.py tests/test_llm_connector.py tests/test_admin_ai_key.py -q`
Expected: PASS; with no `ai.providers` every existing decision and client is unchanged.

- [ ] **Step 5: Commit**

```bash
git add connectors/llm src/observability tests/test_llm_routing.py
git commit -m "feat(llm): build a routed model on the named provider that serves it"
```

## Task 2: A provider's key (REST and CLI)

**Files:**
- Modify: `app/api/admin_ai_key.py` (`GET|PUT|DELETE /api/admin/ai/providers/{name}/key`)
- Modify: `cli/commands/admin_ai_key.py` (`--provider NAME` on `status`, `set`, `clear`)
- Modify: `src/audit_posture.py` (`POSTURE` and `READ_POSTURE`: `ai.key.update`, `ai.key.read`), `tests/test_documentation_api_triple_surface.py` (classified like `/api/admin/ai/key`), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py` (or the reason in the PR body: `/api/admin/ai/key` has no smoke either, being vault-only), `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` (`make update-openapi-snapshot`)
- Test: `tests/test_admin_ai_key.py`

**Interfaces:**
- `{name}` must match `PROVIDER_NAME` (422 `bad_provider_name` otherwise). `GET` (admin) returns `{"set": bool, "configured": bool}`, `configured` meaning the name is in `ai.providers`; `PUT {"value"}` and `DELETE` (super-admin) answer 204, with the vault-unavailable 409 of the AI key. Audit through `log_safe(action="ai.key.read" | "ai.key.update", resource="ai", params={"provider": name, "changed" | "removed": ["api_key"]})`.
- A key can be set before its provider is saved, so the two steps go in either order; removing a provider from `ai.providers` leaves its key until `clear`.
- CLI: `agnes admin ai-key status|set|clear --provider NAME` call the provider paths; without `--provider` they behave as today. `status --provider` prints `configured` too and ends with `source: server`.

- [ ] **Step 1: Write the failing test** in `tests/test_admin_ai_key.py`:

```python
def test_a_provider_key_is_its_own_vault_row(seeded_app, vault):
    from src.repositories import system_secrets_repo

    client = seeded_app["client"]
    url = "/api/admin/ai/providers/gw/key"
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.put(url, json={"value": "sk-gw"}, headers=analyst).status_code == 403
    assert client.put(url, json={"value": "sk-gw"}, headers=_auth(seeded_app)).status_code == 204
    assert client.get(url, headers=_auth(seeded_app)).json() == {"set": True, "configured": False}
    assert system_secrets_repo().get("ai/providers/gw/api_key") == "sk-gw"
    assert system_secrets_repo().get("ai/api_key") is None
    assert client.put("/api/admin/ai/providers/GW!/key", json={"value": "x"}, headers=_auth(seeded_app)).status_code == 422
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_admin_ai_key.py -k provider -q`
Expected: FAIL with 404 on the provider path.

- [ ] **Step 3: Implement** the three routes, the CLI option and every surface file listed under **Files**.

- [ ] **Step 4: Run the surface gates by hand** (they are deselected from the lanes)

Run: `.venv/bin/pytest tests/test_admin_ai_key.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_route_auth_guard.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_ai_key.py cli/commands/admin_ai_key.py src/audit_posture.py docs/api-reference.md tests web/src/api/schema.d.ts
git commit -m "feat(llm): store each named provider's key in its own vault row"
```

## Task 3: Saving `ai.providers`, and the acknowledgement

**Files:**
- Modify: `app/api/admin.py` (`_KNOWN_FIELDS["ai"]["providers"]`; `_validate_ai_providers(before, prospective)` and `_gate_new_subprocessors(before, prospective, acknowledged=...)` beside `_gate_bigquery_data_project`, inside the apply lock; `ServerConfigUpdateRequest.acknowledge_subprocessor`; the audit param; two adjustments in `_validate_ai_routing`)
- Modify: `web/src/features/admin-server-config/api.ts` (`CONFIRMATIONS` entry, the flag in the save body)
- Modify: `cli/commands/admin_config.py` (`--acknowledge-subprocessor`, like `--confirm-widen`)
- Test: `tests/test_admin_ai_routing_validation.py`

**Interfaces:**
- `_KNOWN_FIELDS["ai"]["providers"]`: `kind: "map"`, `key_kind: "string"`, `value_kind: "object"`, `default: {}`, hint: `More AI providers next to this one, by name: provider (anthropic, vertex, openai_compat; google and openai with the in-process runtime), the model ids it serves (models), and base_url or vertex as for the main provider. A route or tier that names one of those models runs on that provider. Its key is set with agnes admin ai-key set --provider NAME. Used while the llm_model_routing switch is on.`
- Both checks run on `prospective["ai"]["providers"]`, the config the apply is about to write, so the check and the write cannot disagree about how a nested patch merges.
- 422 refusals in the `_ai_routing_refusal` shape (field `ai.providers.<name>[.<key>]`): `ai_provider_bad_name`, `ai_provider_unknown_kind`, `ai_provider_runtime_off`, `ai_provider_incomplete` (no `models`, `openai_compat` without `base_url`, `vertex` without `project_id` or with a malformed region), `ai_provider_key_in_config`, `ai_provider_model_duplicate`, `ai_provider_claude_only_workload` (S2, also when a `models` change lands on a stored Claude-only route or cascade), and `llm_base_url_host_not_allowed` with the body `_validate_ai_section` returns.
- 409 `ai_provider_needs_acknowledgement`, `{"error", "field": "ai.providers", "providers": [{"name", "subprocessor"}], "message"}`, unless `acknowledge_subprocessor` is true; the message names each provider and its company or host and says customer data will be sent there. `_gate_new_subprocessors` returns `[{name, identity}]`, logged as `subprocessors_acknowledged` on `instance_config.update` next to `tables_widened`.
- In `_validate_ai_routing`: `"providers"` joins the keys that make it run, and `ai_route_not_claude_runtime_off` is not raised for a model a named `openai_compat` provider lists (that kind serves any model without the runtime).
- Web: `CONFIRMATIONS.ai_provider_needs_acknowledgement = { flag: 'acknowledge_subprocessor', title: 'Send customer data to a new AI provider?' }`, and `save` sends `acknowledge_subprocessor: confirmations.includes('acknowledge_subprocessor')`.

- [ ] **Step 1: Write the failing tests** following the request shape already in `tests/test_admin_ai_routing_validation.py`:

```python
def test_a_new_provider_needs_an_acknowledgement(...):    # gw openai_compat, allowlisted -> 409 ai_provider_needs_acknowledgement naming gw; resent with the flag -> 200 and the audit row lists gw
def test_a_provider_on_a_used_endpoint_asks_nothing(...):  # ai.provider anthropic, named anthropic provider -> 200 without the flag
def test_a_host_outside_the_allowlist_is_refused(...):     # -> 422 llm_base_url_host_not_allowed, field ai.providers.gw.base_url
@pytest.mark.parametrize(...)                              # bad name, unknown kind, google with the runtime off, api_key in the block, a model listed twice, a Claude-only route onto a listed model -> 422 with each code and field
def test_a_provider_block_is_refused_when_malformed(...):
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_admin_ai_routing_validation.py -k provider -q`
Expected: FAIL, saves return 200.

- [ ] **Step 3: Implement** the field, both checks, the request flag, the audit param, the web confirmation and the CLI option. Run `pnpm --dir web check`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_admin_ai_routing_validation.py tests/test_switches.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin.py cli/commands/admin_config.py web/src/features/admin-server-config/api.ts tests/test_admin_ai_routing_validation.py
git commit -m "feat(llm): save named providers and acknowledge a new subprocessor"
```

## Task 4: What the admin sees

**Files:**
- Modify: `app/api/admin_usage.py` (`LlmRouteRow`, `LlmRoutesResponse`, `build_llm_routes`)
- Modify: `cli/commands/admin_usage.py` (`llm-routes`: a provider column and a providers block)
- Modify: `app/api/server_config_overview.py` (two attention items)
- Modify: `app/api/server_config_layout.py` (the `ai.providers` field and its `only_when`), `web/src/features/admin-server-config/copy.ts` (search words; a JSON example if `EXAMPLES` carries the map fields' placeholders)
- Test: `tests/test_admin_llm_routes.py`

**Interfaces:**
- `LlmRouteRow` adds `provider: str | None` and `cascade_provider: str | None` (`None` is the `ai:` provider). New warnings: `provider_not_followed` (a Claude-only row whose model a named provider lists), `provider_key_missing`, `provider_host_not_allowed`, `provider_runtime_off` (`google`/`openai` with the runtime off), `provider_ambiguous` (a model listed twice).
- `LlmRoutesResponse.providers: dict[str, LlmProviderStatus]` with `provider`, `models`, `subprocessor`, `key_set: bool | None` (`None` for `vertex`), `host_allowed: bool | None` (`None` unless `openai_compat`).
- Overview, while the switch is on: `ai_provider_key_missing:<name>` (bad: "AI provider <name> has no key, so calls routed to it fail.", action "Set its key" pointing at `ai.providers`, the text naming the CLI command) and `ai_provider_host_not_allowed:<name>` (bad: "AI provider <name> points at <host>, which the server does not allow, so calls routed to it fail. Whoever runs the server adds the host to AGNES_LLM_BASE_URL_HOST_ALLOWLIST.").
- Layout: `ai.providers`, label "AI providers", area `ai`, group "AI provider", tier `advanced`, help in the page's words; it joins `ai.prices` in the `only_when` rule on `features.llm_model_routing_enabled`.

- [ ] **Step 1: Write the failing test**

```python
def test_routes_show_the_provider_and_what_it_lacks(seeded_app_both, monkeypatch):
    ai = {"providers": {"gw": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1", "models": ["mistral-large-2"]}},
          "routes": {"knowledge": "mistral-large-2"}}
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    body = _routes_body(seeded_app_both, ai=ai)
    row = _row(body, "knowledge", None)
    assert row["provider"] == "gw" and "provider_key_missing" in row["warnings"]
    assert body["providers"]["gw"] == {"provider": "openai_compat", "models": ["mistral-large-2"], "subprocessor": "gw.example.com", "key_set": False, "host_allowed": True}
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py -k provider -q`
Expected: FAIL with `KeyError: 'provider'`.

- [ ] **Step 3: Implement** the view, the CLI table, the attention items and the layout entry.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_admin_llm_routes.py tests/test_server_config_layout.py tests/test_design_system_contract.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_usage.py cli/commands/admin_usage.py app/api/server_config_overview.py app/api/server_config_layout.py web/src/features/admin-server-config/copy.ts tests/test_admin_llm_routes.py
git commit -m "feat(llm): show each route's provider and what a provider still lacks"
```

## Task 5: Docs, glossary, C4 and the changelog

**Files:**
- Modify: `docs/llm-routing.md` (a *Named providers* subsection under *Model routing*: the block, which calls follow it, keys, the acknowledgement, the allowlist, Claude-only workloads; rows in *What is refused on save*; the new view fields and warnings)
- Modify: `docs/CONFIGURATION.md` (an `ai.providers` row and the vault row), `docs/api-reference.md` (`acknowledge_subprocessor` on `POST /api/admin/server-config`), `app/user_docs/admin-guide.md` (*Route AI calls by task*: one paragraph on AI providers), `SECURITY.md` (the allowlist also covers named providers), `app/switches.py` (`llm_model_routing` description), `docs/feature-flags.md` if it restates that description, `config/instance.yaml.example` (a commented `providers:` example under `ai:`)
- Modify: `GLOSSARY.md` → *LLM*: **Named Provider**: "An AI provider an admin adds by name next to the instance's own, listing the models it serves; a Model Route or Model Tier that names one of those models runs there, with that provider's own key. Saving one the instance does not already use is acknowledged as a new subprocessor for customer data." _Avoid_: secondary provider, extra provider, provider profile.
- Modify: `docs/c4/l3/worker/relationships.dsl` (`wkLlmClient -> geminiApi`, `wkLlmClient -> openaiApi`, `wkLlmClient -> appState` for the keys in `system_secrets`), then `python3 scripts/c4.py generate`
- Create: `changelog.d/llm-named-providers.md`

- [ ] **Step 1:** Write the docs, glossary entry, C4 edges and the fragment (one line: admins can add AI providers next to the main one and route models to them, behind **Route AI calls by task**; a provider the instance does not use yet is acknowledged when saved).
- [ ] **Step 2:** Run `python3 scripts/c4.py generate` and `python3 scripts/verify_syncmap.py`; fix what it reports.
- [ ] **Step 3: Commit**

```bash
git add docs GLOSSARY.md SECURITY.md app/user_docs app/switches.py config/instance.yaml.example changelog.d/llm-named-providers.md
git commit -m "docs(llm): describe named providers and their acknowledgement"
```

## Task 6: Prove it in the running app

- [ ] **Step 1:** Launch a disposable local Agnes with `verify-agnes-app`, `AGNES_LLM_BASE_URL_HOST_ALLOWLIST=127.0.0.1:<port>` in its environment, and a small stub OpenAI-compatible endpoint on that port that logs the bearer token and model of each request (scratchpad script, never committed).
- [ ] **Step 2:** In `/admin/server-config` turn on **Route AI calls by task**, add `ai.providers.stub` (`openai_compat`, the stub's `base_url`, one model id) and a route `builder: <that model>`, save, and see the acknowledgement dialog name the stub's host; confirm it. Set the key with `agnes admin ai-key set --provider stub`.
- [ ] **Step 3:** Send one agent builder message. Expect the stub to log the provider's key (not the instance's) and the model, and `agnes admin telemetry llm-routes` to show `builder` on provider `stub`, and the `llm_calls` row to carry `upstream = stub`. The stub's answer need not satisfy the builder's schema: a format failure still proves where the call went.
- [ ] **Step 4:** Remove the host from the allowlist, restart, and see the overview's attention item and the routes view warning. Capture screenshots and the stub log as evidence for the PR body.

## Close-out

`python3 scripts/verify_syncmap.py` clean; `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q` green; `pnpm --dir web check`; the surface gates from Task 2 by hand; `/agnes-review` on the diff. PR (ready, not draft) with `Refs #5973`, the A1–A4 rulings as confirmed, S2, S8 and the on-prem statement (S10), the C4 note (S11), the test list and the Task 6 evidence. Arm auto-merge (`gh pr merge <N> --merge --auto`) and run `pr-next-step` after every push. After merge, tick *Named providers* in #5973.
