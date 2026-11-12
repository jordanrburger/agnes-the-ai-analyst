# ADR 0016: A workflow is an Artifact whose typed definition is written in the version's own transaction

Status: accepted (2026-10-26, product owner decisions on the agentic workflows proposal)

## Context

Agnes needs processes that mix agents, people and outside actions, that a person can read and check before they run, and that run with the rights of one named person. Three questions shaped the foundation: in what language a process is written, where its master copy lives, and how the pieces that later decide whether it may run are anchored so they cannot drift apart.

## Decision

1. **Own declarative language.** A workflow is data (YAML or JSON), described by a versioned JSON Schema and a pure validator, with control constructs named as in CNCF Serverless Workflow 1.0 and bounded expressions. It carries no code, so everything it can do outside is visible before it runs, and a designer agent can write it with structured output.
2. **A workflow is a kind of Artifact.** Versions, sharing, comments and the trash come from Artifacts. The rendered Markdown (an outline and the definition) is the Artifact's content. The validated, normalized definition and its `sha256:` digest are stored in `workflow_versions`, written by a callback inside the transaction that finalizes the Artifact version (`ArtifactsService`), so a version exists in both places or in neither. A reader can never see a version whose definition is half stored.
3. **The Artifact head never selects what runs.** An activation, owned by a later release, pins `(artifact, version, digest)`. Saving a version never activates it; an Editor can save versions, only the owner activates.
4. **Lifecycle is part of the contract.** Trashing pauses a workflow; restoring does not resume it. A generic ownership transfer sets the new owner, bumps the authority epoch and pauses in one transaction. A version an activation pins cannot be deleted and an activated workflow cannot be purged; foreign keys restrict both.
5. **Outside actions only through reviewed contracts.** A `call` step names an action contract with its effect, credential source, every destination field, input, output and retry class, fingerprinted per saved version. A destination is always a fixed value or a binding of the right kind, never a step's output. Unknown actions and contract drift are refused.
6. **One migration for the contracts a runtime needs.** Activations with an authority epoch, runs with root and parent identity, invocations separate from attempts, approvals consumed once, receipts with reconciliation history, budget reservations and cross-run event keys exist from the start, with the uniqueness, locking and deletion rules written in [`docs/workflows.md`](../workflows.md). The dispatch claim is the linearization point of cancel, epoch and approval checks.
7. **New work ships behind a rollout switch**, `agent_workflows`, off by default, read on every request. Every surface (REST, CLI, MCP) answers as if absent while it is off.

## Consequences

- Rendering a diagram and a plain-language description later reads the same definition that runs; there is one source of truth.
- Artifacts must be enabled and the Postgres backend used; there is no workflow storage of its own to back up.
- A workflow that was ever activated stays in the bin until it is retired by a retention rule of a later release; this is deliberate evidence of what ran.
- The language is ours to maintain. New step or action kinds extend the schema and the contract registry without changing the core.
- Provider idempotency decides the retry class of each action; an unkeyed write has exactly one attempt and a lost reply becomes an unknown outcome that a person settles.
