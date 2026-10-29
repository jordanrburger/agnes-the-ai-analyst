# Per-task model routing — design (draft)

**Status:** draft for discussion, 2026-10-29. Not scheduled.
**Builds on:** the `connectors/llm` factory and the in-process runtime
(#5659, switch `inprocess_llm_runtime`); the per-agent model pin enforced by
the secret broker (`app/api/broker_agent_policy.py`).
**Picks up:** the open half of RFC #683 ("model selection per task"), closed
on 2026-07-07 with the routing policy undecided.

## Problem

Agnes makes server-side LLM calls from about 25 places (builders, session
analysis, corporate memory, digests, artifact summaries and reviews, the
editor assistant, workflow approvals, the wallet, voice, guardrails, issue
triage, autodoc, auto-titles). Each one decides its own model, in one of
four ways:

| How the model is chosen | Examples |
|---|---|
| The instance-wide `ai.model` | package, MCP, entity and agent builders; home brief; digests; wallet; artifact summaries |
| A feature key of its own | `session_analysis.model`, `extraction.model`, `scan_ocr.model`, `issue_triage.model`, `personal_agent.model`, `artifacts.editor_assistant_model`, `guardrails.review_model` |
| A feature key falling back to another feature's key | corporate memory and the taxonomy read `session_analysis.model` |
| Hard-coded | auto-titles (Haiku), the admin usage question (`_ASK_MODEL`) |

The same "put this model over the `ai:` block" helper exists five times
(`resolve_ai_config`, `_with_model`, and inline in `approvals.py`,
`editor_assistant.py` and `standing_instructions/capture.py`). No single
place answers "which model does session analysis use on this instance, and
why". Every task also has to go through the one `ai:` provider, so an admin
cannot send bulk extraction to a cheap model and builder turns to a strong
one without editing several unrelated keys.

The parts needed to fix this already exist:

- `LlmCallContext.workload` is a closed vocabulary (`WORKLOADS` in
  `src/observability/llm_context.py`), and `purpose` names the step. Every
  `llm_calls` ledger row carries both, priced at write time.
- With the runtime switch on, `ModelSpec` can serve any provider/model pair,
  and Vertex serves Gemini as well as Claude by model id.
- The broker already holds an agent to its pinned model.

## Goal

**One function decides the model for each server-side LLM call.** Its input
is the label the call already carries (workload, optionally purpose). It
reads its rules from `instance.yaml` on every call, so an admin can change a
route without a restart, and it can explain every answer it gives.

## Non-goals (v1)

- Routing chat turns or sandboxed agent runs by how hard the prompt looks.
  Chat keeps `chat.llm.model`; a sandboxed agent keeps its pin.
- Classifier- or bandit-based routing (picking a model per request from its
  content). It needs evals per workload first; see slice 4.
- An external gateway. OpenRouter or LiteLLM can still be the `ai:` provider,
  and the router then picks model ids that the gateway serves.
- Routing per user or per group.

## Design

### Term

**Model Route**: a rule that sends one kind of LLM work (a workload,
optionally narrowed to a purpose) to one model. It goes into `GLOSSARY.md`
under a new *LLM* heading, with *Avoid: model policy, model mapping*.

### Configuration (`instance.yaml`, read live)

```yaml
ai:
  provider: vertex
  model: claude-haiku-5-5          # the default route, as today
  routes:
    - workload: builder
      model: sonnet                # tier names resolve through MODEL_TIERS
    - workload: session_analysis
      model: gemini-2.5-flash      # served by the same Vertex provider
    - workload: corporate_memory
      purpose: personal_signal_pass  # a purpose from PERSONAL_PURPOSES
      model: claude-haiku-5-5
```

- `workload` must be in `WORKLOADS`. Saving an unknown workload is refused.
- `purpose` is optional and free text. Server config warns when the ledger
  has seen no call with that purpose in the last 30 days, because a typo
  would otherwise do nothing, silently.
- `model` is a tier name or a concrete id, resolved as `resolve_model_tier`
  does today. A non-Claude id is refused while `inprocess_llm_runtime` is
  off, because the legacy extractors cannot serve it.
- In v1 there is no `provider` field: a route picks a model that the
  instance's `ai:` provider serves. This already covers Claude and Gemini on
  Vertex, and any model behind an OpenAI-compatible gateway. Slice 2 adds
  named providers.

### Resolution order

`resolve_route(workload, purpose=None, agent=None) -> RouteDecision`, in
`connectors/llm/routing.py`:

1. **Agent pin.** If the call runs for an agent with `agents.model`, the pin
   wins. The router never overrides a pin, so the broker's check and the
   router cannot disagree.
2. **The `ai.routes` entry that matches most closely.** A rule with both
   workload and purpose beats a rule with only the workload.
3. **The feature's legacy key** (`session_analysis.model`, etc.), when it is
   set. This keeps every instance that has those keys working exactly as
   today.
4. **`ai.model`.**
5. **`DEFAULT_MODEL`.**

`RouteDecision` holds the resolved model id and its `source`: `agent_pin`,
`route:<index>`, `legacy:<key>`, `ai.model` or `default`. The source goes
onto the LLM span as `agnes.llm.route_source`, so "why did this call use
Opus" is answered from the trace with no extra ledger column.

### Call sites

The factory gets one entry point, used in place of every overlay helper:

```python
create_routed_extractor(workload, *, purpose=None, agent=None)
```

It resolves the route, overlays the model on the `ai:` block (or on the env
fallback chain), and pushes `llm_context(workload=..., purpose=...)` around
the extractor's calls. The value that picks the route and the value the
ledger records are then one value and cannot drift. That matters, because
four modules build an extractor without labelling the workload themselves,
relying on a caller to label it (or on no label at all):
`src/workflows/approvals.py`, `src/corporate_memory/llm_client.py`,
`services/session_processors/facets.py` and `cli/commands/admin_autodoc.py`.

Some calls use the Anthropic SDK directly: auto-titles, fact extraction
(Batches API), OCR, image transcription, anonymization and avatars. They
call `resolve_route` for the model id only and accept only Claude routes. A
non-Claude route for their workload is refused when it is saved, with a
message that names the workload. When the runtime later covers them, the
restriction goes away.

### The per-agent pin

v1 does not change the pin. Slice 3 is the follow-up #5659 names: "choosing
a runtime per agent". An agent that needs no sandbox (schedules, triggers,
the agent API without tools that need a sandbox) can then be pinned to a
non-Claude model and run on the in-process runtime. Today such a run ends
with `model_unavailable`. The broker's allowlist check stays the guard for
sandboxed runs.

### Surfaces (rule 8, rule 10)

- `GET /api/admin/llm/routes`, gated by `require_admin`, read-only: one row
  per workload (and per configured purpose) with the effective model, its
  source and the last 30 days of calls and cost for it from `llm_calls`.
- `agnes admin llm routes`, the same data.
- `/admin/server-config` → *AI*: the same table, with routes edited through
  the existing config apply path. Since `config apply` replaces whole
  sections, the editor sends the full `ai` section.
- MCP: a read tool only if the tool-parity test asks for one; to be decided
  at build time.

### Rollout switch (rule 19)

`model_routes`, `purpose="rollout"`, `default=False`; the `issue` field is
filled in once the issue is filed. While the switch is off, `ai.routes` is
ignored and steps 3 to 5 are what every call site does today, so turning
the switch on with no routes configured changes nothing.

### On-prem parity (rule 1)

No new dependency and no cloud service. Routes name model ids that the
instance's own provider serves, so an on-prem instance on vLLM or LiteLLM
routes between its own models the same way.

## Slices

0. **Refresh `MODEL_TIERS`** to the 5.x family. Today `haiku`, `sonnet` and
   `opus` resolve to the 4.x models, while `CURRENT_CLAUDE_MODELS` already
   lists the 5.x ones. This stands alone and needs no switch beyond a
   changelog fragment, because it changes what `guardrails.review_model:
   haiku` means.
1. **Router, config, switch, read surfaces.** Move every call site to
   `create_routed_extractor` and delete the five overlay helpers.
2. **Named providers.** Add `ai.providers.<name>`, each with its key as a
   vault row, plus a `provider:` field on a route. This lets an Anthropic-key
   instance send one workload to Gemini or OpenAI. Server config previews
   what a route change would cost, using the last 30 days of that workload's
   tokens at the new model's price (`src/llm_pricing.py`, `external_rates`).
3. **Runtime per agent.** Agents that need no sandbox can be pinned to
   non-Claude models (the #5659 follow-up).
4. **Fallback and escalation.** `fallback: [model, ...]` on a route, used
   on `LLMUpstreamError`, `LLMModelNotFoundError`, `LLMRateLimitError`,
   `LLMQuotaExhaustedError`, or when a workload's budget is used up. It generalizes the Haiku → Sonnet → Opus escalation that
   guardrails already does (`docs/STORE_GUARDRAILS.md`). Routing by content
   waits until a workload has a benchmark to judge it against.

## Open rulings

1. **Legacy key versus route.** Above, an explicit `ai.routes` entry beats a
   feature's own key. The alternative: the feature key wins, and routes
   only fill gaps. That is safer for instances with tuned keys, but leaves
   two places to look.
2. **Should legacy keys be deprecated?** One option: server config shows
   each one as a route, and a later release folds them into `ai.routes`.
   The other: keep both indefinitely.
3. **Purpose in v1.** Workload-only routing is simpler. The case for
   purpose: corporate memory and session analysis each have a cheap
   high-volume step and an expensive judgement step under one workload.
4. **Per-agent routes.** Should an agent override routes for the
   server-side calls it triggers (for example, the approval step that judges
   it), or does only its own pin count?
