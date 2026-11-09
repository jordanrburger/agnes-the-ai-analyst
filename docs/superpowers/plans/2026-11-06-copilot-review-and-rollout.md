# Copilot second review and rollout simplification

**Goal:** Address the second review of PR 6342 while making Copilot activation and upgrades predictable and preserving ordinary chat.

**Architecture:** Keep the native Docker Copilot SDK and its background work. Use one new default-off rollout, `copilot_conversations`; early admission belongs to that capability. Preserve the independent existing durable-turn, durable-job and cancellation controls. Remove active gateway foreground execution and unrelated scheduled-result posting. Preserve historical runtime identities and published database contracts.

**Basis:** TEAG-1411, the second review at f32560455b, and the user's instruction to implement the findings and simplify flags and deployment. Repository and Slack deployment research is retained in ignored evidence; operational instance facts do not become shipped defaults.

## Constraints

- Keep the user-owned `renat-test` branch and existing authored history. No force push, bare stash, shared-state migrations or dependency reinstall without coordination.
- Only Renat's configured Git identity authors new commits and public updates.
- No new runtime cloud dependency, secret source, environment configuration, public image fallback or customer-specific shipped content.
- Preserve published pilot migrations and repair semantics; use the existing renumber repair mechanism only for actual main conflicts. No downgrade by ignoring schema verification.
- Reuse existing test owners for reproduced bugs and security/concurrency boundaries. No broad local suite, no additional paid acceptance campaign.
- Only root commits the shared integration branch, updates generators and documentation, pushes and changes PR state.

## Task 0: Current main integration

- [x] Resolve the actual bee1c388 main conflicts. Keep context-clear, narrowed memory authority, follow-up merging and current upgrade preflight alongside native admission, steering and verified Stop evidence.
- [x] Union frame types and frozen repository contracts; regenerate both frame/OpenAPI snapshots and their TypeScript siblings.
- [x] Renumber the four branch revisions after main's 0496 head. Preserve bodies and missing-main-only repairs, including the published 0499 pilot.
- [x] Check one head, compilation, targeted conflict owners and smoke before committing the integration.

## Task A: Runtime and activation (single owner)

Files: shared chat manager, Kai provider, policy/early-admission/harness/runtime modules, startup, switch registry, admin configuration/layout, broker and chat API consumers; their existing owning tests.

- [x] Remove active gateway executor selection, broker routes, capacity configuration and new rollout. Retain a minimal typed historical-reference barrier; never reinterpret a protocol5/gateway reference as a Docker sandbox or clear it without verified termination.
- [x] Remove `chat_early_admission` as an independent rollout. New admissions require selected Docker/Copilot, `copilot_conversations` and existing prerequisites. Claude/Kai keep their ordinary send behavior. Existing admission receipts remain deduplicable, stoppable and drainable after rollout-off.
- [x] Remove the unrelated scheduled-result producer/flag from activation. Coordinate passive draining of historical jobs with Task B; preserve existing webhook/watch and Copilot background results.
- [x] Fix review2: confirmed user Stop remains a stopped/partial outcome, with a single durable proof anchor and no failed agent job or duplicate legacy empty answer. Keep genuine failures and unverified engine endings distinct.
- [x] Fix review3: restore ordinary-message availability on optional agent-post read failure, while preserving refusal where canonical Copilot result consumption is necessary.
- [x] Fix review4–5: read routed usage asynchronously once for routed turns; avoid redundant ledger work on done. Eliminate gateway resolver queries from ordinary provider hot paths.
- [x] Bound new admission polling and worker-binding reads to paths that need them (review7). Correct malformed retry responses and server-side tier-transition enforcement where demonstrated (review16).
- [x] Reject ungoverned batch forwarding at the broker boundary or record a narrowly justified separate disposition for the pre-existing path (review13).
- [x] Validate the complete proposed configuration before atomic admin save. Expose one Copilot capability with clear existing prerequisites; never silently override an explicitly disabled safety control. Reuse existing restart handling.

## Task B: State, privacy and delivery (single owner)

Files: affected repository pairs, Copilot background repository and background-run adapter, job delivery worker/repository, scheduled-result legacy consumer, run close producer if needed, routed usage/export repositories and existing PG owners. No edits to the shared manager or switch registry.

- [x] Fix review8: permanent chat/account deletion removes or anonymizes steering text and identifying bindings in the same transaction, without rewriting retained spend totals or orphaning executable authority. Cover existing published rows and concurrent result/update paths.
- [x] Fix review9: rollout/prerequisite-off pauses pending background result publication without dead-lettering or exhausting attempts. Re-enable resumes exactly-once publication; deleted/revoked destinations remain permanent refusals.
- [x] Remove unrelated scheduled-result posting from new work. Keep a bounded safe retirement/drain path for historical jobs until their presence is established; do not silently discard messages or receipts.
- [x] Batch per-turn cost/export lookups (review15) and define retention/anonymization for dispatch intents without falsifying known partial usage (review16).
- [x] Preserve factory dispatch, existing DuckDB/Postgres method parity and ledger prices. Add a schema revision only if essential, serially through root after integration.

## Task C: Web state and Stop (single owner)

Files: chat stream, session hook, reducer/model and existing chat tests. No API, manager, registry or generated-file edits.

- [x] Fix review10: Stop covers all tracked live turns, including eight pending plus one running, respecting the existing eight-ID API bound through bounded batching if that keeps the public contract simpler.
- [x] Fix review11: a queued admission must not trigger the dead-runner idle-pong heuristic. Preserve recovery for a genuinely ended/missing active execution.
- [x] Reproduce and fix review12: stale history responses cannot replace newer state; terminal status reconciliation retires lost-frame admission state without resubmitting paid work.
- [x] Fix demonstrated steering/unmount loops from review16; remove optional scheduled/gateway presentation only where its feature was removed, retaining native background cards and canonical links.
- [x] Preserve quiet common composer preparation/streaming outline, context-clear dividers, history and confirmed Stop after reopen. Run scoped UI review.

## Task D: Deployment and documentation (root)

Files: auto-upgrade/build helpers, private-base publisher/workflow, startup contract checks, deployment/migration/configuration/user docs, C4 and changelog.

- [x] Build on main's already-landed pre-migration guard and current native deployment tooling. Do not duplicate a second deploy mechanism or recreate external VMs as an upgrade shortcut.
- [x] Fix review1: refresh/check the matching apps-runner before accepting a gateway requiring its container-identity contract, including role-split and overridden sidecars. Keep identity verification.
- [x] Fix review6 and registry question: align publisher, Dockerfile default, operator override, credentials and consumers on one verified private distribution contract. Reuse the existing approved fleet delivery; do not copy images or change IAM implicitly.
- [x] A failed or incompatible sandbox build must not silently switch the gateway onto an unverified image. Retain the previous usable release or refuse adoption clearly.
- [x] Fix review14 documentation: schema changes happen on upgrade regardless of rollout flags. Record lock bounds, maintenance requirements and a concrete drain/receipt-retirement/schema-compatible rollback or roll-forward procedure. Preserve published DDL.
- [x] Document one activation patch, operator ownership, ordered renat-test then dev verification, and customer fleet release-channel boundaries from current sources. Define live-off and VM-restart behavior for queued questions and background work.
- [x] Remove stale switch claims, optional pilot/scheduled C4 components and contradictory on-prem/image guidance. Keep one changelog fragment and a complete disposition matrix for findings1–16 and questions1–8.

## Verification and delivery

- [x] Each worker reproduces its actual bug in an existing owner, implements the smallest correction and records exact checks and limits. Test deletion needs pruning evidence; no protected owner is dropped.
- [x] Root integrates independent patches, generates frame/OpenAPI/C4/catalogue outputs, runs sync-map and the smoke lane once on final content plus focused real-Postgres, runtime and web owners.
- [x] Independent runtime, parity/privacy, deployment and UI reviews examine the final delta. Fix new findings before publishing.
- [x] Verify the running app through the existing disposable-app workflow; retain evidence. Do not present earlier791 live inference as current-source proof or repeat the paid renat campaign.
- [ ] Update PR6342 and its review disposition, push as Renat, run pr-next-step and required CI. Seek independent review without bypassing the approval gate.
- [ ] After actual merge, verify release smoke and rollback status, preserve renat-test if auto-deleted, inspect actual dev adoption, activate using supported admin operations and complete the authorized live dev checks.
