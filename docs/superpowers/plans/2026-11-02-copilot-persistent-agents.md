# Copilot Persistent Agents Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task by task. The requester has already selected Copilot SDK and authorized implementation and test deployment.

**Goal:** Deploy a fast, economical, persistent-agent experience on the isolated test instance using Copilot SDK.

**Architecture:** A new Copilot loop runs inside the existing Docker sandbox and speaks Agnes's runner frame protocol. Agnes owns authority, lasting agent identity, memory, schedules, jobs, model policy and measured outcomes.

**Tech Stack:** Python, GitHub Copilot SDK, FastAPI, Postgres, Docker, current web patterns and fleet Terraform workflows.

**Spec:** `docs/superpowers/specs/2026-11-02-copilot-persistent-agents-design.md`

## Global Constraints

- Application branch is exactly `renat-test`; only the test fleet instance consumes it.
- Strong model is exactly `claude-opus-5-5`; preserve caller scope and all budget gates.
- No new cloud-only runtime dependency, environment setting or secret source.
- No comments in added or changed code; no customer-specific shipped content.
- Keep current product history and scoped memory authoritative; prevent duplicate restoration.
- Use Renat's configured authorship, with no assistant attribution.
- New tests only basic new-feature coverage or the named security/concurrency exceptions.

## Review Focus

- Unknown or misleading MCP names cannot bypass the approval gate.
- A resumed or delegated session cannot inherit a broader caller's grants or memory.
- A child completion or idle event cannot falsely finish a parent task.
- Cancellation and connection loss cannot silently duplicate an external write.
- Model fallback and cached-token accounting cannot evade budgets or double-charge usage.

### Task 1: Copilot executor adapter

**Files:** Create `app/chat/copilot_runtime.py` and narrowly scoped Copilot support modules; modify `app/chat/harness.py`, runner registration/bootstrap, and the Docker sandbox build files. Root integrator owns dependency files, manager, config, admin registries, glossary and C4.

**Interfaces:** Consume the runner's `AgentHarnessLoop(queue, workdir, *, tool_calls_per_turn, gate)` contract and existing ApprovalGate/QuestionGate. Produce the existing frame protocol and an explicit `copilot` engine identity. Do not create a new transport or sandbox provider.

- [ ] Inspect the pinned upstream Python SDK APIs and runtime distribution.
- [ ] Add behavioral coverage for the new engine's streaming/finalization and one refusal/boundary; watch it fail before implementation.
- [ ] Implement explicit provider/model setup, persistent per-session SDK storage, scoped context/skills, canonical tool mapping, approval/question bridging, concurrent control input, steering and abort.
- [ ] Register the new loop without importing Claude SDK on that path and bake the dependency into its sandbox image.
- [ ] Run targeted tests, lint/type checks and a real SDK protocol smoke against a controlled model endpoint.
- [ ] Report changed files, verification and required integration edits for independent review.

### Task 2: Model policy, bootstrap and accounting

**Files:** New `app/chat/copilot_policy.py`; relevant config, broker policy, manager spawn configuration, dependency pin/lock, admin field registry and existing accounting tests.

**Interfaces:** Resolve exact fast/utility/strong model and effort from live settings; pass a bounded snapshot to the sandbox. Preserve broker credentials and original caller attribution.

- [ ] Add exact model/effort defaults and known live-editable settings, with explicit agent-model constraints.
- [ ] Supply SDK configuration and preserve broker-authoritative usage, helper-call spend and session/run limits.
- [ ] Verify refusal before upstream invocation and cost accounting on real model responses.
- [ ] Record AA source/date and measured baseline separately from proposed targets.

### Task 3: Conversational lasting agents and schedules

**Files:** Existing agent management/services and MCP foundation surfaces, audit registry/posture, CLI/API documentation, owning behavioral tests.

**Interfaces:** Reuse agent creation/validation, original caller authority, conversations, schedules and durable jobs. No parallel repository or scheduler.

- [ ] Implement narrow conversational provisioning bounded by both the original human and source agent, including template-derived scope.
- [ ] Implement conversational schedule management and correct result delivery to the lasting conversation.
- [ ] Verify owner/nonowner behavior, refusal, repeat/idempotency and a real scheduled run.

### Task 4: Conversation experience

**Files:** Current chat/agent page heads and shared components, page parity records where relevant, user documentation.

**Interfaces:** Existing frames and APIs; follow the frontend pattern catalogue and mirrored-page rules.

- [ ] Make admission immediate, show useful progress and distinguish queued, running, waiting and completed work.
- [ ] Support steering, Stop, persistent agent entry and background-result attention.
- [ ] Remove user-facing context-maintenance burden while retaining observable errors and real completion.
- [ ] Verify the actual page on desktop and mobile with the real engine.

### Task 5: Deployment and complete verification

**Files:** Generic changelog fragment, GLOSSARY/C4 and generated diagrams if affected, local experiment evidence under ignored scratch; separate fleet instance-only PRs.

- [ ] Run sync-map, relevant guards, targeted tests and smoke lane; obtain independent scope-gated review and fix findings.
- [ ] Publish only the experimental branch image, wait for private registry publication, then pin the instance to that branch tag.
- [ ] Configure and verify the authenticated owner and model entitlements through the administrator profile.
- [ ] Exercise every live acceptance journey, record timings/spend/outcomes and fix failures.
- [ ] Continue sustained pilot/recovery verification and report measured results, remaining limitations and instance URL.
