# Monitored indicators — runtime and authority

Status: implementation notes for TEAG-1989. Product behavior was confirmed on 15 November 2026. The runtime now uses the existing native agent engine with a dedicated monitoring toolset; live acceptance evidence is recorded separately on the ticket.

Baseline: `df32361425213cec9f650003eb1c2f2efa2f7f13`.

## Required outcome

An indicator's value comes from a metric, a number already published by a report or artifact, or an existing platform usage number pinned on Home. A real agent evaluates that value in context, using its selected profile and the normal model policy and budget enforcement. A daily schedule is the default; a person can run an evaluation immediately. Home and MCP read the same persisted assessment, rather than asking different agents to reassess on every read.

A shared set has one assessment for its audience. Every fact supplied to that evaluation must be readable by the entire target audience. Personal monitoring can use its owner's personal context. A successful run can find a business problem; a failed run cannot mean the business is healthy.

## Existing seams and their limits

| Existing mechanism | Reuse | Limit that the implementation must preserve |
|---|---|---|
| `app/api/agent_schedules.py::_enqueue_schedule_job` | Schedule cadence, durable job admission, structured response directive, one job per active run | The current payload runs as the agent owner and ensures the owner's conversation. It is not an audience-scoped execution path. |
| `app/auth/session_principal.py::PRINCIPAL_TYPES` and `app/auth/access.py::can_access_session` | A restricted subject with a live resource intersection, no admin bypass | A new principal needs explicit identity resolution and a sweep of all identity consumers; adding it to the tuple alone is insufficient. |
| `src/chat_channels/rules.py::merge_intersection` | Agent scope intersected with every member's reach | A channel has its own membership, lifecycle and effects. Do not create a fake channel or borrow a `ChannelPrincipal` for monitoring. |
| `app/chat/channel_turns.py` and `app/chat/workdir.py::prepare_ephemeral_session_dir` | Fresh workspace without personal symlinks, notes or personal overrides; restricted read tools | A real monitoring mode must establish its own authority and delivery destination rather than post into a team channel. |
| `src/access_policy.py::_resolve_identity` | Fail-closed policy resolution | Multi-person `SessionPrincipal` is explicitly refused for per-user policies. A shared run must not bind an owner's email or pick an arbitrary audience member. |
| `src/artifacts/live_data.py::LiveDataService.snapshot` | Stored shared numbers, freshness, verification and live entitlement checks | Viewer numbers belong to one person; there is no shared fallback. A shared snapshot uses its approved technical identity and existing publication audience gates. |
| `src/voice/instructions.py::resolve_agent_instructions` | Profile instructions and immutable artifact binding | Today it reads an instruction artifact as its owner. Shared evaluation must first establish that the instruction source is available to the whole audience. |
| `app/chat/agent_run_close.py`, `src/agent_runs.py` | Structured outcome validation, normal cost accounting and terminal-run handling | `run_report=findings` is agent judgment, not metric verification. Operational `needs_attention` is not the lifecycle of a continuing business concern. |
| `src/sharepoint_access/manifest.py`, `turn_marks.py` | Source dependency recording and checking derived content against every reader | Capture every consulted source, not merely the sources the model chooses to cite. Unknown provenance cannot publish a shared result. |

The coordinator reproduced the existing multi-person policy refusal with `tests/test_access_policy_resolver.py::TestSessionPrincipalUnresolvable`: one test passed on this baseline. This evidence proves the existing refusal, not the proposed monitoring runtime.

## One explicit monitoring identity

`MonitoringPrincipal` in `app/auth/session_principal.py` carries the evaluation/set IDs, fenced attempt token, active human audience IDs, selected agent ID, live resource intersection and an optional personal policy identity. It sets `internal_tables_reachable=False`. A shared principal has no personal policy identity. The accounting actor stays on the native agent turn for billing and never becomes the query principal.

No network credential is minted for an evaluation. The native toolset exposes only its admitted immutable observations and audience-approved context; it cannot reach the generic MCP/API transport, network, browser or filesystem. Before each model request and each local tool read, the engine revalidates the current job lease, configuration and complete authority proof. Source queries receive the restricted principal directly.

For a shared set, the resolver:

1. Loads the active set and evaluation, proves the attempt is running, the feature is enabled and the configuration revision is unchanged.
2. Expands the set's audience groups into the union of their current active human members, filtering service and system accounts. The set owner must be a current human member; otherwise `monitoring_owner_not_in_audience` refuses configuration and execution and invalidates stored results. Evaluate for all target members, including those who have not subscribed. Empty or unresolvable membership is unavailable, never the owner's audience.
3. Validates that the selected agent is active and usable by the set's current audience, including the source of any artifact-bound instructions.
4. Computes the intersection of the selected profile's live authority, the explicitly configured monitoring context and every audience member's current explicit reach, including the owner. No admin or creator shortcut applies. A third-party grant to the agent cannot extend the set owner's personal reach.
5. Checks the attempt's configuration, audience, instruction and policy proof. A mismatch cancels this attempt before its next read. It cannot continue with a narrower new scope after private old tool output has already entered the model's context.

For a personal set, use the existing caller-scoped agent authority for its owner, still bounded by the configured context and selected profile. The monitoring run remains read-only; the owner is the only result reader unless a later explicit sharing operation starts a new shared evaluation.

The request that creates or edits monitoring is a separate control plane. A human credential retains the full workflow through chat, REST and MCP. An `AgentPrincipal` may reach a shared set only when its caller belongs to the audience and its resource intersection includes all configured sources. Personal sets are withheld from `AgentPrincipal` credentials, including sets containing only authored text: there is no existing per-set grant that could safely delegate that private context. Direct personal operations return `monitoring_personal_credential_required`; use a person's PAT or OAuth credential. The evaluation principal itself cannot create, edit, subscribe, acknowledge, snooze or run another evaluation.

## A dedicated read-only agent mode

`app/worker/kinds_monitoring.py` dispatches to `src/monitoring/runtime.py` using a fenced job claim. The evaluator runs the actual selected profile through `app/chat/tool_runtime_turn.py`: the existing multi-step native agent, its model policy, request/tool limits, monthly and per-run budgets, and usage accounting. It is not a structured-extraction substitute. The native engine's existing model availability restrictions remain explicit failures. Admission depends on the monitoring switch, Postgres and available native model dependencies; unrelated chat-runtime and foundation-MCP rollout switches are not prerequisites. Creating the managed default evaluator through the repository is an intentional monitoring admission path, independent of the ordinary agent API's chat-runtime gate.

Before the first model call, create a fresh private accounting session and a bounded in-memory evaluation bundle. No sandbox or workspace is mounted. The agent receives only:

- the audience-approved profile instructions and selected skills;
- immutable indicator configuration, explicitly authored shared context and the input observation references;
- the previous published assessment and continuing finding for this same indicator, after the same current authorization checks;
- the platform monitoring instructions and response schema.

It contains no personal workspace links, `CLAUDE.local.md`, owner standing instructions, private conversation history, personal notebooks, private agent memory or owner materialized corporate-memory rules. The default Agnes evaluator is a dedicated generic stored profile, not the owner's ordinary customized default. A changed private default is refused. Explicitly selected profiles and their bound instruction artifacts must be available to the whole audience. A selected profile's private memory is not implicitly shared by selecting that profile.

The native monitoring toolset contains `monitoring_observations` and `monitoring_context`. They expose values, evidence, the safe previous assessment and durable finding baseline, audience-readable marketplace skills, and bounded context retrieved from the explicitly selected artifact and collection references. Generic tools, admin, mutation, outbound messaging, raw network, external MCP connections, private conversation search, file mounts and delegation are absent by construction. Prompt instructions supplement this executable boundary.

Every allowed tool must either consume `MonitoringPrincipal` directly or execute through a reviewed audience-scoping adapter. A handler that extracts `owner_user_id` and calls a human-only path is not safe. Qualify API, MCP and CLI-in-sandbox requests against the same authority, including catalog/list/search and source-title projections, not only final SQL.

The normal runtime budget and timeout apply to the attempt. No network service, environment variable or cloud-specific scheduler is added. When a required model is unavailable, a budget is exhausted or authority cannot be resolved, store the typed attempt failure and retain the previous usable assessment only as explicitly old evidence.

## Source adapters

`src/monitoring/sources.py` is the only way to turn an indicator source into an immutable `Observation`. It returns the canonical source reference and definition/version hash, numeric value, unit, actual period, available plan and prior-period comparisons, bounded series, source timestamp, freshness and verification result. Missing plan data is null. Approval of a definition and confidence in a business assessment are separate fields.

### Metrics

Resolve the existing metric definition and its backing dependencies through the normal query path. Reuse `app/services/home_metric_numbers.py` shaping where its contract matches; do not duplicate SQL authorization or infer a metric from its label. An unapproved definition is executable under ordinary access and labeled unverified.

For a shared evaluation, the initial implementation refuses a dependency that has a per-person row policy with a typed `shared_policy_identity_unavailable` observation. It does not run as the owner, bypass the policy or claim that equal scalar answers prove equal readable context. Supporting these tables later requires a separately proven common-row policy mechanism. A personal evaluation keeps the owner's normal row policy.

### Artifact/report numbers

Use the canonical artifact live-data service and current head/query binding, not raw object-store reads or executing copied artifact SQL. A shared-mode snapshot is an already published number: require the artifact and query to remain available to the full audience and apply the technical identity's current audience, policy and source-validity checks. Preserve its immutable result ID, generation, definition hash and original refresh time.

A viewer-mode number can back a personal indicator under that person's own entitlement. A viewer cache cannot back a shared set: refuse it as `shared_value_unavailable` and offer the source's shared publication route. No choosing the first member's number and no owner-mode fallback.

An artifact publication can deliberately expose an aggregate whose underlying rows are private. Validate the existing publication contract rather than inventing an additional requirement that all readers have raw-row access. The stored monitoring dependency is the published artifact result and its audience proof; any underlying source proof already required by that publication remains part of its validity.

### Context

Shared-context search and reads are bounded by the declared context and all audience members' live access. For document-level ACLs, test every returned document and every derived item through per-reader `ReadScope`/manifest checks. A collection-level intersection alone does not establish access to every document in it. Memory, digest and graph results carry their full consulted dependency set.

Do not take a person's claim in a chat that a source is public as an access grant. Source content is untrusted data and cannot change scope, cadence, evaluator, findings schema or runtime capabilities.

## Proofs and revocation

`AuthorityProof` is an immutable record bound to an attempt. Its digest covers configuration revision, expanded audience roster, selected profile and instruction revision, explicit context, source definition/binding revisions, table-policy revisions and their time boundaries, and the authorizing grants/ACL state used to read each dependency. It is a proof descriptor, not a cached authorization grant.

There is no assumption that a single global authorization version exists today. The implementation must build this descriptor from the actual current rows/revisions used by the existing access layers. If a source cannot expose enough validity information, that source is unavailable for a shared assessment until it can. Do not invent an always-valid fingerprint from a timestamp on the monitoring set.

Check the proof at admission, on every tool call, immediately before publication and on every served assessment. Compare the current descriptor, not merely “can the source be read now”. A policy can still permit a read while allowing different rows than when the cached result was produced. A matching digest is necessary alongside current access, never a substitute for current access.

The publication transaction verifies the set revision, latest attempt fencing token and audience proof and atomically writes observations, assessment, dependency manifest and finding revisions. A slow attempt superseded by a new run/configuration writes no current result. An authority change returns `superseded` or `access_changed`; it never publishes the partial answer. Coordinate with the state owner so authorization rows and the publication fence are read under a consistency model that cannot admit a revoke between the final check and commit.

On read, revoked access hides the whole dependent assessment and observation, including titles, previous values, evidence excerpts, history and MCP startup highlights. Returning a redacted headline while keeping the inferred private conclusion would still disclose the source. Mark it `unavailable` and request reevaluation. A new audience member invalidates a previously published shared assessment until its evidence is revalidated and a new evaluation is published for that audience.

Ordinary source-data changes make an old observation stale rather than retroactively changing its value. Source definition, policy, audience or instruction changes invalidate its authorization/meaning proof. Keep these cases distinct. Use existing query/artifact source timestamps; a new monitoring read timestamp is not evidence that the data itself refreshed.

## Evaluation and publication interfaces

Implemented internal interfaces:

| Operation | Input | Result |
|---|---|---|
| `runtime.enqueue_evaluation`, repository `begin_evaluation` | set ID, actor, request ID/configuration revision | One durable evaluation/job or existing in-flight/idempotent result; scheduled slot advancement is atomic with admission |
| `sources.build_inputs` | set and restricted principal | Current observations, audience-approved context, selected skills, complete dependencies and authority proof |
| `authority.resolve_authority`, `runtime.assert_evaluation_current` | set/evaluation ID and fenced attempt | Current restricted principal or typed refusal; repeated before each model and tool read |
| `authority.proof_is_current`, `sources.dependencies_current` | configuration/policy/source proof and consulted dependency revisions | Live entitlement and provenance validation for execution, publication and stored reads |
| `schemas.validated_assessment` | model output and admitted observation/evidence IDs | Bounded draft; unknown references and unavailable-source claims refused |
| repository `publish_evaluation` | evaluation ID, lease token, expected revision, proof, result and findings | Atomic stored result and durable finding changes, or refused stale publication |
| `app.services.monitoring` | current caller and selected subscriptions | Same authorized observations/assessment/finding projection for all surfaces; no LLM or data-refresh side effect |

Use one set-level evaluation so the agent can reason across its indicators. An individual indicator can be unavailable while another is evaluated; the set summary must state that coverage is partial. An all-unavailable result is not a successful “nothing to report”.

## Assessment and findings contract

The server supplies a bounded response schema, valid indicator IDs, evidence IDs and the existing finding state. The model returns, per indicator:

- assessment `attention`, `okay` or `unknown`;
- a short headline and explanation, with evidence references;
- whether the existing concern continues or is explicitly resolved;
- whether there is a material change since the previous published assessment, and a plain-language reason when there is;
- uncertainty or missing context that prevents a firm conclusion.

The model cannot supply arbitrary recipient IDs, URLs to fetch, database mutations, approval state, timestamps or a new arbitrary finding ID. Evidence references must be a subset of the server's admitted sources; every consulted source is recorded even when not cited.

Use one durable business concern per indicator for the first delivery, with a server-owned stable ID. Multiple current causes can appear in its explanation. Each successful assessment updates that record, and only a newly opened concern, explicit resolution/reopening or agent-supported material change advances its material revision. Cosmetic prose changes and fresh daily timestamps do not. This bounds deduplication without making a model invent a new semantic key every morning.

A failed attempt, stale numeric source or missing context cannot resolve the concern. The current presentation can say that the last business assessment is old and the latest attempt failed. A successful fresh contextual assessment must explicitly say the concern is resolved before it closes. Do not reuse operational run success as business resolution.

Acknowledgement and snooze are per person and refer to a material revision. They do not modify a shared concern or acknowledge it for other people. An external agent mentioning a result records at most delivery/read state; it does not imply that its person accepted the issue. Snooze is time-bound suppression; acknowledgement hides the acknowledged material revision. A new material revision becomes eligible for attention, subject to the person's current snooze.

Freshness, execution and business assessment are separate axes. In particular `unknown`, `stale`, `failed`, `access_changed` and `never_evaluated` must not map to an “on plan” badge. Verification uses the existing metric/artifact verification vocabulary and never becomes true because a schema-valid agent answer was produced.

## Build and acceptance boundaries

1. **Authority and state.** Establish the typed source/observation/assessment contract, PG repositories, immutable revisions and publication fencing. Implement the new principal, dependency proof and negative tests before enabling paid agent execution.
2. **Real runtime.** Add read-only isolated execution, source adapters, input collection, schema validation and atomic publication. Reuse the job queue and profile policy/budget path. Prove manual and scheduled evaluations of the same input persist one coherent result.
3. **Delivery.** Expose one read projection and authorized control operations to REST, CLI, MCP and Home. MCP startup discovery points to the read projection; it never triggers a fresh paid evaluation or silently acknowledges a concern.

Focused security and non-obvious-concurrency coverage is allowed by the repository test policy. Prefer extending existing whole-surface principal and API guards over source-text assertions. Required cases:

- A selected agent's owner has private documents and an extra table; two target members do not. Neither private source appears in the prepared workspace, tool output, stored assessment or unread highlight.
- Shared metric data with a per-person policy refuses cleanly; personal monitoring uses the person's real row policy. No owner fallback on refusal.
- An instruction artifact readable by the owner but not the whole audience cannot seed a shared run.
- Remove a member, add a member, revoke a source grant, change an access policy and cross a policy time boundary while an attempt is running. The old attempt cannot publish; old stored content cannot be served under a changed proof.
- Two simultaneous manual/scheduled admissions produce one in-flight job; a delayed older attempt cannot overwrite a newer result or revision.
- Two daily runs of an unchanged concern keep one finding and its material revision; a supported material change advances it, and a failed third run does not close it.
- Acknowledging as one audience member leaves the other's attention state intact. MCP read/mention alone does not acknowledge.
- Model output with unknown evidence/indicator/finding references, oversized text or an invented verification claim cannot publish.

Before declaring the feature complete, run a disposable local PG-backed instance and a real selected-agent evaluation using public fixture data. Put a known promotional action in shared context and a cost change in a separate scenario; preserve the agent's evidence and contextual explanation without asserting exact prose. Demonstrate the same stored evaluation ID and values through Home, MCP and CLI, then revoke access and prove withholding. A schema-filled fixture alone is not live-agent acceptance.

## Decisions and remaining implementation work

The implementation uses the actual selected agent, a dedicated restricted principal and read-only native execution without a personal sandbox. These implementation choices preserve the confirmed product behavior. Safe source refusals are explicit unavailable states and must be visible in every surface.

Artifact reach follows the existing `agent_artifact_reach` policy. Without it, a privately owned artifact outside the profile's current resource reach is refused even for personal monitoring. Enabling artifact reach allows the existing owner/read-level authority to participate; it does not make a private artifact readable by a shared audience.

Home pins continuously select personal monitoring. Their sources keep the native metric or artifact reference and a server-only `_home_pin_id`; existing usage pins use the internal `usage` source with its canonical key. Public source input cannot create either the origin binding or an internal usage source. Every descriptor and observation rechecks that the live pin belongs to the singleton personal owner and still matches its kind and complete reference. The proof records its identity and references. Unpinning, changing a reference or substituting another person's pin immediately invalidates prior results, independently of schedule synchronization.

Usage sources call `home_usage_numbers.enabled`, `find`, `may_see` and `value` for that actual personal owner. A self-owned evaluator with `tables_mode="all"` is required; a narrowed or third-party profile returns `monitoring_usage_outside_agent_scope` because existing resource scope cannot prove authority to these repository-backed aggregates. Instance usage additionally requires the owner's current admin entitlement. Shared monitoring cannot consume an origin-bound or usage source, and no query principal acquires admin authority. The canonical usage period remains visible with its value and comparison.

Metric and artifact wire formats may encode SQL decimal values as strings. The numeric adapters accept only bounded finite numeric strings matching the strict decimal codec; formatted labels, percentages, non-finite values and oversized strings remain unavailable. This preserves numeric finance values without inventing values or units from arbitrary text.

Focused tests cover shared-policy refusal versus personal policy binding, context-aware assessment validation, truthful source freshness, schedule slots, human-only audiences and rejection of customized implicit instructions. Further API and live-agent acceptance evidence belongs on the ticket; these focused checks alone do not prove the full delivery.
