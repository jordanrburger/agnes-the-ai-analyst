# 06 — What is the exact semantics of `authorize`, stated as a Lean spec with proved properties?

Type: prototype
Status: resolved
Blocked by: —

## Question

Write the smallest-grain authorization model in Lean 4: principals (users, agents, data-app viewers, delegations), resources at cell grain (source object × row × column) and derived artifacts with provenance, the three layers (Agnes grant, source verdict, Agnes policy) and their intersection. Prove: never wider than the source; derived artifacts non-interfering with their inputs; intersections compose (agent, data app, delegation); unknown/stale ⇒ deny; revocation is monotone. The human reacts to the definitions — they are the requirement.

## Progress

2026-09-30: first draft in `formal/source_permissions/lean/` builds with Lean 4.34.1, 12 theorems, no `sorry` (axioms: `propext` only). Awaiting human review of the definitions (levels, three-layer meet, fail-closed `known`, `World.le`, `Art` provenance tree) before this resolves.

## Answer

Reviewed with the user, 2026-09-30; the spec is `formal/source_permissions/lean/SourcePermissions/Authorize.lean` (builds on Lean 4.34.1, 16 theorems, no `sorry`, axioms `propext` at most).

- **Levels:** three — `hidden < masked < clear`. Snowflake aggregation-only and projection-only grains are **not** modelled in Agnes; they are enforced by the source in passthrough mode.
- **Decision:** `authorize` = source verdict ∩ Agnes grant ∩ Agnes policy; unknown verdict ⇒ `hidden`.
- **Service accounts:** a service account is a principal with its own source verdict; a caller may run under it only if an admin made it available (`mayUse`), and the run sees exactly what the service account sees — a deliberate admin-granted widening (`runAs_requires_grant`, `runAs_is_service_verdict`).
- **Outputs:** an output records its producer; it is viewable by the producer, by anyone who could see every input (P7), and — for a service-account output — by anyone allowed to use that service account; there is no other release path (`output_within_producer`, `declassification_only_via_grant`).
- Build-time labels are unsound after the source tightens (`build_time_label_unsound`) — ticket 13 decides re-evaluation vs invalidation.
