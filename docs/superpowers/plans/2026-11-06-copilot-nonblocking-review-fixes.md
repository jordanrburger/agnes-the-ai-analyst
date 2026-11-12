# Copilot Non-blocking Review Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement the approved fixes task-by-task.

**Goal:** Resolve the three re-review findings without adding rollout switches or weakening deletion safeguards.

**Architecture:** Preserve exact-account deletion, separate opportunistic orphan maintenance from generic result delivery, and resolve upgrade configuration with supported dependencies and explicit failure reporting. Reconcile the actual main conflicts before publishing one verified revision.

**Tech Stack:** Python, Postgres, Bash and Docker Compose.

**Spec:** https://github.com/keboola/agnes-the-ai-analyst/pull/6342#issuecomment-6689609950 and the accepted three-fix discussion.

## Global Constraints

- Preserve the active review branch and its configured ownership.
- Preserve published migrations and existing independent rollout prerequisites.
- No new flags, environment variables, cloud dependencies, code comments or test files.
- Retain transactional deletion scrubbing and live parent/account validation.
- Keep legacy case-variant accounts independent under the current deletion contract.

## Review Focus

- A missing host YAML library must not strand an otherwise valid on-prem upgrade.
- Invalid or unreadable provider configuration must retain the running release and report an actionable failure.
- Busy orphan cleanup must not abort ordinary delivery leasing or consume delivery attempts.
- Deferred cleanup must subsequently scrub the orphan once the privacy lock is available.
- Deleting one legacy case-variant account must leave the surviving variant and its bindings intact.

## Task 0: Integrate actual main conflicts

- [x] Reconcile conversational-agent creation and idempotency on both backends with current main.
- [x] Preserve native background creation and governed Foundation tools; regenerate API snapshots/types.
- [x] Verify coupled contracts, migration invariants and applicable UI integration.

## Task 1: Upgrade configuration and alerts

**Files:** scripts/ops/agnes-auto-upgrade.sh, tests/test_auto_upgrade_role_split.sh, matching operator documentation.

- [x] Reproduce provider resolution failures at the actual shell boundary.
- [x] Remove the hidden host YAML dependency using a supported runtime path; preserve deployment-pin precedence and writable settings.
- [x] Reuse upgrade alerts with actionable reasons; retain the current release when configuration cannot be established safely.
- [x] Verify valid Docker and Kai selection, missing host YAML, invalid configuration, and preparation/adoption ordering.

## Task 2: Opportunistic orphan cleanup

**Files:** src/repositories/copilot_background_runs_pg.py, src/repositories/agent_job_protocol_pg.py, tests/db_pg/test_agent_job_protocol_pg.py.

- [x] Reproduce cleanup contention blocking an unrelated due delivery.
- [x] Isolate cleanup in a bounded transaction with nonblocking privacy-lock acquisition.
- [x] Verify delivery still leases under contention without extra attempts; cleanup later scrubs private fields.
- [x] Retain synchronous deletion locks and revalidate current orphan predicates.

## Task 3: Exact-account deletion consistency

**Files:** src/repositories/chat_sessions_pg.py, tests/db_pg/test_copilot_routing_pg.py or the existing chat-session contract owner.

- [x] Reproduce scrubbing of a retained case-variant account.
- [x] Select exactly the sessions covered by the existing deletion predicates.
- [x] Verify target deletion/scrub and preserved sibling variant, messages and bindings.

## Task 4: Integrate and publish

- [x] Fold the existing changelog fragment and report each re-review disposition in the PR.
- [x] Run sync-map, selected owner/contract guards and the smoke lane; check suite CPU declarations without budget changes.
- [x] Independently review the integrated diff.
- [x] Push with verified author metadata.
- [x] Verify current-head CI and obtain independent review.
- [ ] Follow the ordinary merge/deployment workflow after the driver handoff repair.

## Task 5: Adopt the current upgrade driver before native preparation

**Files:** scripts/ops/agnes-auto-upgrade.sh, scripts/ops/agnes-compose-file.sh, tests/test_auto_upgrade_role_split.sh, docs/on-prem-deployment.md, docs/cloud-chat.md, existing changelog fragment.

**Interface:** The standard installed updater sources the candidate's shared compose resolver before copying release configuration or migrating. The new driver defines its actual native-sidecar preparation function before that source. Other POSIX callers retain resolver-only behavior.

- [x] Reproduce an installed older driver continuing after it replaces its own file, without executing the candidate's native preparation.
- [x] In the fresh resolver, recognize only the canonical installed updater lacking the actual preparation function; atomically install its candidate driver and exit the old tick before migration, recreation or applied-marker writes.
- [x] Keep the serving release on copy or installation failure; retain the existing lock, extraction cleanup, freeze and managed-runtime boundaries.
- [x] Verify the next allowed tick prepares the matching sandbox and sidecar before migration, including a blank deployment pin with Docker selected in the writable configuration.
- [x] Verify generic POSIX resolver callers do not install drivers or exit, and map every canonical path into isolated test scratch space.
- [x] Document the extra scheduled tick, independently review the transition, and verify the complete integrated revision before publication.
