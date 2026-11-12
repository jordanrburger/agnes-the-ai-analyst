# Native agent runtime without Kai

> **Decision update (2026-10-16).** Kai is **not** removed. The native runtime
> ships as the existing opt-in `chat.provider: docker` with the default left at
> `kai-agent`, every native code path gated on the provider shape, and existing
> conversations handed over across a provider switch in both directions. Where
> this document says "remove Kai" or describes a retired-runtime refusal, the
> plan in `docs/superpowers/plans/2026-10-16-native-chat-runtime-opt-in.md`
> supersedes it; the architecture of the native runtime itself stands.

## Intent and acceptance

Remove the Kai engine from Agnes completely, compare current OpenAI Agents SDK
and Claude Agent SDK with executable probes, implement the resulting native
runtime in an isolated worktree, verify the actual UI, and leave a local Chrome
tab available for manual use. The requested improvement is at least 50% in
features, speed and stability. This is an acceptance target, not an established
result. A missing baseline, a zero baseline failure rate, a synthetic model, or
an unavailable credential must never be presented as evidence of that target.

The reference commit is `376c1c36b85dc500cf3de7ddfb813bb71c9eb7dc`.
All implementation stays on `renatmagadiev/agnes-without-kai`. No production
deployment, publishing, shared infrastructure changes or account changes.
The user authorized autonomous local implementation and verification.

## Selected architecture and alternatives

Use Agnes's existing Docker sandbox provider, apps-runner and stdin/stdout
runner protocol. The container is the execution boundary; SDK code runs inside
it. Keep Agnes's identity, broker tickets, model policy, budgets, usage ledger,
workspace filtering, durable chat records and browser event protocol outside
the model loop. The SDK owns the model/tool iteration and native session state.

Add `openai-agents` alongside `claude-code` at the existing harness registry.
The first comparison uses the same container/workspace, scoped tools and
approval gates. Do not introduce a second nested Docker sandbox just to use
OpenAI's SandboxAgent. Choose the default only after executable capability and
timing results. Claude's current implementation is the continuity candidate,
not a measured winner. SDK and bundled CLI versions must be recorded.

Compatibility and open-source ownership are separate decisions. OpenAI Agents
0.24.0 publishes its actual loop and sandbox capabilities under MIT, although
its inspected contribution policy limits pull requests to repository
collaborators. Claude Agent SDK 0.2.163 is an MIT wrapper around the proprietary
Claude Code 2.1.286 executable; it is not an entirely open agent runtime.
Pydantic AI and its Harness publish the loop and coding capabilities under MIT
and permit external contributions through maintainer review. They are a
credible third candidate, but no Agnes adapter or parity benchmark is present
in this change. Existing Claude plugin compatibility remains the reason for
retaining the default, rather than a claim about community ownership.

Sources: [OpenAI license](https://github.com/openai/openai-agents-python/blob/v0.24.0/LICENSE),
[OpenAI contribution policy](https://github.com/openai/openai-agents-python/blob/v0.24.0/CONTRIBUTING.md),
[Claude wrapper license](https://github.com/anthropics/claude-agent-sdk-python/blob/v0.2.163/LICENSE),
[Claude runtime license](https://github.com/anthropics/claude-code/blob/main/LICENSE.md),
[Pydantic Harness](https://pydantic.dev/docs/ai/harness/),
[Pydantic contribution policy](https://pydantic.dev/docs/ai/project/contributing/).

Replacing Kai with a new HTTP service would retain an unnecessary session and
failure boundary. Moving all model execution into the gateway would weaken the
existing sandbox boundary. Neither is the initial design. PydanticAI remains a
comparison candidate if it materially improves the two-SDK result; package
availability alone does not justify maintaining three production adapters.

## Preserved contracts

- Session identity, ownership, grants, caller row policies and agent scope.
- WebSocket `seq`, replay after reconnect, persisted client-message ACK and
  deduplication, turn-state transitions and evidence that stopping completed.
- Approval and question request IDs, fail-closed rejection, timeouts, delivery
  errors, unattended policy and no silent acceptance on disconnect.
- Chat, builder preview, agent profile conversations, CLI/API, Slack and voice
  share the same session and authorization rules.
- Native workspace files, uploads, artifact harvesting after completion,
  citations, filtered skills/plugins, corporate memory and data overview.
- Cancellation, follow-up, context compaction, continuation after restart,
  failed/uncertain external actions and concurrent session isolation.
- Model pinning, cumulative and per-run budgets, token/cache accounting,
  latency and cost ledger, content export policy and scoped MCP tools.
- Structured output, delegations and wallet calls must either work through the
  shared controls or fail explicitly; no silent provider-dependent omission.

The current native `tool_timeout_s` behavior is not automatically equal to
Kai's per-tool timeout. Verify and reconcile it as a separate contract.

## Kai removal boundary

Remove the live provider, file adapter, engine routes, host JWT configuration,
E2B key administration, gateway shim, engine service/database/migrator wiring,
upgrade resurrection and active operator/CLI/UI instructions. Extract the
shared foundation-MCP authorization/forwarding helpers before deleting the Kai
route module, because the native broker calls them today.

Released history, frozen migrations and references to Keboola's independent
`kai-memory` Metastore API are not runtime engine dependencies. Inventory them
explicitly; do not mechanically rename or break those external contracts.
An old `chat.provider: kai-agent` must produce an actionable migration result,
never a silent loss of chat or an implicit connection to the removed engine.

## OpenAI broker boundary

The sandbox talks to its loopback relay at `/openai/v1/responses`; the relay
uses the existing `main` broker ticket to reach
`/api/broker/openai/v1/responses`. The upstream is server-selected and fixed to
the official OpenAI API for this adapter, not a caller-provided proxy URL.
The sandbox gets a dummy SDK key, never the real upstream credential.

Resolve the OpenAI key from the system secret vault on each request. A
write-only admin surface must follow the existing secret endpoint conventions
with presence-only reads, audited mutations and CLI/API documentation coverage.
No new environment-variable configuration. Refuse unapproved tools/remote
resources and requests that escape the bound session. Run the same agent model
pin, spend and token checks before upstream execution. Streaming disconnects
must close the upstream and retain observed partial usage without inventing
completion success. SDK tracing cannot export content outside Agnes's policy.

## Measurement protocol

Record machine, commit, model, SDK/bundled CLI, auth method, container image,
workspace, concurrency, token limits and network conditions in raw JSON.
Use identical task inputs, fixtures, budgets and cold/warm definitions.
Alternate candidate order to reduce cache/time-of-day bias. Do not time two
heavy suites concurrently on this host. No timing assertions in unit tests.

Measure independently:

1. Cold session-ready and first visible token; warm follow-up first token;
   completion time for a small answer, a scoped data query, a file artifact
   and a multi-tool task. Report samples, median and p95, plus model tokens
   and cost. Separate host/SDK overhead from upstream model latency.
2. Browser chat load/open/new/first-token journeys and long tasks. Existing
   streaming renderer improvements on the reference commit earn no credit.
3. Repeated disconnect/reconnect, cancellation, process restart, rate-limit,
   upstream interruption and concurrent-session trials. Report attempts,
   successes, errors, lost/duplicate actions and recovery time. A failure-rate
   reduction requires a nonzero observed baseline and uncertainty disclosure.
4. A named capability matrix covering every preserved contract and each new
   capability. Feature-count improvement is reported only with its complete
   predefined denominator, baseline results and evidence. Do not substitute
   adapter count or promises for working features, or present a selected
   subset as 50% more functionality across Agnes.

Deterministic fake upstreams may verify protocol, fault handling and overhead;
they are labelled synthetic and cannot establish live model quality or speed.
If a live Kai reference cannot be run, keep that comparison unavailable and
continue local implementation. The 50% criterion remains unproven.

## Local operation and evidence

Use a private Postgres database, unique container/network names, loopback-only
published ports and a private data directory. Do not run the existing E2E
teardown against its shared fixed network names. Never reuse unrelated running
containers or copy production secrets/data into fixtures. Existing authorized
local provider authentication may be used through its supported interface;
never extract subscription tokens into a product credential.

Keep a baseline copy before editing. Run the smoke lane, targeted relevant
contracts, frontend checks and real browser journeys. Store raw experiment
results separately from human-readable conclusions. Final verification includes
an actual live question through the selected SDK, files, approvals, stop,
reconnect and builder preview, with visible failures reported. Open the working
local application in Chrome and leave the required local processes running.

## Verified Vertex option (2026-10-15)

The user's available Google ADC credentials can authenticate the OpenAI-compatible
Chat Completions endpoint. A real `openai/gpt-oss-120b-maas` request succeeded;
subsequent multi-step SDK probes were throttled with HTTP 429. This proves
credential readiness, not an end-to-end agent task or a performance gain.
Initial Claude Vertex probes returned 404. Subsequent verification identified
the supported EU route, and Claude Opus 5.5 now completes real SDK/tool tasks
through server ADC. OpenAI Agents SDK separately completes the same task shapes
with Gemini 3.8 Flash through Vertex. Different models remain different product
configurations, not a controlled SDK comparison.

An explicit `chat.llm.api: chat_completions` adapter is therefore included for
`chat.harness: openai-agents`, with `chat.llm.provider: vertex` and live
`chat.llm.vertex.project_id`, `region`, and `model`. The server resolves ADC;
the sandbox sees only its dummy key and loopback relay. The broker selects the
Google endpoint from validated server configuration. Direct OpenAI Responses
remains a separate mode backed by the write-only vault secret.

Chat Completions does not support the SDK's Responses compaction or opaque
Responses continuation items. Native patch editing uses an explicit function
adapter. Incompatible history fails before a model call; switching that history
to Chat Completions requires a new conversation. Image support depends on the
model; the tested gpt-oss endpoint is text-only. No automatic fallback changes
the configured provider or API. Arbitrary Claude plugin hooks and subagent
manifests have not been shown equivalent under the OpenAI harness.

`OPENAI_BASE_URL` and its dummy SDK key are computed by the in-sandbox relay,
not operator settings or a new secret channel. User settings stay in the live
instance overlay and upstream credentials stay in the server vault/ADC.

The OpenAI broker forwards the provider's JSON or SSE payload without converting
it into an Agnes response model. Its two paths join the existing untyped broker
response inventory for that explicit transport reason; the public admin key
surface has a typed presence response and write-only secret input.

The deployment helper's retired-overlay refusal is verified by a manual POSIX
shell probe recording exit status, stderr and empty stdout. Its evidence is
retained outside the repository; no new frozen subprocess allowance is added.
Obsolete Kai test allowances are removed.
Cancellation regression tests use owned-process disappearance with deadlines
instead of unconditional post-cancel sleeps.
