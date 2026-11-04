# Per-task model routing — design (draft)

**Status:** draft for discussion, 2026-10-29. Not scheduled.
**Builds on:** the `connectors/llm` factory and the in-process runtime
(#5659, switch `inprocess_llm_runtime`); agents that need no sandbox running
in process on the tools runtime (#5666); the per-agent model pin enforced by
the secret broker (`app/api/broker_agent_policy.py`).
**Companion analysis:** Adam Výborný's
[*LLM autorouting v Agnes*](https://artifacts.agnes.keboola.systems/p/oEvSXt5Hw16r7dWIbm5tVSfC)
(Agnes artifact, v4: written 2026-10-27, POC results and the step-1
correction 2026-10-29). It supplies the production cost numbers and the POC
verdicts this design is ordered by (see *Production numbers and the POC*).
The POC code is on
[`claude/llm-routing-poc-a4413b`](https://github.com/keboola/agnes-the-ai-analyst/tree/claude/llm-routing-poc-a4413b/scripts/dev/llm_routing_poc)
(`ae55008fee`).
**Prior art:** `keboola/token-arbitrage`, the dispatcher proof of concept
that routed Agnes chat between model tiers from July 2026 until the Vertex
cutover (see *Prior art*).
**Picks up:** the open half of RFC #683 ("model selection per task"), closed
on 2026-07-07 with the routing policy undecided.

## Built in slice 1 (2026-10-29)

Where the build settled or departed from this draft. Where the two differ,
this section wins; operator reference is
[`docs/llm-routing.md`](../../llm-routing.md#model-routing-llm_model_routing).

- **Routes and cascades are maps,** `ai.routes` and `ai.cascades`, keyed
  `workload` or `workload/purpose`, not a list of entries with `tier`,
  `model` and `cascade` fields. A value is a tier name or a model id.
- **Tiers fall back to `MODEL_TIERS`.** An unset `ai.tiers` entry resolves to
  today's `haiku`, `sonnet` or `opus` model. This replaced slice 0's change
  of the fleet-wide default.
- **Switch-off default-tier rule (R13).** With the switch off, a call site's
  default tier still resolves, through `MODEL_TIERS` only and after the legacy
  key, so the one site that declares a tier (auto-titles, `light`) resolves
  exactly as before. `ai.tiers` is ignored while the switch is off.
- **Resolved once per extractor.** `create_routed_extractor` resolves the
  route when it builds the extractor; long-lived callers build per turn, run
  or batch.
- **Span attribute `agnes.route_source`** records why a model was chosen
  (`agent_pin`, `route:<key>`, `legacy`, `default_tier:<tier>`, `ai.model`,
  `default`); it is a span attribute only, not a ledger column.
- **Warnings in the view, not refusals on save,** for what depends on the
  ledger or on other settings: unseen purpose, unknown model, context window,
  a cascade without a route, a tier unset on a gateway. Save refuses the
  structural errors (unknown tier, bad key, unknown workload, empty target,
  Claude-only workload, non-Claude model with the runtime off, a tier unset on
  a gateway, a cascade without a route).
- **Read surface:** `GET /api/admin/telemetry/llm-routes` and
  `agnes admin telemetry llm-routes`, with `observed_models` beside the
  configured model. Escalations are counted from the ledger's failure rows
  (`format_failures`), not from a new column.
- **Memory per-purpose dispatcher (R12).** Corporate memory resolves each
  purpose once per run through a small dispatcher that reads the call's
  purpose, used only when the switch is on and a `corporate_memory/*` route or
  cascade exists; a match takes over with no fallback, otherwise memory builds
  as before.
- **Guardrails second opinion (R14).** It runs one tier above the model the
  first review used, on the effective ladder, and is never routed; a route
  for `store_guardrails/llm_review_second_opinion` is refused on save. Slice 4
  kept it that way, fallbacks included (F7 below).
- **Approver pin (R11).** A workflow approver's own model is passed as the
  agent pin, so no route overrides it; an approver without one follows the
  default chain.
- **Vocabulary:** `home` and `voice_summary` were added to `WORKLOADS`, keeping
  the existing ledger labels.

## Built in slice 4 (2026-11-04)

Plan: [`2026-11-04-llm-model-routing-slice-4.md`](../plans/2026-11-04-llm-model-routing-slice-4.md),
rulings F1–F8, agreed with Adam Výborný before the build.

- **Fallbacks are a map, `ai.fallbacks`** (F1), keyed like `ai.routes`, whose
  value is a comma-separated list of tiers or model ids tried in order. They
  need a route under the same key.
- **A failed call is the only trigger** (F2): `LLMUpstreamError`,
  `LLMModelNotFoundError`, `LLMRateLimitError`, `LLMQuotaExhaustedError`. The
  budget trigger was not built: no routed call reads a per-workload budget,
  and the one workload budget, the memory checks' daily cap, stops spending
  on purpose.
- **Per call** (F4). A fallback answers the failed call only, and the next
  call starts on the route's model; after `LLMModelNotFoundError` or
  `LLMQuotaExhaustedError`, once a fallback has answered, the rest of that
  extractor's unit of work skips the route's model. Fallbacks wrap the
  route's model and its cascade (F5), and apply only to `route:<key>`
  decisions on call sites that build through `create_routed_extractor` (F3).
- **The ledger labels hops** (F6): `llm_calls.route_hop` is `cascade` or
  `fallback` (span attribute `agnes.route_hop`), so the routes view counts
  `fallbacks` exactly and keeps `escalations` right when a fallback model is
  also the cascade model.
- **The second opinion stays derived** (F7): its key is refused under
  `ai.fallbacks` too.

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
one without editing several unrelated keys. `resolve_model_tier` accepts
only `claude-*` ids, and its `haiku`/`sonnet`/`opus` tiers still point at
4.x models.

The parts needed to fix this already exist:

- `LlmCallContext.workload` is a closed vocabulary (`WORKLOADS` in
  `src/observability/llm_context.py`), and `purpose` names the step. Every
  `llm_calls` ledger row carries both, priced at write time.
- With the runtime switch on, `ModelSpec` can serve any provider/model pair,
  and Vertex serves Gemini as well as Claude by model id.
- The broker already holds an agent to its pinned model.

## Production numbers and the POC

From Adam's analysis: the `llm_calls` ledger on agnes.keboola.systems
(windows ending 2026-10-27, cost as recorded at call time), and a POC on
2026-10-29 with 48 agent tasks over a synthetic DuckDB shop, 1,248 agent
runs and $17.86 in total.

| Finding | Consequence here |
|---|---|
| **Single-shot calls were 57% of 30-day spend.** Over 30 days the total was $2,494. Two purposes on Sonnet 5 without caching cost $1,419: `contradiction` (corporate memory, 6,937 calls) and `detector` (verification, 2,672 calls). The same tokens on Haiku 5.5 would cost about $47. Output was 56–67% of their cost. | Both purposes are gone. The code that made those calls (the legacy memory collector and the transcript verification detector) was deleted on main on 2026-10-09 in `4ae99ab478`, which is why the analysis sees zero calls in the last 7 days. That saving is already banked. What stays is the lesson: a single-shot batch on a standard model without caching can outspend everything else, so purpose matching is in v1 (ruling 3 is settled). In steady state, though, single-shot work is small: corporate memory and session analysis were 16% of the last 7 days ($38 of $234). |
| **The call site already knows the task,** and a structured verdict can be checked without an LLM judge. | Single-shot routes are static per purpose. They get a *cascade*: the light tier first, the next tier up when the result fails a mechanical check. Before a purpose moves to the light tier, a shadow comparison measures agreement with today's model on a sample. |
| **Today's `haiku` tier does almost nothing:** Haiku 4.5 cost $0.67 in 30 days. | Refreshing `MODEL_TIERS` (slice 0) is hygiene, not a saving. The money is in Sonnet 5 and Opus 5.5. |
| **In steady state, chat and agent runs dominate:** of $234 over 7 days, chat was 45% and the agent API 39%, both on Opus 5.5. 56 agent profiles had spend; the top 8 together were 19%. | Chat stays unrouted. Agent runs need a general mechanism per profile, not hand-tuning (slice 3). |
| **POC: a router at run start is no-go.** With Haiku as judge and an a-priori policy, it sent 92% of decisions to a pricier model, for 2.6 points more success at 19 times Haiku's cost. Tuned on the outcomes, the best policy was "always Haiku". It added about 3 s and picked the same tier on repeat for only 77% of tasks. | No per-request router in this design (non-goal). Model choice per agent stays the pin, `agents.model`. |
| **POC: an advisor is no-go,** whether the worker calls it or harness triggers do. Haiku called its advisor 0 times in 144 runs; the harness triggers fired 6 times, never on a wrong run. Wrong answers are confident (about 0.85), not floundering. | No advisor tool. |
| **POC: a mandatory review of the result before the final answer is go.** Haiku 5.5 alone solved 97.4%; Haiku with an Opus 5.5 review 100%, with a Sonnet 5.5 review 99.3%. Opus flagged 18 of 18 wrong answers, and all were fixed after a revise. A review costs about $0.03 (Opus) or $0.014 (Sonnet) per run whatever the run's length, so it pays on longer runs. For an eight-call production-sized run, Haiku with a review comes out an estimated 4–8 times cheaper than Opus. That is modelled, not measured. | Slice 3 is a mandatory end-of-run review for agent runs on the tools runtime, with a shadow comparison on real read-only runs first. |
| **Within an agent run, 81% of the cost is cache writes,** mostly new tool results (about 10.5k tokens written and 29.5k read per call). Single-shot calls cache nothing, even at 17k input tokens. | The cache rule below. Two savings need no routing and are separate work, not slices of this design: caching the shared prefix of single-shot batches, and making tool results smaller. |
| **List price is not the cost of a run.** Without caching the same agent runs would cost about 2.6 times more, so a model with a lower list price but poor caching can come out dearer. Cheap models differ by 1–2 times in price; the light and standard tiers differ by 20 times. | The cost preview uses each workload's real cache mix and the target model's cache rates, not list prices (slice 2). The cost lever is the tier. Named providers are for residency, capability and on-prem, not for saving money. |
| **1,111 ledger calls had no tokens:** 579 on `claude-haiku-5.5` (likely a typo) and 532 on `claude-sonnet-4-5@20250929`. The cost view ignores `status` and `error_type`, so failed calls look free (#5760, open). | Routes are validated when saved (an unknown model id is refused), and outcomes next to cost (#5760) are a prerequisite for measuring routes (slice 2). |
| **A model not in the price table is priced as Opus 5** ($5 / $25), so a router would never pick it and budgets stop early. A SaaS-only model is a new subprocessor for customer data. | Admin-set prices for routed models (slice 2). A route to a provider the instance does not already use needs explicit acknowledgement (slice 2). |

The POC's limits, as Adam states them: the tasks are synthetic, over one
database with three tools, and Haiku 5.5 failed on only 2 of 48 baseline
tasks, so there were few failures to measure the router and advisor on.
The run records are in the POC branch linked above, and the analysis reruns
from them without API calls.

## Prior art: token-arbitrage

`keboola/token-arbitrage` (private, July–August 2026) is a thin dispatcher.
It accepts requests on an Anthropic-compatible `POST /v1/messages`, routes
them by YAML policy through LiteLLM to Anthropic, Vertex, Bedrock, OpenAI or
Hugging Face, and records every request in a Postgres cost ledger with an
admin console and OTLP traces. Its *cost-aware* mode works like this: a
classifier puts each request into a fast, standard or frontier tier, and a
mechanical quality check (refusal text, empty output, illegal tool calls)
escalates a weak cheap answer one tier up.

It ran inside Agnes as an opt-in for **chat completions only**.
Agnes 0.74.108 added `LLM_DISPATCHER_URL` to the chat broker, and
Agnes 0.74.112 let the `customer-instance` module deploy the dispatcher
(`dispatcher_enabled`). It has since been retired from every Keboola VM.
App 0.91.0 runs Claude on Vertex natively at the broker, and boot refuses
`chat.llm.provider: vertex` together with `LLM_DISPATCHER_URL`
(`app/main.py`). The broker code path, the env-template entry and the
Terraform arguments are still there, unused.

What it measured (`FINDINGS.md`, the README's *Limitations*, and
`docs/research/2026-07-30-self-learning-agent-router.md` in that repo), and
what this design takes from it:

| Finding | Consequence here |
|---|---|
| **Switching models loses the prompt cache;** route at task boundaries, not per turn. | The cache rule below. |
| **Per-request classification saved about 10%** on a four-prompt test. With two tiers nothing routed, because any `tools` array counted as frontier. | Together with Adam's POC: no per-request router. |
| **The quality check needs the whole answer first,** so a cheap tier cannot stream. | The cascade applies to single-shot calls, which do not stream. Chat is not routed. |
| **A translating proxy dropped image, document and thinking blocks** without an error. | Routes go only through native providers (the Anthropic SDK or the in-process runtime). A workload that sends images or documents refuses a model that cannot take them. |
| **Matching on model strings was brittle,** and LiteLLM had no prices for dated Vertex ids. | Routes match on `workload` and `purpose`, never on model strings. Ids compare canonically, and pricing stays in `src/llm_pricing.py`. |
| **A smaller context window fails long requests.** The dispatcher warned when a policy rewrote a 1M-token request to a model with a smaller window (Haiku's 200k): a client plans its context against the model it asked for, so a long session eventually fails outright. | Saving a route warns when the target's window is smaller than the largest input that workload sent in the last 30 days (see *Configuration*). |
| **An escalation pays twice:** the cheap attempt and the frontier retry are both billed. | The routes view shows each purpose's cost with escalations included, against the cost on the cascade model alone (see *Cascade*). |
| **The routing decision went on a parent span** built from the ledger row. | `agnes.llm.route_source` comes from the same `RouteDecision` that picks the model. |
| **It kept a second ledger, console and config store,** configured through environment variables. | None of that is rebuilt; rule 5 rules out the environment variables. |

## Goal

**One function decides the model for each server-side LLM call.** Its input
is the label the call already carries (workload and purpose). It reads its
rules from `instance.yaml`, so an admin can change a route without a
restart, and it can explain every answer it gives. Single-shot calls can
start on a cheaper tier and escalate on a failed check.

## Non-goals

- Routing chat turns. The first message often does not reveal the intent,
  and switching models between turns throws away the cache. Chat keeps
  `chat.llm.model`. Whether the chat broker gets a supported routed upstream
  is open ruling 5.
- A router that picks a model for each request or run from its content.
  Adam's POC and token-arbitrage both measured it as not paying. Reconsider
  only once outcome data shows tasks where the cheap model fails and the
  request reveals it.
- An advisor tool for agent runs (POC: no-go).
- An external gateway. OpenRouter or LiteLLM can still be the `ai:` provider,
  and the router then picks model ids that the gateway serves.
- Routing per user or per group.

## Design

### Terms

- **Model Tier**: a named slot (`light`, `standard`, `heavy`) that an
  instance fills with one model. Call sites and routes name a tier, so a
  model upgrade is one edit.
- **Model Route**: a rule that sends one kind of LLM work (a workload,
  optionally narrowed to a purpose) to a tier or a model.

Both go into `GLOSSARY.md` under a new *LLM* heading, with *Avoid: model
policy, model mapping, tier policy*.

### Configuration (`instance.yaml`, read live)

```yaml
ai:
  provider: vertex
  model: claude-haiku-5-5          # the default route, as today
  tiers:                           # defaults come from MODEL_TIERS
    light: claude-haiku-5-5
    standard: claude-sonnet-5-5
    heavy: claude-opus-5-5
  routes:
    - workload: session_analysis
      purpose: session_facets
      tier: light
      cascade: standard            # rerun on standard when the check fails
    - workload: corporate_memory
      purpose: memory_check_draft
      tier: light
      cascade: standard
    - workload: builder
      tier: standard
    - workload: knowledge
      model: gemini-2.5-flash      # a concrete id; served by the same Vertex provider
```

- `ai.tiers` replaces the Claude-only `MODEL_TIERS` as the place a tier
  resolves. The old names `haiku`, `sonnet` and `opus` stay accepted as
  aliases of `light`, `standard` and `heavy`, so `guardrails.review_model:
  haiku` keeps working.
- `workload` must be in `WORKLOADS`. Saving an unknown workload is refused.
- `purpose` is optional and free text. Server config warns when the ledger
  has seen no call with that purpose in the last 30 days, because a typo
  would otherwise do nothing, silently.
- A route names a `tier` or a concrete `model`, not both. A concrete id must
  be one the provider serves; saving refuses an id the provider does not
  list (the ledger's 579 zero-token calls on `claude-haiku-5.5`). A
  non-Claude id is refused while `inprocess_llm_runtime` is off.
- In v1 a tier or route names a model the instance's `ai:` provider serves.
  This already covers Claude and Gemini on Vertex, and any model behind an
  OpenAI-compatible gateway. Slice 2 adds named providers.
- A route is checked against what its workload needs. The `ocr` and
  `vision` workloads, and any call site that sends image or document blocks,
  refuse a model their provider cannot serve images to. Calls that use the
  Anthropic SDK directly (see *Call sites*) refuse a non-Claude model.
- Saving a route warns when the target model's context window is smaller
  than the largest input its workload (and purpose) sent in the last 30 days
  of `llm_calls`. The warning names both numbers, so an admin sees a builder
  conversation that would outgrow Haiku before it fails.

### Resolution order

`resolve_route(workload, purpose=None, agent=None) -> RouteDecision`, in
`connectors/llm/routing.py`:

1. **Agent pin.** If the call is made *by* an agent with `agents.model`,
   the pin wins. The router never overrides a pin, so the broker's check and
   the router cannot disagree. The pin covers only the agent's own calls:
   its executor loop, and a workflow approver agent's own judgement, which
   is that approver's call. A call made *about* an agent's run, such as the
   end-of-run review (slice 3), does not pass the agent. It resolves through
   its own workload and purpose, so a reviewer on a stronger tier is never
   pulled down to the pinned executor's model.
2. **The `ai.routes` entry that matches most closely.** A rule with both
   workload and purpose beats a rule with only the workload.
3. **The feature's legacy key** (`session_analysis.model`, etc.), when it is
   set. This keeps every instance that has those keys working exactly as
   today. "Legacy" means whatever the call site resolves today, including a
   fallback of its own. Corporate memory is the one such case: with
   `corporate_memory_v2.model` blank, `build_memory_extractor` defaults to
   Haiku 5.5 and switches once to `session_analysis.model` (else `ai.model`)
   when the provider answers 404 or 403. That logic stays in
   `src/corporate_memory/llm_client.py`. The resolver only decides whether
   a pin or an explicit route takes over (source `agent_pin` or `route:…`).
   When one does, the call runs on that model with no fallback, as a set
   `corporate_memory_v2.model` does today. Otherwise the call site builds
   exactly as it does today, fallback included.
4. **The call site's default tier,** when it declares one (see *Call
   sites*).
5. **`ai.model`.**
6. **`DEFAULT_MODEL`.**

`RouteDecision` holds the resolved model id, the cascade model if any, and
its `source`: `agent_pin`, `route:<index>`, `legacy:<key>`,
`default_tier:<tier>`, `ai.model` or `default`. The source goes onto the LLM span as `agnes.llm.route_source`,
so "why did this call use Opus" is answered from the trace.

### Cascade (single-shot calls)

A route with `cascade:` runs each call on its tier first. When the result
fails a mechanical check, the call runs once more on the cascade model.
The checks are the ones the extractor already raises: `LLMFormatError`
(schema), `LLMTruncatedError` and `LLMRefusalError`. There is one hop, and
the cascade result is not checked again.

The cascade wraps two whole extractors, one per model; it is not a branch
inside one extractor's attempt loop. The order is:

1. The primary's `extract_json` runs with all its own mechanics: its
   retries, a truncated answer retried with a doubled token budget, and the
   output-mode fallbacks on the runtime.
2. Only an error that survives those triggers the cascade.
3. The secondary then runs its own `extract_json` with the same mechanics.

The caller's `timeout_s` is one budget for the whole call. The secondary
gets only the time the primary left, and with none left the call raises
`LLMTimeoutError` without contacting the secondary. `max_attempts` and
`before_attempt` apply to each model's run as they do today. Because it
composes extractors, the cascade works with every provider's extractor and
does not need the runtime switch.

A cascade catches a malformed answer, not a wrong one. So before a purpose
moves to `light`, a shadow run compares its verdicts on a sample with
today's model. A structured verdict can be compared directly, without an
LLM judge.

An escalated call is billed twice: the failed light attempt and the rerun
are both ledger rows, and the failed attempt's tokens are recorded as the
runtime already does for a billed failure. So the routes view shows, per
purpose, the escalation rate and the cost per call with escalations
included, next to what the same calls would cost on the cascade model
alone. A purpose whose cascade costs more than staying on `standard` goes
back to `standard`. A failed single-shot attempt leaves no cache worth
keeping, so a cascade does not break the cache rule.

### Cache rule

A route is resolved **once per unit of work** and held until that unit ends.
A unit of work is a worker job (a session-facets batch, a corporate-memory
pass, a digest run), one builder or editor-assistant conversation, one agent
run or one personal-agent wake. Each of these sends the same system prompt
and tool definitions many times. Switching models partway through pays that
prefix cold again, and 81% of an agent run's cost is already cache writes.
A config change applies from the next unit of work. Server config says so
next to the routes table, so an admin does not expect a running job to
switch. Between runs of a scheduled agent the cache has usually expired
anyway (a 5-minute TTL, at most an hour), so a different model for the next
run costs nothing.

### Call sites

The factory gets one entry point, used in place of every overlay helper:

```python
create_routed_extractor(workload, *, purpose=None, default_tier=None, agent=None)
```

A call site names its work (workload and purpose) and may name a default
tier. Adam's analysis has call sites declare a tier in place of a model;
here the tier is only the default, and a route can override it, so an admin
retargets a task without a code change. In slice 1 only the call sites that
hard-code a model today declare a default tier, the one matching that model
(auto-titles: `light`). Every other call site declares none and keeps
resolving through its legacy key or `ai.model`, so turning the switch on
changes nothing.

It resolves the route once, overlays the model on the `ai:` block (or on
the env fallback chain), carries the cascade model, and pushes
`llm_context(workload=..., purpose=...)` around the extractor's calls. The
value that picks the route and the value the ledger records are then one
value and cannot drift. That matters, because four modules build an
extractor without labelling the workload themselves, relying on a caller to
label it (or on no label at all): `src/workflows/approvals.py`,
`src/corporate_memory/llm_client.py`, `services/session_processors/facets.py`
and `cli/commands/admin_autodoc.py`.

Some calls use the Anthropic SDK directly: auto-titles, fact extraction
(Batches API), OCR, image transcription, anonymization and avatars. They
call `resolve_route` for the model id only, accept only Claude routes and
get no cascade. A non-Claude route for their workload is refused when it is
saved, with a message that names the workload.

### Agent runs

The pin (`agents.model`) stays the per-profile model choice; this design
adds no router for agents. Slice 3 adds a **mandatory result review** for
agent runs on the tools runtime (#5666):

- The executor runs on the agent's pinned model.
- Before the final answer, a reviewer on a stronger tier (`standard` or
  `heavy`, built through `ModelSpec`) checks the result and may send it back
  for one revise. The review resolves under its own workload and purpose
  without the agent's pin (see *Resolution order*, step 1).
- There are at most two reviews per run. The verdict and the reviewer's
  tokens are recorded in `llm_calls` under their own purpose.

The reviewer is a separate call with its own prefix, so the executor's loop
keeps its cache. This also lets a pin name a non-Claude model for agents
that need no sandbox. Today such a run ends with `model_unavailable`; the
broker's allowlist check stays the guard for sandboxed runs.

What the POC leaves for slice 3's design (Adam's, per ruling 6):

- **What the reviewer sees.** 18 correct answers got a needless revise,
  mostly because the summary handed to the reviewer shortened long tool
  results. The review has to see the tool results the answer depends on in
  full, or work from a summary designed not to cut them.
- **Latency.** The review took a run from 12.1 s to 17.1 s (Sonnet reviewer)
  or 19.2 s (Opus reviewer). That matters for interactive agent-API callers,
  so the review needs a per-profile setting, not one instance-wide default.
- **Where it pays.** A review costs about the same per run however long the
  run is. In the POC's short runs, Sonnet 5.5 alone cost as much as Haiku
  with a Sonnet review, solved everything and was fastest. The shadow
  comparison should find the run length where the review starts paying,
  not assume it.
- **Two measured dead ends and one gap.** Reviewing only the runs a router
  marks hard was no-go: the router marked three quarters of runs hard and
  added 3 s. Reviewing the plan at the start of a run was not tested.

**Model choice per profile from run history.** For scheduled and triggered
agents and personal-agent wakes the request is nearly the same every run,
so a router per run would only add noise. The model is chosen per profile
from that profile's history instead: the routes view lists each profile's
runs, cost and outcome by model, and an admin can schedule an occasional
shadow run on another tier. The pin stays the switch that applies a choice,
and nothing changes a pin automatically. This needs slice 2's outcomes and
slice 3's review verdicts first, and no one owns it yet.

### Surfaces (rule 8, rule 10)

- `GET /api/admin/llm/routes`, gated by `require_admin`, read-only: one row
  per workload and configured purpose with the effective model, its source,
  the cascade model, and the last 30 days of calls, cost, escalation rate
  and cost with escalations included, from `llm_calls`.
- `agnes admin llm routes`, the same data.
- `/admin/server-config` → *AI*: the same table, with tiers and routes
  edited through the existing config apply path. Since `config apply`
  replaces whole sections, the editor sends the full `ai` section.
- MCP: a read tool only if the tool-parity test asks for one; to be decided
  at build time.

### Rollout switch (rule 19)

`llm_model_routing` (the name Adam's analysis proposes, so there is one
switch for both), `purpose="rollout"`, `default=False`. The `issue` field
is filled in once the issue is filed. While the switch is off, `ai.tiers`
and `ai.routes` are ignored: a call site's default tier resolves through
`MODEL_TIERS`, and every other call resolves through its legacy key,
`ai.model` or the default, as today. Turning the switch on with no routes
configured changes nothing.

### On-prem parity (rule 1)

No new dependency and no cloud service. Tiers and routes name model ids that
the instance's own provider serves, so an on-prem instance on vLLM or
LiteLLM routes between its own models the same way. With one configured
model, every tier resolves to it and routing is a no-op.

## Slices

0. **Refresh `MODEL_TIERS`** to the 5.x family. This is hygiene: by the
   ledger it saves almost nothing, because Haiku 4.5 cost $0.67 in 30 days.
   It needs a changelog fragment, because it changes what
   `guardrails.review_model: haiku` means.
1. **Router, tiers and cascade for single-shot calls.**
   - Add `ai.tiers`, `ai.routes`, `resolve_route` and
     `create_routed_extractor`, behind `llm_model_routing`, plus the read
     surfaces.
   - Move every call site over and delete the five overlay helpers.
   - The first routes go to the live single-shot purposes with the most
     spend: `session_facets` and the corporate-memory check purposes
     (`memory_check_draft`, `memory_check_grade`). Each moves only after a shadow
     comparison of the light tier's verdicts against today's model on a
     sample.
   - The analysis's first targets, `contradiction` and `detector`, no longer
     exist (see *Production numbers*). Slice 1 is therefore mostly about
     having one place to decide models before the next large batch appears,
     not about a large immediate saving. The larger lever in steady state is
     agent runs (slice 3).
2. **Outcomes, prices and providers.**
   - Show failed calls as failures in the cost views (#5760), and add the
     escalation rate and cost per purpose (see *Cascade*).
   - Admin-set prices for routed models the price table does not know, so
     an unknown model is not priced as Opus.
   - Named providers (`ai.providers.<name>`, each with its key as a vault
     row) and a `provider:` field on a tier or route. A provider the
     instance does not already use is a new subprocessor for customer data,
     so saving it needs explicit acknowledgement. An `openai_compat`
     provider's host must also be in `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`,
     which the deployment sets. Adding one is therefore an operator step as
     well as a config edit, and server config says so when the host is
     missing. Named providers are for residency, capability and on-prem;
     the price gap between cheap providers is 1–2 times, so they are not the
     cost lever.
   - A preview of what a route change would cost, labelled an estimate. It
     prices the last 30 days of that workload's tokens, with their real mix
     of uncached input, cache writes, cache reads and output, at the new
     model's rates for each kind. It flags a target whose provider does not
     cache prompts, since that can make a cheaper list price cost more.
3. **Mandatory result review for agent runs** (Adam's, per ruling 6). First a shadow comparison on
   real read-only agent runs: Haiku 5.5 with a review against today's
   Opus 5.5, and against Sonnet 5.5 without a review. Then the review in the
   tools runtime, as described under *Agent runs*, including non-Claude pins
   for agents that need no sandbox.
4. **Fallback.** `fallback: [model, ...]` on a route, used after a failed
   call: `LLMUpstreamError`, `LLMModelNotFoundError`, `LLMRateLimitError` or
   `LLMQuotaExhaustedError`, or when a workload's budget is used up. Used
   only at a task boundary or after a failed call, never within a
   conversation.

## Open rulings

1. **Legacy key versus route.** Slice 1 built "an explicit route beats a
   legacy key". Above, an explicit `ai.routes` entry beats a
   feature's own key. The alternative: the feature key wins, and routes
   only fill gaps. That is safer for instances with tuned keys, but leaves
   two places to look.
2. **Should legacy keys be deprecated?** One option: server config shows
   each one as a route, and a later release folds them into `ai.routes`.
   The other: keep both indefinitely.
3. **Purpose in v1** — settled by the production numbers: yes.
4. **Per-agent routes.** Should an agent override routes for the
   server-side calls it triggers (for example, the approval step that judges
   it), or does only its own pin count?
5. **The dormant `LLM_DISPATCHER_URL` broker path.** It is unused on every
   Keboola VM and cannot be combined with Vertex. It is also configured
   through an environment variable, which rule 5 now rules out. But
   `docs/on-prem-deployment.md` names it as the only way to point on-prem
   chat at an endpoint the customer owns. The options:
   - **(a) Remove it.** Delete the broker branch, the boot check, the
     `.env.template` entry and the `customer-instance` `dispatcher_*`
     arguments, and correct the on-prem doc. On-prem chat then has no way
     to reach an endpoint the customer owns.
   - **(b) Replace it with a supported chat upstream.** Add
     `chat.llm.provider: gateway`, with a `base_url` in `instance.yaml`
     checked against the existing base-URL allowlist, and its key as a vault
     row. It serves every Messages subpath, `count_tokens` included, and is
     refused next to Vertex as today. The env var stays for one release
     with a startup warning, then goes away, as do the Terraform arguments.
   - **(c) Keep it as is.**

   **Recommendation: (b).** It keeps the one on-prem capability the path
   provides, without bringing back per-turn routing, and stops Agnes
   carrying an unsupported proof of concept inside its broker. (a) is the
   fallback if no on-prem install depends on the path, which needs checking
   with the operators of each on-prem install first.
6. **One plan, one owner** — settled 2026-10-29 with Adam on this PR.
   This spec owns the analysis's steps 1–2: tiers, routes, the cascade,
   prices and outcomes, including #5760 (slices 0–2 and 4 here). Adam owns
   step 3, the mandatory end-of-run review (slice 3 here), building from the
   POC branch. Slice 3 stays in this spec only to record how the review fits
   the resolver and the ledger.
