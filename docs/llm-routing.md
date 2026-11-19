# Plan: Modular LLM Routing for Corporate Memory

> Reviewed by: Claude Opus (author), Google Gemini, Claude Sonnet, OpenAI GPT-5.4
> Feedback incorporated from all three external reviewers.
>
> **Note (2026-10):** the Corporate Memory collector this plan was written for
> (`services/corporate_memory/`) was removed with the legacy corporate memory
> (#3838). The `connectors/llm/` factory it introduced stays, as the LLM path
> for the call sites listed under *Which call sites honor `ai.provider: vertex`*.

## Context

Corporate Memory is a feature that reads team members' local notes (CLAUDE.local.md),
sends them to a small AI model (Claude Haiku) for knowledge extraction, and builds
a shared knowledge base. Currently it's hardwired to call Anthropic's API directly.

Different clients deploying this platform use different AI providers:

| Client profile | AI Provider | Why |
|----------------|------------|-----|
| Enterprise with central AI gateway | LiteLLM proxy | Cost control, audit, policy enforcement |
| Single-vendor deployment | Direct Anthropic | Simplest setup, one provider to operate |
| Multi-model deployments | OpenRouter | Multi-model access, cost optimization |
| GCP-native stack (Claude) | Google Vertex AI | Claude via GCP capacity/billing, keyless (ADC) |
| GCP-native stack (Gemini) | Google Gemini | Existing Google Cloud relationship |

**Problem**: The code only works with Anthropic. Adding a second client means duplicating
or rewriting the AI calling logic.

**Solution**: Extract the AI calling logic into a modular connector that each instance
configures for its own provider. The connector lives in the open-source repo (code),
the configuration lives in the private instance repo (config).

## Design Principles

### 1. Structured Extraction, Not General AI

This connector has one job: send a prompt, get back structured JSON.
It is NOT a general-purpose AI chat interface. The naming and interface reflect this:
`StructuredExtractor` (not "LLMProvider"), `extract_json()` (not "chat" or "generate").

This keeps the scope tight and the interface honest. If we need general AI capabilities
later, we build a separate abstraction.

### 2. Instance Config Drives Provider Selection

Each deployment configures its AI provider in `instance.yaml` (the same file that
already configures authentication, branding, data sources, and catalog integration).
Secrets use `${ENV_VAR}` references, resolved at load time by the existing config loader.

The open-source code never knows which provider it's talking to. It receives a configured
extractor and calls `extract_json()`.

### 3. Backward Compatibility

Existing deployments using `ai.anthropic_api_key` in their config continue to work
without changes. The factory recognizes the legacy config shape and creates the
appropriate provider automatically. No migration step required for existing instances.

### 4. Structured Output Strategy (Configurable)

Not all AI providers support JSON schema enforcement equally. The connector supports
three levels, but the operator controls which are allowed:

1. **JSON Schema mode** — provider enforces the exact schema (best quality)
2. **JSON Object mode** — provider guarantees valid JSON but no schema (good quality)
3. **Prompt-based JSON** — instructions in the prompt ask for JSON (acceptable quality)

By default, all three layers are available as progressive fallback. But the operator
can restrict this in config:

```yaml
ai:
  provider: "openai_compat"
  # --- Structured output quality control ---
  # AI models can return JSON in three ways, each with different reliability:
  #
  # Layer 1 - "json_schema" (best):
  #   The provider enforces an exact schema. Every field, type, and structure
  #   is guaranteed. Available on: Anthropic, OpenAI, Claude via LiteLLM.
  #
  # Layer 2 - "json_object" (good):
  #   The provider guarantees valid JSON, but does not enforce a specific schema.
  #   Fields may be missing or have wrong types. Available on most providers.
  #
  # Layer 3 - "prompt" (acceptable):
  #   The AI is asked to respond in JSON via instructions in the prompt.
  #   No technical enforcement — the model may still return invalid JSON.
  #   Works everywhere, but least reliable.
  #
  # "strict" = only Layer 1. Fail if provider doesn't support json_schema.
  #            Use when data quality is non-negotiable.
  # "json"   = Layer 1, fall back to Layer 2. No prompt-based fallback.
  #            Good balance of quality and compatibility.
  # "auto"   = All three layers as progressive fallback. Maximum compatibility.
  #            Use when you'd rather get imperfect data than no data.
  structured_output: "strict"
```

When set to `"strict"`, the connector will NOT fall back to weaker strategies.
If the provider doesn't support JSON schema, the extraction fails with a clear error.
This is the right choice when data quality is non-negotiable.

### 5. Fail-Safe by Default

- Missing config → Corporate Memory logs a warning and skips AI extraction (doesn't crash)
- AI call fails → item marked as "unsafe" (conservative, nothing leaks)
- Truncated response → detected and retried once
- Auth error → fails fast with clear message (don't retry forever)
- Rate limit → waits and retries with backoff

### 6. Zero Secrets in Logs

The connector NEVER logs:
- API keys, tokens, or any secret values
- Prompt content (may contain user notes with sensitive data)
- Response content (may contain extracted knowledge before sensitivity check)
- Full URLs with query parameters (may contain tokens)

What IS logged:
- Provider type and model name
- Sanitized base URL (scheme + host only, no path/query)
- Structured output strategy selected
- Call duration (latency)
- Error classification (auth/rate_limit/timeout/format — never the error body)
- Whether fallback was triggered

This is a hard rule, not a guideline. API keys and user content must never
appear in logs, stdout, stderr, or error messages propagated to callers.

## Architecture

### Where the code lives

```
OSS Repo (open-source, shared):
  connectors/llm/              ← NEW: AI provider abstraction
    base.py                       Interface definition
    anthropic_provider.py         Direct Anthropic API
    openai_compat.py              Any OpenAI-compatible proxy
    factory.py                    Creates the right provider from config

  services/corporate_memory/
    collector.py               ← MODIFIED: uses connector instead of direct API calls

Instance Repo (private, per-client):
  config/instance.yaml         ← MODIFIED: new ai: section
  .env                         ← MODIFIED: new LLM_API_KEY secret
```

### How it flows

```
instance.yaml (ai: section)
       ↓
  Config loader resolves ${ENV_VAR} secrets
       ↓
  Factory reads provider type, creates extractor
       ↓
  Corporate Memory calls extractor.extract_json(prompt, schema)
       ↓
  Extractor routes to the right API:
    ├─ Anthropic SDK  → api.anthropic.com/v1/messages
    ├─ AnthropicVertex SDK → {region}-aiplatform.googleapis.com (Google ADC, no key)
    └─ OpenAI SDK     → litellm.example.com/v1/chat/completions
                         openrouter.ai/v1/chat/completions
                         any OpenAI-compatible endpoint
```

### Config examples

**Claude on Google Vertex AI (keyless — Google ADC):**
```yaml
ai:
  provider: "vertex"
  vertex:
    project_id: "my-gcp-project"   # or env ANTHROPIC_VERTEX_PROJECT_ID
    region: "global"               # or a specific region; env CLOUD_ML_REGION
  model: "claude-haiku-5-5"   # first-party ids accepted; dated ids
                                       # translate to the @-form automatically
```
`structured_output` is ignored for vertex — like the anthropic provider it
uses native `json_schema` output, so the semantics match exactly. No
`api_key`: credentials come from Application Default Credentials
(GOOGLE_APPLICATION_CREDENTIALS → gcloud ADC → GCE/GKE attached service
account); requires the `anthropic[vertex]` extra (bundled in this repo's
dependencies).

**OpenAI-compatible proxy (LiteLLM, OpenRouter, Azure OpenAI, ...):**
```yaml
ai:
  provider: "openai_compat"
  base_url: "https://litellm.example.com"
  api_key: "${LLM_API_KEY}"
  model: "claude-haiku-5-5"
```

**Single-vendor deployment (direct Anthropic):**
```yaml
ai:
  provider: "anthropic"
  api_key: "${ANTHROPIC_API_KEY}"
  model: "claude-haiku-5-5"
```

**Legacy (existing deployments, no changes needed):**
```yaml
ai:
  anthropic_api_key: "${ANTHROPIC_API_KEY}"
```

## What We're Improving

### A. From Hardwired to Pluggable

**Before**: One provider, baked into the code. Changing provider = changing code.
**After**: Provider is a config choice. Switching from Anthropic to LiteLLM to OpenRouter
is a YAML change + secret rotation. No code touches needed.

### B. From Fragile to Resilient

**Before**: API error = entire collection run fails. No retries.
**After**:
- Transient errors (rate limits, timeouts, network) → automatic retry with backoff
- Permanent errors (bad API key, unsupported model) → fail fast, clear error message
- Truncated responses (model hit token limit) → detected, retried with note
- Model refuses request → logged, item skipped safely

### C. From All-or-Nothing to Progressive Degradation

**Before**: Structured output works or it doesn't. Binary.
**After**: Three fallback layers (schema → json_object → prompt-based). The connector
adapts to what each provider actually supports instead of assuming capabilities.

### D. From Silent to Observable

**Before**: No visibility into what the AI extraction does.
**After**:
- Which provider/model is being used (logged at startup)
- Which structured output strategy was selected (logged once)
- How long each call takes (logged per call)
- Whether fallback was triggered (logged as warning)
- Clear error classification in logs

### E. From Coupled to Separated

**Before**: AI provider choice is an engineering decision embedded in code.
**After**: AI provider choice is an operations decision in instance config.
Each client controls their own provider, model, and API gateway independently.

## Error Handling Strategy

| Error Type | What Happens | Why |
|-----------|-------------|-----|
| Missing `ai:` config | Corporate Memory skips AI extraction, logs warning | Don't crash the whole service |
| Invalid API key | Fail fast, log error, skip collection run | Don't waste retries on permanent failure |
| Rate limit (429) | Wait + retry with exponential backoff (3 attempts) | Transient, will resolve |
| Network timeout | Retry once, then fail | Might be transient |
| Truncated response | Detect via finish_reason, retry once | Model hit token limit |
| Model refusal | Log, mark item as unsafe | Conservative: don't share uncertain content |
| Invalid JSON response | Log, mark item as unsafe | Better to skip than crash |
| Structured output unsupported | Fall back to json_object, then prompt-based | Adapt to provider capabilities |

## Scope Boundaries

**In scope (v1):**
- Anthropic direct provider (existing behavior, tested)
- OpenAI-compatible proxy provider (LiteLLM, verified against a production proxy deployment)
- Backward compatibility with existing `ai.anthropic_api_key` config
- Three-layer structured output fallback
- Custom error hierarchy (auth / rate limit / timeout / format)
- Retry with backoff for transient errors
- Corporate Memory collector integration

**In scope since the Vertex provider landed:**
- Claude on Google Vertex AI (`provider: vertex`) — VertexExtractor subclasses
  AnthropicExtractor, so the whole retry/structured-output loop is shared.

### Which call sites honor `ai.provider: vertex` (TCRD-242 sweep)

Every consumer that builds an extractor through `connectors/llm/factory.py`
(`create_extractor`, `create_extractor_from_env_or_config`,
`vertex_config_or_none` + `create_vertex_extractor`) is Vertex-capable with no
further code changes — that's the whole point of routing through the factory
instead of constructing `anthropic.Anthropic(...)` directly. As of this sweep
that covers: `src/store_guardrails/` (guardrails LLM review — see `llm_review.py` /
`craft_review.py` / `runner.py::default_api_key_loader`),
`src/table_autodoc.py` + `cli/commands/admin_autodoc.py`,
`src/knowledge_digests.py`, `app/api/admin_usage.py` (`POST /api/admin/telemetry/ask`),
and the admin builder endpoints (`app/api/package_builder.py`,
`app/api/mcp_builder.py`, `app/api/entity_builder.py`,
`app/api/agent_builder.py`). `src/ingest/vision.py`
(Tier-2 image OCR) builds a raw `AnthropicVertex`
client via `vertex_config_or_none()` + `connectors.llm.vertex_provider
.create_vertex_client()` instead — same fallback, no `StructuredExtractor`
involved because it needs free-form `messages.create()` rather than
`extract_json()`.

**Interactive chat and the agent-as-API runtime use a *separate* config
surface** — `chat.llm.provider: vertex` / `chat.llm.vertex.*`, not `ai:` —
documented in `docs/cloud-chat.md` under *LLM provider: Google Vertex AI*,
unless `chat.llm.provider: main` makes chat follow the `ai:` provider (*LLM
provider: the main provider*).
That path already covers `app/chat/auto_title.py` (auto-title generation),
`app/chat/readiness.py`'s admin diagnostics probe, and
`POST /api/v1/agents/{slug}/responses` (the agent-as-API runtime spawns a
headless chat session through the same `app/api/broker.py` forwarding path
live chat uses, so pinned-model and token-budget enforcement already apply to
a Vertex-shaped model path there too). Two config blocks exist because they
gate genuinely different surfaces (server-side structured extraction vs. the
sandbox's interactive LLM traffic) — this sweep did not introduce a third.

**Deliberately excluded:** `scripts/eval/arms.py::AnthropicArm` (eval arm A0)
calls the first-party Anthropic API directly, on purpose — it measures the
"bare Claude, no tools" baseline the vendor's own hosted API produces,
independent of Agnes's provider routing; routing it through Vertex would
change what the baseline measures.

**Corporate memory has its own model.** The memory signal pass, the
improvement agent and memory-check drafting build one client through
`src/corporate_memory/llm_client.py::build_memory_extractor`, on the instance's
`ai:` block (or the environment fallbacks) with the model replaced:

| `corporate_memory_v2.model` | Provider | Model used |
|---|---|---|
| set | any | that model, with no fallback |
| blank | `anthropic`, `vertex`, legacy `anthropic_api_key`, or environment credentials | `claude-haiku-5-5`; when the provider answers that model with 404 *not found* or 403 *permission denied* (not 401, which is a bad credential and is raised as before), the run switches once to the model memory used before (`session_analysis.model` on the `ai:` block, else `ai.model`, else the factory default) and logs a warning naming the fix |
| blank | `openai_compat` | `session_analysis.model` on the `ai:` block, else `ai.model`, as before, because a gateway may not route a Claude id at all |

Session facet extraction keeps `session_analysis.model`. On Vertex, Haiku 5.5
is `claude-haiku-5-5` with no `@` date suffix, and it must be enabled in the
project's Model Garden. Add an `ai.vertex.model_regions` entry for
`claude-haiku-5-5` if the configured region does not serve it.

**Ops note before flipping a production instance to Vertex:** verify Claude
model availability in the target region's Vertex AI Model Garden (not every
region carries every model, and availability lags first-party release day),
and verify prompt-caching behavior/pricing parity for the specific model —
Vertex's cache semantics have historically trailed the first-party API and
should not be assumed identical without a live check.

**Explicitly NOT in scope (future):**
- Azure OpenAI, OpenRouter, Gemini — listed as "untested" until verified per-provider
- General-purpose AI chat/generation interface
- Streaming responses
- Multi-turn conversations
- Token usage tracking / cost monitoring (v2 consideration)
- Provider capability auto-detection at startup

## Testing Strategy

### Unit Tests (connector internals)
- Factory creates correct provider from each config shape
- Factory handles legacy `ai.anthropic_api_key` config
- Missing/invalid config raises clear errors
- Each provider formats API calls correctly (mocked SDK)
- Structured output fallback chain works
- Error classification (auth vs rate limit vs timeout)

### Integration Tests (Corporate Memory behavior)
- Full collection run with mocked provider
- Skip when no files changed (hash check)
- Preserve existing item IDs across runs
- Sensitivity check runs only on new items
- Fail-closed on sensitivity check errors
- user_hashes.json written only after successful processing
- Graceful degradation when `ai:` config is missing

### Manual Verification (before production)
- Dry-run against the production LiteLLM proxy deployment
- Verify structured output works through proxy
- Verify sensitivity check works through proxy
- Full collection produces valid knowledge.json

## Deployment

The connector ships with the platform and its SDKs are declared dependencies
(`pyproject.toml`), so enabling a provider on an instance is configuration
only — no code change and no manual install:

1. Add the `ai:` section to `config/instance.yaml` (see the config examples
   above; `config/instance.yaml.example` carries the annotated template)
2. Set the matching secret in `.env` — `ANTHROPIC_API_KEY` for the direct
   provider, `LLM_API_KEY` for an OpenAI-compatible proxy
   (both documented in `config/.env.template`)
3. Restart the service.

**Rollback**: revert the `ai:` section. The legacy `ai.anthropic_api_key`
config shape is still honored, so an instance that never moved off it keeps
working unchanged.

## Risk Assessment

| Risk | Level | Mitigation |
|------|-------|-----------|
| LiteLLM structured output translation | Medium | Three-layer fallback + manual verification before deploy |
| Config migration breaks existing instances | Low | Backward compat shim for legacy config shape |
| New `openai` dependency conflicts | Low | Standard package, declared in `pyproject.toml` |
| Corporate Memory regression | Medium | Expanded behavior tests covering all current logic |

## In-process LLM runtime

Behind the `inprocess_llm_runtime` rollout switch (off by default, see
[`feature-flags.md`](feature-flags.md)), every extractor the factory builds
(`create_extractor`, `create_extractor_from_env_or_config`,
`create_vertex_extractor`) and the personal
artifact agent's wakes run on Pydantic AI inside the Agnes process instead of
the provider SDK clients above. The `StructuredExtractor` contract, its retry,
truncation and deadline semantics and its error types do not change:
`connectors/llm/runtime.py` builds the model and maps provider errors,
`connectors/llm/pydantic_ai_provider.py` is the extractor.

| `ai.provider` | Model | Credentials |
|---|---|---|
| `anthropic` | a Claude id | the AI key (`ai/api_key`), else `ai.api_key` |
| `vertex` | a Claude id, or a Gemini id (`gemini-…`) | Google ADC with `ai.vertex.project_id` and `region`; `model_regions` applies to both |
| `google` | a Gemini id; `ai.model` is required | the AI key |
| `openai` | an OpenAI id; `ai.model` is required | the AI key |
| `openai_compat` | whatever the endpoint serves | the AI key, `ai.base_url` (allowlisted), `ai.structured_output` |

`google` and `openai` exist only while the switch is on: with it off the
factory refuses them with a message naming the switch, and `/admin/server-config`
does not offer them. Both need an explicit model:

```yaml
ai:
  provider: google
  model: gemini-2.5-flash
```

```yaml
ai:
  provider: openai
  model: gpt-5-mini
```

Gemini on Vertex keeps the `vertex` block and names a Gemini model:

```yaml
ai:
  provider: vertex
  model: gemini-2.5-flash
  vertex:
    project_id: my-gcp-project
    region: global
```

For `openai_compat`, `ai.structured_output` keeps its three layers: `strict` is
JSON Schema only, `json` falls back to `response_format: json_object`, and
`auto` falls back further to JSON requested in the prompt.

**Personal artifact agent.** A Claude `personal_agent.model` keeps the
credentials it uses today, from `chat.llm` (API key, workload identity or
Vertex). A model id that is not Claude is served by the `ai:` provider, so
`personal_agent.model: gemini-2.5-flash` with `ai.provider: vertex` runs the
wakes on Gemini in the instance's own Google Cloud project. The wake keeps its
limits (model calls, tool calls, input and output tokens, deadline), its
per-call budget reservation and its stop rules; every model request of the
Pydantic AI run passes through one guard that applies them.

**Usage and cost.** Calls land in the `llm_calls` ledger with the same four
token kinds as before (`input_tokens` is the uncached remainder). A model that
is not in the Claude price table (`src/llm_pricing.py`) is priced from the
`genai-prices` snapshot bundled with the release, at write time, in the
records the runtime writes (the ledger row and the personal agent's budget);
a model neither knows is priced at the default tier, as before. Pricing never
reads the switch, so turning it off changes no stored figure, and every
surface that reprices stored usage (a Codex session among them) prices as it
did before.

**Agent profiles on the tools runtime.** An agent whose runtime is `tools` runs
its agent API, schedule, trigger and delegated runs on this runtime instead of
a sandbox: a Pydantic AI agent in the Agnes process whose only tools are the
Agnes MCP tools the agent reaches, under the same authority, action policy,
unattended approvals, chat limits and budgets as a sandboxed run. Its model is
the agent's pinned model, else `chat.llm.model`, and must be a Claude model,
served with the `chat.llm` credentials as in a sandbox; the `ai:` provider is
never used for agent runs. Most tools load on demand through the provider's
native tool search.
Every call lands in `llm_calls` (workload `agent_api`), priced at write time like
the rest of this runtime, and in `llm_usage`. Details:
[`agents.md`](agents.md#agent-runtime-sandbox-or-tools).

**Not covered.** Chat, Slack, the session API and every agent run on the
sandbox runtime keep their engine ([`cloud-chat.md`](cloud-chat.md)). Server calls that still
use the Anthropic SDK whatever the switch says: auto-titles and the chat
readiness probe (they follow `chat.llm`), fact extraction (Batches API), scan
OCR and image transcription, anonymization, agent avatars, and the store
guardrails reviews and the telemetry question when they run on an Anthropic key
(on Vertex they go through `create_vertex_extractor` and so the runtime).

## Model routing (`llm_model_routing`)

Behind the `llm_model_routing` rollout switch (off by default, see
[`feature-flags.md`](feature-flags.md)), an admin chooses the model for each
kind of server-side AI call instead of every call using the model its feature
setting or `ai.model` names. Nothing changes until `ai.routes`, `ai.tiers` or
`ai.prices` is set. Chat, Slack and every sandboxed agent run keep their own
engine and are not routed. The one exception is a conversation on the Copilot
chat engine whose model a named provider lists; see *Chat on the Copilot
engine* under *Named providers*.

### Keys

All five live under `ai:` in `instance.yaml` (editable in `/admin/server-config`)
and are read on every call, so a change applies to the next call without a
restart.

```yaml
ai:
  tiers:
    light: claude-haiku-5-5
    standard: claude-sonnet-5
    heavy: claude-opus-5
  routes:
    session_analysis/session_facets: light
    corporate_memory: standard
    knowledge: gemini-2.5-flash
  cascades:
    session_analysis/session_facets: standard
  fallbacks:
    session_analysis/session_facets: standard, gemini-2.5-flash
  prices:
    gemini-2.5-flash: input=0.30 output=2.50 cache_read=0.03
```

- **`ai.tiers`** maps `light`, `standard` and `heavy` to model ids. The names
  `haiku`, `sonnet` and `opus` are accepted anywhere a tier is named, as
  aliases of `light`, `standard` and `heavy`. A tier left unset falls back to
  today's `MODEL_TIERS` in `connectors/llm/factory.py` (`haiku`, `sonnet`,
  `opus`), so setting only `heavy` changes only `heavy`.
- **`ai.routes`** maps a key to a tier name or a concrete model id. A key is a
  `workload` (every purpose of that workload) or `workload/purpose` (that
  purpose only). The more specific key wins.
- **`ai.cascades`** maps the same keys to the tier or model a failed answer
  is rerun on. A cascade needs a route under the same key and, while the
  switch is on, a model with a price.
- **`ai.fallbacks`** maps the same keys to the tiers or models, comma-separated
  and tried in order, that a call moves to when its model fails (see
  *Fallback* below). Fallbacks need a route under the same key and, while the
  switch is on, models with a price.
- **`ai.prices`** maps a model id to its admin-set price, for a model the
  built-in price table does not know (see *Admin-set prices* below).
- **`ai.providers`** names more AI providers next to the instance's own, each
  with the models it serves (see *Named providers* below).

A workload is a name from `WORKLOADS` in `src/observability/llm_context.py`,
the same label the call carries into `llm_calls`; a purpose is the free-text
label under it. `agnes admin telemetry llm-routes` lists the ones the ledger
has seen.

### Resolution order

The first match wins.

| Step | Switch on | Switch off |
|---|---|---|
| 1 | The agent's pinned model, when the call runs for an agent that has one | the same |
| 2 | `ai.routes[workload/purpose]`, then `ai.routes[workload]` | skipped |
| 3 | The feature's own model setting (`session_analysis.model` and the like) | the same |
| 4 | The call site's default tier, resolved through `ai.tiers` then `MODEL_TIERS` | the call site's default tier, resolved through `MODEL_TIERS` only (`ai.tiers` is ignored) |
| 5 | `ai.model` | `ai.model` |
| 6 | The built-in default model | the same |

So with the switch on, an explicit route beats the feature's own model
setting; with it off, `ai.routes`, `ai.tiers` and `ai.cascades` are inert and
every call resolves as before. Only a call site that hard-codes a model
declares a default tier (auto-titles declare `light`), which is why step 4
gives the same answer as before while the switch is off. A route target that
is a tier name resolves through `ai.tiers`; anything else is used as a model
id.

The route is resolved once per extractor, when the extractor is built, not on
every call. A long-lived caller builds a new extractor per unit of work (a
turn, a run, a batch), so a config change reaches the next unit. The span
attribute `agnes.route_source` records why a model was chosen: `agent_pin`,
`route:<key>`, `legacy`, `default_tier:<tier>`, `ai.model` or `default`. The
routes view also shows `derived:<key>` for a call whose model is computed from
another call's (see the guardrails second opinion below).

### Cascade

A cascade reruns a structured call once on a stronger model. It triggers when
the first model's answer fails with `LLMFormatError` (which includes
`LLMTruncatedError`) or `LLMRefusalError`, after that model's own retries are
spent. It makes one hop only, so a cascade target has no cascade of its own.
Timeouts, quota errors and provider errors do not trigger it; a fallback
reacts to the last three (see below). Both attempts share the caller's one deadline: if the first
attempt used it up, the call fails with a timeout instead of starting the
second. The ledger records both calls, and the usage the caller sees is the
sum of the two.

### Fallback

A fallback moves a call to another model when the route's model fails, not
when its answer is malformed. `ai.fallbacks` lists, under a route key, the
tiers or model ids to try, comma-separated and in order, for example
`session_analysis/session_facets: standard, gemini-2.5-flash`.

It triggers when the model fails with `LLMUpstreamError` (a provider 5xx),
`LLMModelNotFoundError` (the provider does not serve the model, such as one not
enabled in Vertex Model Garden), `LLMRateLimitError` or
`LLMQuotaExhaustedError`, after that model's own retries are spent. A timeout,
an authentication error or a malformed answer does not fall back. The fallback
wraps the route's whole chain: the route's model, its cascade on a malformed
answer, then each fallback model in turn while the call keeps failing, so a
cascade call that fails falls back too. A fallback model runs alone, with no
cascade of its own; an entry equal to the route's own model, or a repeat, is
skipped. All of them share the caller's one deadline: if none is left, the call
fails with a timeout instead of starting the next model. A fallback model that
cannot be built (a non-Claude model after the in-process runtime was turned
off) is skipped with a warning in the log. The usage the caller sees is the sum
of the attempts.

A fallback answers the failed call only. The next call, whether the next
builder turn or the next item of a batch, starts on the route's model again,
so a model never changes in the middle of a conversation for any other reason.
The one exception is a model that is gone rather than busy: when the route's
own model fails with `LLMModelNotFoundError` or `LLMQuotaExhaustedError` and a
fallback answers, the rest of that unit of work (one turn, one batch, one run)
goes straight to the fallbacks. The same error from the cascade's model does not
retire the route's model. Calls running in parallel on one unit of work (the
session analysis worker runs several at once) each see their own answering model
and usage, so a stored record names the model that answered it. A quota error usually covers the whole provider
account, so a fallback on the same provider tends to fail the same way. A
workload whose own budget is spent does not switch models: the one such budget,
the memory checks' daily cap, exists to stop spending.

Fallbacks apply only to a model chosen by `ai.routes` (source `route:<key>`),
on the call sites that build their call through the router; an agent's own
model has no fallback, and the call sites that take only a model id (see
below) do not fall back. With the switch off, `ai.fallbacks` is ignored. Every
attempt is its own row in `llm_calls`: the failed call keeps `status error` and
its `error_type`, and the call on the fallback model is recorded with
`route_hop` set to `fallback`. A cascade's call carries `cascade` there, and the
span carries the same value as `agnes.route_hop`.

### Admin-set prices

Every LLM call is priced when it is recorded, from the price table in
`src/llm_pricing.py`: exact model id, then the longest known prefix (so a dated
snapshot such as `claude-opus-4-7@20260101` prices as `claude-opus-4-7`), and
for a model that is not Claude the bundled `genai-prices` snapshot where the
in-process runtime asks for it. A model none of these know is priced at the
default price, the most expensive general model's ($5 / $25 per million
tokens). That keeps a guessing budget on the safe side, but it makes a cheap
routed model look as dear as Opus, and a cascade onto it reserve as if it were.

With the switch on, `ai.prices` fills that gap (**Admin-set prices** under
AI → AI provider in `/admin/server-config`, shown while **Route AI calls by
task** is on). The key is the model id and the value its price in USD per
million tokens:

```text
input=<USD> output=<USD> [cache_read=<USD>] [cache_write=<USD>]
```

`input` and `output` are required, `input` above 0, every number 0 or more,
each name once. With `cache_read`, cached reads are priced at that rate and
cache writes at `cache_write`, or at the input rate when it is not given.
Without `cache_read` the model counts as not caching prompts: cached reads and
cache writes are priced as uncached input, and `cache_write` alone is refused.

An admin-set price is used only after the price table and its prefixes, so it
can never re-price a model the table knows: a save that tries is refused, and
an entry already in the overlay for such a model is ignored. It is used before
the `genai-prices` snapshot, so an admin can correct a bundled price. A call
priced from it records `price_key: admin:<model id>` in `priced_as`. An entry
that does not parse (an overlay edited by hand) is skipped with one warning in
the log, and the model prices as before. With the switch off, or with no
`ai.prices`, every price is exactly what it was before.

### Named providers

`ai.providers` adds AI providers next to the instance's own `ai:` provider,
for residency (one kind of work stays with a provider in a given region),
capability (a model the main provider does not serve) and on-prem (a local
endpoint beside a cloud one). The price gap between providers is small; the
cost lever is the tier. Each provider is named, lists the model ids it serves,
and takes the same settings as `ai:` itself:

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
    eu-vertex:
      provider: vertex
      vertex: {project_id: my-eu-project, region: europe-west1}
      models: [claude-sonnet-5-5]
  routes:
    knowledge: gpt-5-mini
    corporate_memory: mistral-large-2
```

- **Which calls go there.** With the switch on, a routed decision (source
  `route:<key>` or `default_tier:<tier>`) whose model a named provider lists is
  built on that provider; so is a cascade model, and so is each fallback model.
  A fallback model whose named provider cannot be built is skipped with a
  warning, and the next one is tried. An agent pin, a feature's own
  model setting, `ai.model` and the default stay on the `ai:` provider even
  when a named provider lists the same model, so adding a provider changes no
  call until a route or tier points at one of its models. A model id is listed
  by one provider at most; a hand-edited overlay that lists one twice makes
  its calls fail rather than pick one. A cascade model whose named provider
  cannot be built (no key, a host outside the allowlist, a kind that needs the
  runtime) is left out with one warning in the log, so the route's own model
  still answers and only the rerun is missing; the routes view names the
  cascade provider's problem.
- **Kinds.** `anthropic`, `vertex` and `openai_compat` always; `google` and
  `openai` only while `inprocess_llm_runtime` is on. `openai_compat` takes
  `base_url` (required), `structured_output` and `verify_ssl`; `vertex` takes
  `vertex.project_id` (required) and `vertex.region` (default `global`). A
  named Vertex provider keeps the region and project it names:
  `ai.vertex.model_regions`, `ANTHROPIC_VERTEX_PROJECT_ID` and
  `CLOUD_ML_REGION` never move its calls.
- **Keys.** A provider's key is its own vault row,
  `ai/providers/<name>/api_key`, set with `agnes admin ai-key set --provider
  <name>`, `PUT /api/admin/ai/providers/{name}/key` or the provider's card under
  Connections on the AI page of `/admin/server-config`, which reads the same
  routes and the provider's status from the routes view; without Postgres that
  view answers `501`, and each card then says so in place of the destination
  and the address check. A provider with no key is also listed on the overview,
  linking to its card. The key is never part of the configuration, and a
  provider never falls back to the instance's AI key (`ai/api_key`,
  `ai.api_key`) or the environment: with no key of its own, calls routed to it
  fail with a message naming the command. Vertex uses Google ADC, as the `ai:`
  provider does, so a Vertex provider needs no key and gets no card; a key
  still saved in its vault row gets one, only so that it can be removed, and
  removing it changes nothing for the calls.
- **A new subprocessor is acknowledged.** A provider is identified by its
  company or endpoint: Anthropic, Google Cloud (Vertex AI), Google (Gemini
  API), OpenAI, or the host of an `openai_compat` `base_url`. A save whose
  `ai.providers` holds one the instance does not use yet (not the `ai:`
  provider, not `chat.llm.provider`, not a provider already saved) is answered
  `409 ai_provider_needs_acknowledgement`, naming each new provider, until it
  is sent with `acknowledge_subprocessor: true` (the editor asks in a dialog;
  the CLI takes `agnes admin config apply --acknowledge-subprocessor`). The
  `instance_config.update` audit row records the acknowledged providers under
  `subprocessors_acknowledged`. Renaming a provider asks nothing; pointing one
  at a new host asks again.
- **The allowlist.** An `openai_compat` provider's host must be in
  `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, which whoever runs the server sets, as
  for `ai.base_url`. Adding one is an operator step as well as a config edit:
  a save naming a host outside the list is refused, and a stored provider
  whose host is later removed shows on the server-config overview and in the
  routes view, and its calls fail.
- **Claude-only workloads never use one.** They call the Anthropic SDK with
  the instance's own credentials, so a save that routes, cascades or falls back
  one onto a model a named provider lists is refused, and a default tier that
  lands there (auto-titles on `light`) carries the `provider_not_followed`
  warning. The agent run review takes only a model id as well and never runs on
  a named provider.
- **What is recorded.** A call made on a named provider carries the span
  attribute `agnes.named_provider`, and its `llm_calls` row has the provider's
  name in `upstream`.
- **Chat on the Copilot engine.** Behind the `copilot_model_providers` rollout
  switch, an agent on the Copilot chat engine that pins a model an
  `openai_compat` or `openai` provider lists runs its conversations on that
  provider, through the chat broker with the provider's own key: Chat
  Completions for `openai_compat`, the Responses API for `openai`. A `vertex`
  provider's models that are not Claude run there too, on Vertex AI's
  OpenAI-compatible endpoint with the server's Google credentials and no
  key. A provider
  takes one more setting for this, `reasoning_effort` (`low`, `medium` or
  `high`, on those three kinds only), sent with every chat call for its models;
  the server-side calls above ignore it. A provider with `verify_ssl: false`
  is refused for chat. `chat.copilot.conversation.model` and
  `chat.copilot.work.model` take such a model too, and every conversation
  with no pinned model then runs on it. The three automatic model tiers
  (`chat.copilot.routing`) take such models as well. Removing a model that a sandbox agent
  still pins (`ai_provider_model_still_pinned`) or that one of those two
  settings names (`ai_provider_model_still_default`) is refused on save while
  the Copilot engine is selected. Details:
  [`cloud-chat.md`](cloud-chat.md#llm-provider-a-named-providers-model-copilot-engine).
- **With the switch off** `ai.providers` is ignored at call time, the key
  routes answer `404 llm_model_routing_disabled`, the key cards are not shown
  and the overview lists no provider problems. A save is still checked, and
  still asks for the acknowledgement: turning the switch on later starts
  routing to the stored providers without another question, so the question
  is asked when a provider is saved.
- **Editing them without JSON.** Behind the `ai_settings_redesign` rollout
  switch, the AI page of `/admin/server-config` lists every provider (the
  `ai:` one as the main provider, each named provider, and chat's
  `chat.llm.provider` while chat is on) with what uses it, and adds, edits and
  removes named providers in a form: name, kind, the fields that kind takes
  (`base_url`; `vertex.project_id` and `vertex.region`), the `models` list,
  `reasoning_effort` and the key. The form writes the same `ai.providers`
  block through `POST /api/admin/server-config` and the key through
  `PUT /api/admin/ai/providers/{name}/key`, so every check above still applies
  and the export is unchanged. `structured_output` and `verify_ssl` keep the
  values already saved. What uses each provider is computed on the server and
  returned as `ai_providers` by `GET /api/admin/server-config/overview`
  (`app/api/server_config_ai_providers.py`). Under the list the same switch
  shows `ai.model` as the model for Agnes's own work and, on the Copilot chat
  engine, chat's model settings as pickers; `chat_models` in the same module
  lists the models chat can run, with the reason each other one cannot, and
  the overview returns it as `ai_chat`. See
  [`cloud-chat.md`](cloud-chat.md#where-an-admin-sets-these). The list also
  lets chat use the main provider (`chat.llm.provider: main`) and go back;
  `chat_main` in the same module says whether chat can, and the overview
  returns it as `ai_chat_main`
  ([`cloud-chat.md`](cloud-chat.md#llm-provider-the-main-provider)).

### Call sites with special rules

- **Claude-only workloads.** `auto_title`, `readiness`, `extraction`, `ocr`,
  `vision`, `anonymization`, `store_guardrails` and `admin_ask` call the
  Anthropic SDK directly, on every provider including `openai_compat`, and
  accept only a Claude model. Except `readiness`, they take their model id
  from the route (or, for `auto_title`, from its default tier `light`; for
  `admin_ask`, from `USAGE_ASK_MODEL` when no route matches) but get no
  cascade and no fallback: the routes view shows no `cascade_model` or
  `fallback_models` for them and warns `cascade_not_followed` or
  `fallback_not_followed` on a cascade or fallback that names one. The agent
  run review (`agent_review`) also takes only a model id and is shown the same
  way. The readiness probe is not migrated: it follows `chat.llm`
  whatever the routes say. With the switch on, a Claude-only call whose resolved model or
  cascade does not start with `claude-` (a route to another model, or a tier
  whose `ai.tiers` model is not Claude) drops that decision, resolves as with
  the switch off and logs one warning naming the workload, the key and the
  rejected model.
- **Corporate memory.** One memory run makes several kinds of call. With the
  switch on and at least one `corporate_memory/<purpose>` route or cascade
  set, the memory client resolves each purpose on its own (for example
  `corporate_memory/memory_check_draft`), once per run. A route or agent pin
  that matches takes over with no fallback. Without a match, memory builds as
  before, including its fallback to the session analysis model.
- **Call sites that ignore routes.** The readiness probe (`readiness`) and
  the agent avatar role pick (`builder/agent_avatar_role`) always run their
  own fixed model. The routes view shows that model with source `legacy`,
  and a route or cascade whose key names one of them carries the
  `route_not_followed` warning. The same goes for the turns the chat engine
  runs, whose model the agent or `chat.llm` sets: `chat/completion`,
  `agent_api/completion` and `corporate_memory/memory_check_run`, and the
  calls of a route comparison (`session_analysis/shadow_compare`, see
  *Comparing before routing*), which run on the model being compared. The routes
  view resolves them as with the switch off, and `observed_models` shows the
  models they ran on. `UNROUTED_CALL_SITES` in `connectors/llm/routing.py`
  lists them.
- **Call sites that resolve above their purpose.** Some calls are recorded
  under a purpose but take their model from a less specific key: the chat
  title (`auto_title/auto_title`) and SharePoint facts extraction
  (`extraction/facts_extraction`, `extraction/facts_retry`,
  `extraction/facts_batch`) resolve at
  workload level, and the scan OCR retry (`ocr/scan_ocr_retry`) reuses the
  model of `ocr/scan_ocr`. The routes view shows the model of the key the
  call resolves, and a route or cascade on the recorded purpose carries the
  `route_not_followed` warning. `RESOLVER_PURPOSES` in
  `connectors/llm/routing.py` lists them.
- **Workflow approvals.** The approver agent's own model is a pin, and no
  route overrides it. An approver with no model of its own follows the default
  chain. The cost it reserves before it runs covers one call on each model its
  route may bill (its own model, its cascade and the most expensive fallback),
  each at the most expensive one's price. Once it has answered, each model's
  tokens are charged at that model's own price.
- **Guardrails second opinion.** The store guardrails first review is routed
  as `store_guardrails` (purpose `llm_review`). The second opinion overrides
  the first verdict, so it may never be weaker. With the switch on it runs on
  the tier one above the model the first review actually used (on the ladder
  `light`, `standard`, `heavy` resolved through `ai.tiers` over `MODEL_TIERS`)
  when that model costs at least as much per input token as the first one, by
  `src/llm_pricing.py`. Otherwise it runs on the most expensive of: that next
  tier, the configured second-opinion model (one `MODEL_TIERS` step above the
  configured review model), and the first review's model itself. A tie goes to
  the earlier in that order; a model with no price is left out, and if none
  has a price the configured second-opinion model runs. With the switch off,
  the configured second-opinion model runs, as before. The second opinion is
  never routed: a `store_guardrails/llm_review_second_opinion` key is refused
  on save, under `ai.routes`, `ai.cascades` and `ai.fallbacks` alike. When its
  model fails, the verdict records the error and the first verdict, a block,
  stands. The routes view shows the model it would run now, computed from the
  first review's route as above, with source
  `derived:store_guardrails/llm_review`, and a route or cascade left on its key
  carries the `route_not_followed` warning. `DERIVED_CALL_SITES` in
  `connectors/llm/routing.py` lists such calls. A verdict records the model the first review ran on as its
  `review_model`, and an earlier verdict is reused only when that matches the
  model the first review would run on now. The audit records the model that
  ran.
- **Gateways.** With `ai.provider: openai_compat`, the resolver still falls
  back to `MODEL_TIERS` for a tier that `ai.tiers` leaves unset, and those are
  Claude ids a gateway cannot serve. Two checks catch it: a save that names
  such a tier is refused with `ai_route_tier_unset_on_gateway`, and the routes
  view warns `tier_unset_on_gateway` for a stored route or cascade that does.
  Set the tier in `ai.tiers`, or name the gateway's model in the route.

### What is refused on save

A save to `POST /api/admin/server-config` that touches `ai.tiers`,
`ai.routes`, `ai.cascades`, `ai.fallbacks` or `ai.prices` is refused with 422 and one of these
error codes, whichever switch state unless the row says otherwise:

| Code | Refused when |
|---|---|
| `ai_tier_unknown` | `ai.tiers` names something other than `light`, `standard`, `heavy` (or an alias), or is not a map |
| `ai_route_bad_key` | a route, cascade or fallback key is not `workload` or `workload/purpose` with non-blank parts, has spaces around a part, is `store_guardrails/llm_review_second_opinion` (derived from the first review, never routed), or the section is not a map |
| `ai_route_unknown_workload` | the key's workload is not in `WORKLOADS` |
| `ai_route_empty_target` | a route, cascade or tier value is blank, or a fallback list has a blank entry |
| `ai_route_claude_only_workload` | a Claude-only route, cascade or fallback resolves to a model that is not a Claude id (a tier counts by its model in `ai.tiers`, else `MODEL_TIERS`), or an `ai.tiers` value that is not Claude would land on a Claude-only route, cascade or fallback that names that tier; checked on every provider |
| `ai_route_not_claude_runtime_off` | a non-Claude model is given while `inprocess_llm_runtime` is off (not checked on `openai_compat`) |
| `ai_route_tier_unset_on_gateway` | on `openai_compat`, a route, cascade or fallback names a tier that has no model in `ai.tiers` |
| `ai_cascade_without_route` | a cascade key has no route under the same key |
| `ai_fallback_without_route` | a fallback key has no route under the same key |
| `ai_cascade_unpriced` | only while the switch is on (or the same save turns it on): a cascade's model (a tier counts by its model) has no price in the price table or in `ai.prices`; also when the save changes the tier, removes the price a stored cascade depends on, or clears `ai.prices` as a whole, and, in the save that turns the switch on, for any stored cascade (field `features.llm_model_routing_enabled`; add the price in that same save) |
| `ai_fallback_unpriced` | the same as `ai_cascade_unpriced`, for a model in a fallback list |
| `ai_price_invalid` | an `ai.prices` value does not parse, or the section is not a map |
| `ai_price_known_model` | an `ai.prices` key is a model the price table already prices, including a dated or prefixed id of one |
| `ai_provider_bad_name` | an `ai.providers` name is not lowercase letters, digits, dashes and underscores starting with a letter (at most 32), or reads as a secret's name (it contains `secret`, `token`, `password`, `passwd`, `api_key`, `private`, `credential` or `dsn`), which the settings page would mask whole |
| `ai_provider_invalid` | a provider block is not an object, names a setting a provider does not take, or gives `base_url`, `structured_output`, `verify_ssl` or `vertex` to a kind that does not use it |
| `ai_provider_unknown_kind` | a provider's `provider` is not `anthropic`, `vertex`, `openai_compat`, `google` or `openai` |
| `ai_provider_runtime_off` | a `google` or `openai` provider is saved while `inprocess_llm_runtime` is off (and the same save does not turn it on) |
| `ai_provider_incomplete` | a provider lists no models, an `openai_compat` provider has no `base_url`, or a `vertex` provider has no `project_id` or a malformed one or region |
| `ai_provider_key_in_config` | a provider block carries `api_key`, a `${...}` reference, or a `base_url` with a user name or password; its key is its vault row |
| `ai_provider_model_duplicate` | a model id is listed by two providers |
| `ai_provider_claude_only_workload` | a route, cascade or fallback on a Claude-only workload names a model a named provider lists |
| `ai_provider_model_still_routed` | the save removes a provider, or a model from its `models`, while a route, cascade or fallback (a tier counts by its model) still names that model; its calls would otherwise move to the `ai:` provider. Change or remove the route in the same save |
| `llm_base_url_host_not_allowed` | an `openai_compat` provider's `base_url` host is not in `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` |

A provider change is checked against the configuration the save writes, and
only the providers the save changes are held to the rules above. A save that
adds a provider the instance does not use yet is answered `409
ai_provider_needs_acknowledgement` after these checks pass (see *Named
providers*).

Only the keys in the save are checked, against the config as it would be
after the save. A later change to `ai.provider` or `ai.tiers` can therefore
leave a stored route inconsistent; the routes view below flags that. A route,
unlike a cascade, may name a model with no price: its calls are then priced at
the default price and the routes view warns `unknown_model`.

### Reading the routes

`GET /api/admin/telemetry/llm-routes?window=1d|7d|30d|all` and
`agnes admin telemetry llm-routes [--window 7d] [--json]` (admin only,
Postgres-backed instances, and only while the `llm_model_routing` switch is
on; with it off the endpoint answers `404 llm_model_routing_disabled`) show one row per workload and purpose that the
ledger saw in the window or that `ai.routes` or `ai.cascades` names:

- `model`, `cascade_model`, `fallback_models` and `source`, as the resolver
  gives them now;
- `observed_models`, the models the ledger recorded for that workload and
  purpose in the window, so a row where the configured model and the observed
  models differ shows a route that was just changed, a pin, or a call site
  that does not follow the route;
- `calls` (every call), `ok_calls` (the calls that completed with `status ok`),
  `cost_usd` (every call, billed failures included), `format_failures` (failed
  calls whose error was a format, truncation or refusal error, which is what a
  cascade reacts to) and `max_input_tokens`;
- `escalations`, `escalation_rate`, `fallbacks`, `fallback_rate`,
  `cost_per_call_usd` and `cascade_only_cost_per_call_usd`, defined below;
- `provider` and `cascade_provider`, the named provider each model runs on
  (`null` for the `ai:` provider);
- `warnings`.

Next to the rows, `providers` lists each named provider with its kind, models,
`subprocessor` (its company or host), `key_set` (`null` for Vertex) and
`host_allowed` (`null` unless `openai_compat`).

An escalation is a successful call on the cascade model. `escalations` counts
the successful calls recorded on `cascade_model`, except those a fallback made
on the same model, and is 0 when the route has no cascade or the cascade model
is the route's own model. `escalation_rate` is `escalations / ok_calls`: the
share of completed calls that needed the stronger model.

`fallbacks` counts the successful calls a fallback model made (recorded with
`route_hop` `fallback`), and `fallback_rate` is `fallbacks / ok_calls`: the
share of completed calls the route's own model could not answer. The failed
attempts before them count in `calls` and `cost_usd`.

`cost_per_call_usd` is `cost_usd / ok_calls`. It counts every call's cost,
escalations and failed attempts that were billed included, so it is what one
completed call cost end to end.

`cascade_only_cost_per_call_usd` is what the same work would have cost with
only the cascade model: the tokens of the primary model's completed calls,
priced at the cascade model's rates, plus what the cascade model's own calls
and the fallback calls actually cost, divided by `ok_calls`. The primary model's failed attempts drop
out, since running the cascade alone would not have made them. It prices the
primary tokens at the cascade's normal rate, without the long-prompt tier, so
it is an approximation for very long prompts. It is empty when the route has
no cascade, when it has no completed call, when the route's own model had no
calls in the window, or when the cascade model has no known price (a gateway
model missing from the price table and the bundled external snapshot). All three ratios are empty (`-` in the CLI) while
`ok_calls` is 0.

A config change inside the window mixes the old and the new route in one row,
so read these numbers over a window that starts after the last change.

The view warns instead of refusing, because these depend on the ledger or on
other settings:

| Warning | Meaning |
|---|---|
| `unseen_purpose` | a route, cascade or fallbacks name a workload and purpose the ledger has no call for in the window, often a typo |
| `cascade_without_route` | a cascade has no route under its key, so it never runs |
| `fallback_without_route` | fallbacks have no route under their key, so they never run |
| `tier_unset_on_gateway` | on `openai_compat`, the route, cascade or a fallback names a tier that has no model in `ai.tiers` |
| `claude_only_non_claude` | the route, cascade or a fallback is on a Claude-only workload and its effective model (the tier's model for a tier) is not Claude, so the call ignores it and resolves as with the switch off |
| `cascade_not_followed` | the cascade is on a Claude-only workload or the agent run review, which run no cascade, so a failed answer is not rerun |
| `fallback_not_followed` | the fallbacks are on a Claude-only workload or the agent run review, which take only a model id, so a failed call does not move |
| `route_not_followed` | the route, cascade or fallbacks name a call site that always runs its own fixed model (the readiness probe, the agent avatar role pick), a chat, agent API or memory check turn (its agent or `chat.llm` sets the model), or a purpose whose calls resolve a less specific key (the chat title, SharePoint facts extraction, the scan OCR retry), so the call ignores it |
| `unknown_model` | the model, an observed model, the cascade model or a fallback model has no price in the price table or in `ai.prices` and is not a current Claude model |
| `context_window` | the largest input seen in the window is larger than the context window of the model or of an observed model |
| `cascade_costs_more` | `cost_per_call_usd` is higher than `cascade_only_cost_per_call_usd`, so the cascade costs more than running the cascade model alone would; send the purpose back to the cascade's tier |
| `provider_key_missing` | the named provider of the route's model, its cascade or a fallback has no key in the vault, so those calls fail |
| `provider_host_not_allowed` | the named provider of the route's model, its cascade or a fallback points at a host outside `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, so those calls fail |
| `provider_runtime_off` | the named provider of the route's model, its cascade or a fallback is `google` or `openai` while `inprocess_llm_runtime` is off, so those calls fail |
| `provider_ambiguous` | the route's model, its cascade or a fallback is listed by two named providers (a hand-edited overlay), so those calls fail |
| `provider_not_followed` | the row is a Claude-only workload or the agent run review whose model a named provider lists; the call runs on the `ai:` provider's credentials instead |

Before turning the switch on, an admin checks a route in two places. The save
itself refuses every route the resolver would reject (the codes above), with
the switch on or off. `agnes admin telemetry llm-cost` with `--by workload`,
`--by purpose` and `--by model` shows the calls made today one dimension at a
time, enough to confirm a workload or purpose is in use before routing it. The
routes view, which joins the three, confirms the result once routing is live.

### Cost preview

`GET /api/admin/telemetry/llm-routes/preview?key=<workload[/purpose]>&target=<tier or model id>&window=7d|30d`
and `agnes admin telemetry llm-route-preview KEY TARGET [--window 30d] [--json]`
(admin only, Postgres-backed instances, and only while the switch is on;
`404 llm_model_routing_disabled` otherwise) estimate what one kind of work
would have cost on another model. The preview takes the calls the ledger
recorded in the window (30 days by default) whose model a route on that key
would set, with their real mix of uncached input, cache writes, cache reads and
output, and prices those tokens at the target model's rates for each kind. For
a workload key that is every purpose of the workload except one that keeps its
own model, derives it from another call or has a route of its own; for a
purpose key, that purpose and any purpose that resolves onto it (the scan OCR
retry onto `ocr/scan_ocr`). `notes` names the purposes left out or added. A tier resolves through `ai.tiers` first, and a model that is not
Claude takes its admin-set price or the bundled `genai-prices` snapshot, as
the in-process runtime records it. A call whose prompt crossed the target's
long-prompt threshold is priced at the long-prompt rate, and a call that went
through the Batches API at the batch rate, as it would be on the target.

The body carries `calls`, `ok_calls`, `recorded_cost_usd` (what the calls cost
as recorded, on the models they ran on), `estimated_cost_usd`, both per
completed call (`null` without one), the four token sums in `tokens`,
`cached_input_share`, and two flags:

- `no_prompt_cache`: the target does not cache prompts (an admin-set price
  without `cache_read`, or a bundled price with no cache discount), so its
  cached reads and cache writes are priced as uncached input. A workload that
  reads most of its input from the cache can then cost more on a model with a
  lower list price.
- `unpriced`: the target has no price anywhere, so the estimate uses the
  default price; add it to `ai.prices` first.

It is an estimate, and `notes` always opens by saying so: it assumes the new
model would get the same tokens, when a different model writes longer or
shorter answers, the window may mix calls from before and after a config
change, and the ledger does not record which calls came from an agent whose
own model wins over routes. `422` answers a key that is not `workload` or
`workload/purpose` (`bad_key`), a workload not in `WORKLOADS`
(`unknown_workload`), a key whose route no call follows, the same keys the
routes view warns `route_not_followed` for (`route_not_followed`), the
standing-instruction capture (`owner_only_purpose`: every aggregate counts its
calls under `chat/completion`, so they are never shown on their own, and a
`chat` preview leaves them out), or a blank target (`empty_target`).

### Comparing before routing

The cost preview says what a route would cost, not whether a cheaper model gives
the same answers. `agnes admin telemetry route-compare` replays stored answers on
another model and compares them, on the instance itself, with no host or
database access. It is behind the same `llm_model_routing` switch
(`404 llm_model_routing_disabled` while it is off), needs a super admin and a
Postgres-backed instance, and spends money only with `--yes`.

```text
agnes admin telemetry route-compare --purpose session_facets --model claude-haiku-5-5 --sample 50 --dry-run
agnes admin telemetry route-compare --purpose session_facets --model claude-haiku-5-5 --sample 50 --yes
agnes admin telemetry route-compare --job <id>
```

Only `session_facets` can be compared, by replaying its stored conversation
facets as described below; any other purpose answers `422 unknown_purpose`.

**Estimate.** `--dry-run`, or a request without `confirm`, makes no model call.
It takes the stored answers of the sample (the most recent first, at most 500),
leaves out the ones that cannot be replayed (probe conversations, which have no
model call, and rows from a prompt version the instance no longer runs), and
prices the last 30 days' average tokens per completed call at the candidate's
rates for the rest, beside what the purpose recorded in those 30 days. It
assumes the candidate writes the same tokens, so a model that answers at more or
less length moves the real cost, which the run measures; conversations that
changed or can no longer be read are skipped when the run starts, which lowers
it.

**Run.** `--yes` (`POST /api/admin/telemetry/route-compare` with
`confirm: true`) queues the `route-compare` job, waits for it and prints the
result; `--job <id>` prints a run's result later. For `session_facets` the job
re-extracts each conversation on the candidate model, pinned whatever the routes
say and with the prompt version that produced the stored row, and discards what
it extracts: nothing stored is changed. It makes at most four calls at a time,
fewer when `session_analysis.max_concurrent` is lower, never retries, and a
worker lost mid-run fails the job instead of paying twice. Every call is
recorded in `llm_calls` under workload `session_analysis` and purpose
`shadow_compare`, with the job id, so it shows in the cost views and stays out of
`session_facets`' own numbers. If the provider refuses the model (not served, no
permission, out of quota) the run stops at once and fails with that reason.

**Result.** Agreement per compared field (task category, outcome, the model's own
task-completed verdict and the reconciled success verdict, which rules such as
explicit feedback or a recorded error can force to the same answer on both
models, so it reads higher than the model's own verdicts); the conversations
compared and skipped, by reason (a conversation that changed or is gone since it
was analysed, a call that failed on the candidate); the models that gave the
stored answers; the disagreements, as a count and the id of each record with the
fields that differed, never conversation text; and the cost: the run's measured
cost on the candidate, what the purpose recorded per call over the last 30 days
on its own models, and the 30-day cost projected from the run's cost per
conversation. Agreement says how often the candidate gives the stored model's
answer, not which of the two is right, and a model does not always repeat
itself: run the comparison once with the model that gave the stored answers to
see that ceiling, then read a few of the disagreeing conversations in the
session analysis audit before routing.

## Chat through an LLM gateway

Chat does not use the `ai:` factory: the chat broker forwards the Anthropic
Messages calls of the docker sandbox's CLI and of the kai-agent engine to one
upstream, picked by `chat.llm.provider` (`anthropic`, `vertex`, `gateway`, or
`main`, which follows the main provider of the `ai:` section when it is
Anthropic or Vertex; see
[`cloud-chat.md`](cloud-chat.md#llm-provider-the-main-provider)).
`gateway` sends them to an Anthropic-compatible endpoint the instance's owner
runs (a LiteLLM proxy, a corporate AI gateway), so chat needs no egress to the
model provider. It is behind the `chat_llm_gateway` rollout switch (ruling 5 of
#5973) and replaces `LLM_DISPATCHER_URL`.

```yaml
features:
  chat_llm_gateway_enabled: true
chat:
  llm:
    provider: gateway
    gateway:
      base_url: https://llm-gateway.example.internal:4000
```

- **The address.** `chat.llm.gateway.base_url` is the address the Anthropic
  SDK would take as its base URL, the part before `/v1/messages`; a path in it
  is kept (`https://gw.example.com/anthropic`). It and `chat.llm.provider` are
  in `/admin/server-config` under Chat → Advanced settings while the switch is
  on (**LLM gateway address**, **Where chat's model calls go**). Its host must be in
  `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, the default-closed list `ai.base_url`
  and named providers use, which whoever runs the server sets. It carries no
  user name, password, query or fragment. It is read on every call.
- **The key.** The gateway's key is its own vault row,
  `chat/llm_gateway/api_key`, set on the **Chat key** card under Connections in
  the Chat area of `/admin/server-config`, with `agnes admin ai-key set
  --chat-gateway` or with `PUT /api/admin/ai/chat-gateway/key` (a super admin
  while super admin mode is on), and read on every call. The broker sends it both as a bearer token
  (`Authorization: Bearer`) and as `x-api-key`; the server's own calls through
  the Anthropic SDK send it as a bearer token, so the gateway must accept one.
  It is never part of the configuration, and chat never falls back to
  `ANTHROPIC_API_KEY`, the AI key or workload identity: with no key, chat calls
  answer `503 chat_llm_gateway_key_missing`.
- **What goes there.** `POST /v1/messages` and `POST /v1/messages/count_tokens`.
  Any other path a sandbox asks for is refused with `404
  gateway_path_not_supported` and audited (`broker_path_rejected`), so a sandbox
  cannot reach the gateway's own admin endpoints with its key. Auto-titles,
  **Test chat** on `/admin/server-config` and the other calls that use the chat
  credentials (agent runs on the tools runtime, the agent avatar role, the
  Artifacts security check, the personal artifact agent) call the gateway with
  the same key. The gateway must
  accept the Claude model ids chat asks for, the chat model and the CLI's
  background model, or map them to models it serves.
- **A new subprocessor is acknowledged.** A save that sets
  `chat.llm.provider: gateway` with a host the instance does not use yet is
  answered `409 ai_provider_needs_acknowledgement` until it is sent with
  `acknowledge_subprocessor: true` (`agnes admin config apply
  --acknowledge-subprocessor`), as for a named provider; the gateway is listed
  as `chat.llm.gateway`, and the `instance_config.update` audit row records it
  under `subprocessors_acknowledged` with the identity `gateway:<host>`.
  Pointing the gateway at another host asks again.
- **A named provider as the gateway.** A gateway that speaks both formats is
  one row of the provider list. Give its `openai_compat` entry in `ai.providers`
  the optional `anthropic_base_url` (same shape and allowlist as
  `chat.llm.gateway.base_url`; refused on any other kind) and set
  `chat.llm.gateway.provider: <name>` with `chat.llm.provider: gateway`:

  ```yaml
  ai:
    providers:
      litellm:
        provider: openai_compat
        base_url: https://llm-gateway.example.internal:4000/v1
        anthropic_base_url: https://llm-gateway.example.internal:4000
        models: [gpt-5.1]
  chat:
    llm:
      provider: gateway
      gateway:
        provider: litellm
  ```

  Chat's Claude calls then go to `anthropic_base_url` with the key of
  `ai/providers/litellm/api_key`; `chat.llm.gateway.base_url` and
  `chat/llm_gateway/api_key` are not read. The `chat_llm_gateway` switch is
  still required. The provider list (`ai_providers` in the settings overview,
  behind `ai_settings_redesign`) then shows no `chat` row: the named row carries
  the use "Chat's Claude calls", and each openai_compat row lists the `formats`
  it speaks. A save is refused when the name is unknown or the provider has no
  `anthropic_base_url` (`chat_llm_gateway_provider_invalid`), including a save
  that removes or renames the provider while chat points at it. The gateway's
  identity for the new-subprocessor check is the host of `anthropic_base_url`.
  `chat.llm.provider` is read at boot, so moving chat to the gateway applies
  after a restart; `chat.llm.gateway.provider` is read on every call.
- **What is refused.** On save: `chat.llm.provider: gateway` while the switch
  is off (`chat_llm_gateway_disabled`), a key in `chat.llm.gateway`
  (`chat_llm_gateway_key_in_config`), any other key or a malformed address
  (`chat_llm_gateway_invalid`), a host outside the allowlist
  (`llm_base_url_host_not_allowed`), and `chat.llm.auth: workload_identity`
  beside it (`chat_llm_gateway_conflict`). At boot, chat does not start on a
  missing or malformed address, a host outside the allowlist or
  `workload_identity`. Vertex is another value of `chat.llm.provider`, so the
  two never combine. A set `LLM_DISPATCHER_URL` is ignored on a gateway, with a
  warning at boot.
- **No restart, and the switch.** `chat.llm.provider` is read on every call, so
  a change applies from chat's next call. The switch, the address and the key are read on every call: with the
  switch off, a configured gateway answers `503 chat_llm_gateway_disabled` and
  chat never falls back to Anthropic, and the key routes answer `404
  chat_llm_gateway_disabled`. Agent runs on the tools runtime and the personal
  agent resolve the gateway once per turn or wake, as they do any other
  credential, so a change reaches them at the next one.
- **What is recorded.** Broker calls land in `llm_calls` with `upstream`
  `gateway`. The chat readiness check lists the switch, the address and the key
  (`chat_llm_gateway_switch`, `chat_gateway_base_url`, `chat_gateway_api_key`),
  and the overview counts the gateway key as chat's key. A recorded **Test
  chat** result goes stale when `chat.llm.*`, the switch or the gateway key
  (audited as `ai.key.update` on resource `chat.llm.gateway`) changes after it. Server calls through
  the gateway are recorded with the provider `anthropic`, the API they speak.

### `LLM_DISPATCHER_URL` is deprecated

`LLM_DISPATCHER_URL` (with `LLM_DISPATCHER_API_KEY`) sent only `POST
/v1/messages` to an operator's dispatcher; every other path still went to
Anthropic, and it was configured through the environment. It keeps working for
one release and logs a warning at startup that names `chat.llm.provider:
gateway`. A later release removes it, its `.env.template` entry and the
`customer-instance` module's `dispatcher_*` arguments, once the operators of
customer-owned installs have been asked whether they set it.

To move to the gateway: put the dispatcher's host in
`AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, turn on `chat_llm_gateway`, store its key
with `agnes admin ai-key set --chat-gateway`, save `chat.llm.provider: gateway`
with its address in `chat.llm.gateway.base_url` (acknowledging the host), then
unset `LLM_DISPATCHER_URL` and restart. Until that restart chat keeps using the
dispatcher; after it, the gateway serves every path and a forgotten
`LLM_DISPATCHER_URL` is ignored with a warning, so chat never goes to
Anthropic in between.
