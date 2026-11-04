# Copilot persistent agents experiment

## Intent and authorization

Deliver an independently deployed Agnes experiment on the exact application branch `renat-test` and the fleet instance `renat-test`. The requester selected Copilot SDK as the first implementation and authorized provisioning, deployment, administrator setup, broad implementation changes and sustained verification. This is a test deployment, not authorization to roll the experiment onto other instances or merge the application branch into main.

## User outcome

A person starts a conversation, creates a named agent through that conversation, gives it continuing responsibilities, changes its instructions while it works, and returns later to the same agent and useful context. The product owns lasting identity, permissions, memory, schedules, accepted work and verified outcomes. Executor processes may restart or compact without requiring technical action by the person.

## Chosen approach and alternatives

The selected approach replaces the experimental session's Claude Agent SDK engine with the GitHub Copilot Python SDK inside the existing Docker sandbox. It uses the existing runner frame protocol and the server's credential broker. The existing sandbox provider, data authorization, agent conversations, notes, durable jobs and artifact delivery remain the seams for integration.

A new managed cloud harness would reduce execution operations but introduce an unnecessary mandatory service dependency. A fully bespoke model loop would require rebuilding context management and interactive execution before product validation. They remain comparison options rather than parallel implementations.

## Model policy

The strong tier is exactly `claude-opus-5-5`. Initial deployment uses existing Vertex/Anthropic transport. Candidate fast conversation is `claude-sonnet-5-5` at low reasoning; bounded utility work uses `claude-haiku-5-5` at low reasoning. Complex work uses Opus at high reasoning. GPT-6 Luna without reasoning is a later optional protocol candidate, not a prerequisite for the first real Copilot run. Artificial Analysis observations inform these candidates; they are not Agnes latency or success measurements.

Tier selection is deterministic, configurable and server-authorized. An explicit agent model limit remains effective. A sandbox cannot choose an arbitrary provider URL, obtain upstream secrets, widen its model authority or evade shared budgets. Avoid model calls solely to announce receipt or choose another model. Capture the actual model, effort, usage and spend per task.

## Runtime contract

The Copilot runtime is baked into the sandbox image with a pinned SDK/runtime version. It is loaded lazily after the Agnes wheel is installed. No first-message dependency download is introduced. Session state lives under the existing per-session bind mount, rather than container-local HOME. The SDK uses empty mode with explicit tools, skills and scoped instructions. Its independent memory and cross-session search are disabled; Agnes remains the memory authority.

The adapter consumes existing inbound frames while executing: user messages, cancellation, approval decisions, question answers and ticket rotation. It emits existing activity, streaming text, tool calls/results, approvals/questions, a single final assistant message and one authoritative completion. Nested agent completion must not finish the parent. Accepted, consumed, queued and terminal states are distinct. Steering is best-effort before the next model request; already committed external calls remain observable.

Normalize SDK tool identities through an explicit mapping to Agnes canonical names before approval and audit. Preserve operator denies, exact-call approval grants, unanswered/expired questions, unattended denial, tool and time budgets, and verified stop behavior. Unknown tools fail closed. Broker accounting is authoritative for the whole turn, including helper calls.

On executor resume, restore its state once. Do not also inject duplicated product history. If executor state is absent, restore bounded product context plus scoped memories and current task state. Logical conversation renewal allocates a new executor segment without changing the person's conversation.

## Product integration

Expose conversational agent and schedule management through a narrowly authorized server service. It resolves the original human caller and uses the same validation, ownership, scope and audit behavior as existing management surfaces. Never manufacture a human bearer token or let a restricted agent grant itself resources. A new agent’s requested and template-derived scope must fit both the original human’s live grants and the source session’s effective agent authority. Use existing agent identities, conversations, schedules and jobs rather than a parallel store.

Connect relevant existing feature switches on the test instance after live checks. Make receipt and progress immediate and truthful. A background outcome returns to its agent conversation. The UI presents work, results and needed input without exposing context-window maintenance. Preserve real authentication and the existing design-system patterns.

## Deployment

Provision only the new instance through the fleet's two-stage creation procedure. Use the private branch image `dev-renat-test` with the fleet release channel `none`; do not add a follow tag before its private image exists. Each instance change waits for the previous apply to finish. Runtime choices and secrets are configured through the live overlay and vault. Account setup uses the requested administrator Chrome profile and the requester's authenticated identity.

## Acceptance and evidence

Record baseline and experimental cold/warm receipt, first actual model text, first useful tool result, total elapsed time, token classes, retries and dollars per verified outcome. Initial target is receipt p95 under one second, warm meaningful response around two seconds on the selected fast model, and a demonstrable improvement in cost for bounded utility work at equal correctness. Report measured distributions and failures rather than presenting these goals as achieved.

Required live journeys: real model/tool execution; streamed reconnect; attended approval and unattended refusal; persistent fact across executor recreation; creation of a scoped named agent through conversation; a schedule completing with the browser closed and posting once; steering and Stop; unauthorized resource/model refusal; a downloadable artifact; and recovery without duplicate external actions. A scripted engine stub is insufficient evidence.

Tests cover the new runtime's main contract, refusal and boundary cases and identified security/concurrency properties. Use the existing smoke lane and relevant owning tests. Keep tests few and behavioral. No new test of copy, markup or implementation text.

## Constraints

No customer-specific data in shipped files. No comments in added or changed code. New settings and secrets are runtime-resolved. New app-state surfaces are Postgres-only. Existing maintained backend pairs remain mirrored. Preserve on-prem portability. Use Renat's configured Git identity without assistant attribution. Keep other checkouts, deployed instances and their data unchanged.
