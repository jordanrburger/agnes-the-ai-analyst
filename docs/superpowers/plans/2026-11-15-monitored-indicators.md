# Monitored indicators — implementation plan

Status: implementation design for TEAG-1989, based on `df32361425213cec9f650003eb1c2f2efa2f7f13` (15 November 2026). This document makes no production schema or runtime change.

Inputs: [confirmed product scope](../specs/2026-11-15-monitored-indicators.md), [runtime design](../specs/2026-11-15-monitored-indicators-runtime.md), and [surface design](../specs/2026-11-15-monitored-indicators-surfaces.md). The coordinator reconciles these documents before implementation. Financial Intelligence is the first use of a generic capability.

## Critical path and ownership

The critical path is a shared assessment's authority: prove that every supplied value and piece of context is safe for the whole intended audience, then persist and publish that assessment. Existing schedules explicitly set the owner's identity in the job payload ([dispatch](../../../app/api/agent_schedules.py)). Sharing that owner's answer cannot satisfy the common-context requirement.

Start with a real-interface security proof using two people, overlapping group grants, an owner who is an Admin, one private document and a per-user access-policy table. Exercise actual query, artifact-read, document/search and principal paths. A shared run must exclude private evidence and refuse unsupported common row-policy data. Checking only a constructed permission dictionary or a string in source is insufficient.

One proposed rollout switch, `monitored_indicators`, gates dispatch, reads, mutations, Home and MCP discovery, default off. All slices reuse it. Its registry entry needs the eventual GitHub engineering issue; TEAG-1989 remains the product/delivery record. No new environment variable, cloud service or telemetry export is required.

| Work | Persistent owner | Ready when | Acceptance boundary |
| --- | --- | --- | --- |
| Audience-safe headless runtime | Runtime owner | Confirmed product brief | Real tools exclude private evidence and refuse owner/Admin/RLS fallback |
| Domain state and migration | State owner | Runtime publication contract fixed | PG transactions fence stale results, duplicate jobs and attention races |
| Evaluation and cadence | Runtime owner | Evidence proof and repository contract | Scheduled/manual runs publish one durable assessment |
| REST, CLI and MCP | Surface owner | Typed service contract | Caller-scoped lifecycle and first-interaction discovery |
| Home | Frontend owner | Read/action schemas fixed | Stored assessments and honest unavailable states through existing patterns |
| Integration and acceptance | Coordinator | Slices integrated | Immutable candidate passes gates and live scenarios |

These are delivery boundaries within one ticket. With four slots, start coordinator, runtime and state ownership; use the flexible slot for the surface contract or security review. Home and transport implementation become independent once the service contract is fixed. Only the state owner writes migrations, model imports and repository registration. The coordinator integrates shared files and the migration serially.

## Proposed PG state

Use **Indicator**, **Indicator set**, **Assessment** and **Finding** consistently. A set owns cadence, audience, context references and evaluator. A personal set uses the same lifecycle with one person's authority. An indicator references canonical metric/artifact data and does not copy SQL or establish a second approval system. Existing and future Home pins select personal monitoring automatically; unpinning stops it. Existing Usage numbers retain their own governed source.

Final names follow the accepted service contract; these constraints are mandatory:

| Table | Essential fields and constraints |
| --- | --- |
| `monitoring_sets` | Id, owner user FK, name, scope (`personal`/`shared`), audience group ids JSON array, enabled, positive config revision, optional selected agent reference, validated cadence/timezone, next due slot, bounded typed context references, nullable current published assessment id and timestamps. Audience JSON is edited with the set configuration atomically; the service checks every group live. Shared sets require a nonempty group array and personal sets an empty one. Group deletion invalidates configuration rather than widening access. Deactivated owner stops dispatch; handover is explicit. |
| `monitoring_indicators` | Id, parent set FK, name/order, source kind (`metric`/`artifact`), typed source reference/options and source revision. No arbitrary SQL here. An edit to any child source/comparison advances its parent's config revision. |
| `monitoring_selections` | Person FK and exactly one set FK or indicator FK, selected-at and order. Partial unique indexes prevent duplicate follows. A set follow tracks future member changes; a direct selection tracks one indicator. Effective selection deduplicates both paths. Selection grants no source access. |
| `monitoring_evaluations` | Id, set FK, monotonic set-local sequence, requested config revision, trigger/requester and durable idempotency key, queued/running/terminal status, job and attempt references, audience/auth proof, full dependency manifest, immutable validated result JSON, timestamps and redacted failure code. Unique `(set_id, sequence)`, unique scheduled-slot/request key and a partial unique index allowing only one queued/running assessment per set. |
| `monitoring_findings` | One server-owned stable id per indicator, current assessment FK, positive content version and monotonic attention revision, open/resolved state, headline/explanation/severity and observation/resolution timestamps. The evaluator can propose transitions, never choose a database id or increment a revision. |
| `monitoring_finding_states` | `(user_id, finding_id)` primary key, greatest acknowledged attention revision, optional snoozed revision/until and timestamps. Personal actions never mutate the shared business concern or another person's state. |
| `monitoring_delivery_receipts` | Person, client/consumer identifier, finding id, attention revision, delivered-at; unique tuple for idempotent receipts. A receipt reports display, distinct from acknowledgement/resolution. GET/list calls never create it. |

Keep the assessment's captured input and the current published pointer separate from the most recent failed attempt. A failed attempt must not erase a still-authorized previous value, and it must not disguise it as fresh. Result JSON records observation timestamps, periods, comparison availability, source versions, provenance, verification, completeness, assessment and citations.

Resolve the active audience union live using the existing groups, then restrict every tool call to every member's authority and the selected agent's permitted scope. The existing [group membership repository](../../../src/repositories/user_group_members_pg.py) can list active member ids, but that alone does not establish safe data execution. Empty/unresolvable audiences refuse shared evaluation. Use the dedicated `MonitoringPrincipal` and read-only headless path specified by the runtime design; preserve the selected agent's useful instructions/skills while excluding its owner's private workspace, memory, credentials and mutation tools.

Record dependencies for **all** evidence supplied to the evaluator, including material the answer does not cite. An audience hash alone cannot prove source access unchanged: grants, row policies, artifact publication and document ACLs can change without changing the roster. There is no universal existing authorization generation proven at this revision. Either recompute the live proof at every boundary or introduce an explicitly invalidated generation covering every dependency mutation; do not invent a cache lifetime as a security guarantee. Saved results whose proof no longer holds are unavailable until reevaluated.

Metric approval and verified-number state come from current canonical governance/provenance records, not an editable `approved` field on the indicator. Shared-mode artifact publication can intentionally publish a number without granting raw rows; validate every audience member's artifact access and the shared data identity's audience gate. Viewer-mode numbers and per-user policy results require the common-projection decision in the central spec; never bind a shared source to the owner as a fallback.

## Transactions and races

1. **Configuration.** A mutation carries the revision read by the caller. Lock the set, check management authority and revision, apply child changes and advance config revision atomically. Stale edits return conflict/current revision. Never trust a client-supplied roster.
2. **Dispatch.** Lock the set and create a queued assessment as durable intent, recording the scheduled slot or manual request idempotency key. Scheduled/manual requests join the same active assessment rather than compete. Advance next due slot in that transaction. A completed scheduled slot cannot be dispatched again after an HTTP retry.
3. **Queue repair.** Enqueue the existing PG job with an assessment-id idempotency key and fixed server-authored guard SQL under the same set lock key. A sweep repairs queued intents with no live job after a process crash. Existing job deduplication applies only while queued/running, so it does not guarantee exactly-once assessment publication ([job repository](../../../src/repositories/jobs_pg.py), [model](../../../src/models/jobs.py)).
4. **Worker claim.** Reuse the job's current lease token and attempt. Publication checks that claim, not just the process id. A cancelled/reclaimed worker cannot publish late. LLM/tool/network calls occur outside database transaction locks.
5. **Input proof.** Capture set/config revision, source definition hashes/versions, audience and authorization proof, and all supplied evidence dependencies. Recheck authority before giving evidence to the evaluator. A config or audience change supersedes that attempt. Mutable observations retain their actual version/time rather than pretending to be latest.
6. **Publication.** Lock set and assessment; verify claim, config, audience/auth proof, dependencies and sequence. Store immutable result, accepted finding transitions and current-assessment pointer in one transaction. Superseded work cannot update findings or expose sensitive result content. Repeated completion is idempotent.
7. **Finding transitions.** Supply the prior finding/state to the evaluator. It proposes continue, materially changed or resolved with reason and evidence. The server owns identity and attention revision. Routine prose changes update content version only. Resolving then reopening increments attention revision so an old acknowledgement cannot suppress recurrence. Missing evidence, omission from output or run failure never implies resolution.
8. **Acknowledgement.** A request names the attention revision actually shown. Under lock it can acknowledge that revision only; acknowledging revision 3 cannot acknowledge a concurrent revision 4. Monotonic writes cannot overwrite newer personal state. Stale actions return conflict/current revision.
9. **Snooze.** Store the revision shown and a validated future expiry. Suppress that revision until expiry; a materially newer revision can surface immediately. Clearing/retrying the action is explicit and idempotent.
10. **Delivery.** A client submits exact displayed revisions after presentation. MCP/REST GET, server discovery and a failed tool call never imply delivery. Different consumers' receipts remain distinguishable; a receipt is neither a business resolution nor a user's acknowledgement.
11. **Revocation.** Every current/history/brief read and pending dispatch/publication rechecks live access and proof. Lost membership or source/policy/publication changes suppress affected saved evidence. Selection rows may remain to show a generic unavailable state without disclosing the source's former title/value/private error. Deleting a set stops dispatch and cascades selection/personal state; operational retention contains identifiers/status only.

Notifications are delivery records, not assessment storage. The existing [notification model](../../../src/models/notifications.py) has recipient/event-key/read/resolution state and retention. A notification may target a finding; copying a sensitive title/body must not leave it readable after access revocation. Prefer an authorized projection of its target at read time. Successful execution of a later job cannot silently resolve an earlier business finding.

## Implementation slices

### 1. Evaluation authority proof

Runtime owner: introduce the restricted monitoring principal through the full principal union and all relevant consumers, then the read-only headless evaluation entry point and bounded evidence/context access. Expected feature modules are `app/services/indicator_evidence.py` and `src/monitoring/assessment.py`; exact auth/runtime changes follow the runtime design's inspected paths. Do not use an ad hoc user dictionary or ordinary owner schedule.

Acceptance: actual shared tools return one permitted common number/shared context, exclude owner-only document/memory, and refuse unsupported per-user policy data. Personal evaluation can use the owner's accessible context. These are security-property tests using real paths, plus a disposable live proof. Keep publication disabled until this passes.

### 2. State, migration and common service

State owner: `src/models/monitoring.py`, import in `src/models/__init__.py`, `src/repositories/monitoring_pg.py`, the three factory/registry edits in `src/repositories/__init__.py`, typed `src/monitoring/` models and one Alembic revision. Service owner: `app/services/monitoring.py`, the single business/authorization entry point used by every transport. Repositories store state rather than reimplementing permission rules.

The input revision's Alembic head is `0565_access_policy_writers`. Allocate the new id at integration, parent to the then-current head, run `scripts/dev/renumber_migration.py`, include `migrations/HEAD` and shipped marker, and match `Base.metadata` through model registration. No frozen DuckDB ladder or DuckDB repository changes. Preserve the typed `501 requires_postgres_backend` on applicable routes.

Acceptance: migration roundtrip/model drift and PG-first registry gates; real PG cases for stale configuration, duplicate dispatch, late publication, stale acknowledgement and audience changes. Extend existing tests where suitable. New tests use the concurrency/non-obvious-logic or security exceptions and real repository transactions.

### 3. Scheduled/manual contextual assessment

Runtime owner: dedicated indicator worker kind/registration, cadence sweep in the scheduler's delegated service, provider-neutral selected-agent runtime, cost/budget accounting and bounded structured response validation. Both triggers use the same durable assessment and publication service. This is a full restricted agent evaluation, not a bare extractor replacing the chosen agent.

Acceptance: a real provider run on seeded non-sensitive data stores a reasoned assessment. An unchanged second run advances observation without new attention; approved-campaign context changes the interpretation of the same numeric decline. Recover a queued intent after interruption and reject duplicate/late completion. Unsupported/stale evidence remains explicit and never becomes “on plan”.

### 4. REST, CLI and MCP

Surface owner: `app/api/monitoring.py`, foundation tools, CLI commands, typed responses, audit catalog/postures, parity classifications/OpenAPI snapshot, API reference and user guide. Coordinator integrates router/shared registration files. All transports call the same service and use surface-design vocabulary. A tool cannot forge a caller id, approval, audience roster or authoritative agent assessment.

Acceptance: a person configures/selects/assesses/acknowledges/snoozes through MCP and CLI; an unrelated person is refused. A fresh external agent discovers priorities through actual MCP initialization and reads without knowing tool names. Document the client's control over whether it follows discovery instructions. No unrelated read synchronously runs analysis or implicitly acknowledges/delivers a finding.

### 5. Home and final acceptance

Frontend owner: dashboard modules/route and catalogue-pattern changes only where necessary, after reading the pattern catalogue and mirror record. Home uses the common stored projection/actions and explicit enrollment rather than silently converting ordinary pins. Show plan and prior comparisons only when supplied, independent freshness/verification/assessment states, and permitted evidence links. Keep the page responsive during background assessment.

Acceptance: desktop/narrow/keyboard lifecycle, add/remove/evaluate/acknowledge/snooze, empty/unavailable/stale/error states, and matching Home/MCP assessment ids, values and finding revisions. Hardcoded screenshots do not replace a live end-to-end lifecycle.

## Integration evidence

Update C4/GLOSSARY when concepts and relationships become real, and user documentation when reachable behavior ships. Coordinator owns the coherent final spec/changelog, shared registrations and immutable acceptance candidate. Migrations and single-writer local state remain serialized. Disposable verification uses its own PG database/data directory, not the symlinked analyst data.

Run sync-map first, then guards actually covering repository/model/migration, route auth/audit, CLI/MCP parity and frontend changes, focused meaningful tests and smoke with the venv active. Use `shared_app` and existing PG fixtures; no app construction per test, source-grep tests or mocks of repository logic. Broader suites are CI's job. Inspect author metadata and shipped-file content before publishing.

Live evidence records source revisions, test people/groups, config/assessment ids, shared/private evidence outcomes, successful manual and scheduled runs, unchanged/material attention revisions, acknowledgement/snooze, live access/source revocation, and Home/CLI/MCP agreement. Use existing authorized provider credentials in the disposable harness; do not change customer settings or introduce a paid service.

Move TEAG-1989 to In Review with integrated change/evidence. It stays In Progress while the confirmed lifecycle, common-context proof or external discovery is unfinished. This plan or a database-only foundation does not complete the ticket.
