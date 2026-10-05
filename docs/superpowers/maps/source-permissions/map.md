# Map: Source-native permissions in Agnes

## Destination

A reviewed spec (`docs/superpowers/specs/YYYY-MM-DD-source-native-permissions-design.md`)
plus a checked formal core (`formal/source_permissions/`, Lean + TLA+) for how Agnes
honours the permissions that live in each connected source — BigQuery, Snowflake,
Databricks Unity Catalog, SharePoint/OneDrive, Keboola, MCP — **at the finest
granularity each source has** (object, row, column, masked value, document item),
on **every** Agnes read surface and **every** derived artifact, never wider than the
source, failing closed. The spec is concrete enough for `superpowers:writing-plans`.

## Notes

- **Standing preference (user, 2026-09-30):** design for the *smallest* permission
  grain each source offers — row, column/cell, masking, single document — not table
  or collection level. A design that only works at a coarser grain is out of scope
  for the destination, not a phase-one simplification.
- **Standing preference (user, 2026-09-24):** "the most correct technical and
  security solution", not the cheapest. Agnes consumes permissions; the source stays
  the authority.
- Origin: TEAG-114 (a customer needs HR/audit users gated by BigQuery table and
  row-level security). Generalised on 2026-09-30 to every source.
- Evidence already gathered, reuse before re-measuring:
  - BQ sandbox in GCP project `zdenek-databricks` (personas, RLS with
    `SESSION_USER()`, policy tags, masking, authorized views, table-level IAM) —
    see ticket 19. Measured: RLS behind an authorized view is evaluated against the
    **querying** principal; `SELECT *` without fine-grained access fails, `EXCEPT`
    passes; `testIamPermissions` under the user's token matches table/dataset reach.
  - DuckDB secrets are shared by every connection to the same database file and by
    every cursor; only a fresh `:memory:` connection is isolated (ticket 11).
- Skills to consult: `agnes-rbac`, `agnes-connectors`, `agnes-orchestrator`,
  `agnes-conventions` (security reference). Existing formal models and their CI
  conventions: `formal/` (`EXPECT: violation` configs, action → `file:function`
  header), `.github/workflows/formal-models.yml`.
- Prior art worth copying: AWS Cedar (authorization spec in Lean + differential
  testing of the production engine against it); Databricks Genie / Snowflake Cortex
  Analyst (agent queries run under the end user's identity).
- People: Jiří Semmler / DMD (BigQuery policy tags on the Keboola platform side,
  `keboola/connection` RFC "Policy-tag propagation and visibility");
  padák + Martin Stružský (kbagent Lean/TLA+ pilot, keboola/cli#792/#793).

## Decisions so far

<!-- index only: one line per resolved ticket, then follow the link for detail -->

- [02 — What does Agnes already have to build on?](issues/02-existing-building-blocks.md) — MCP per-user OAuth (encrypted, fail-closed) + SharePoint ACL mirror + owner∩viewer intersections exist; every warehouse read runs as one shared identity on shared DuckDB connections; no single decision point.
- [03 — Which surfaces read or re-serve source data?](issues/03-read-surfaces-and-derived-artifacts.md) — 13 read surfaces with per-surface checks; digests, unified search, knowledge pull, corporate memory and collection-creator reach already escape the source ACL.
- [01 — Finest permission grain per source](issues/01-permission-primitives-per-source.md) — cell + masked value in BQ/Snowflake/UC, item in SharePoint, bucket in Keboola, opaque scope in MCP; every row/column rule is evaluated against the caller's session identity.
- [14 — What can be mirrored faithfully?](issues/14-mirror-fidelity.md) — object grants everywhere and SharePoint items: yes; Snowflake/UC row & column policies, custom masks, encrypted labels, MCP: passthrough only; a mirror's own service identity is silently filtered.
- [08 — How is a user's principal obtained per source?](issues/08-identity-bridge-research.md) — immutable keys: Google `sub` (+ email for BQ), Entra `(tid, oid)`, Snowflake `NAME`/`LOGIN_NAME` via SCIM, Databricks account id; Keboola has no per-person principal.
- [10 — Which delegated credential flows exist?](issues/10-delegated-credential-flows.md) — Google OAuth (`cloud-platform.read-only`; `bigquery.readonly` does not work; session control needs Trusted app for offline), Snowflake (External) OAuth, Databricks U2M, Graph delegated; none for Keboola.
- [18 — Per-user cost and quota](issues/18-cost-and-quota.md) — billing stays in a configured project/warehouse the user must be allowed to use; caches become per user; RLS tables are not BQ-cached.
- [21 — Audit for compliance](issues/21-audit-and-compliance.md) — only delegated credentials name the person in the source log; Agnes logs the source job id per read in every mode.
- [05 — Threat model](issues/05-threat-model.md) — protect users from each other, opt-in per source; agents/data apps read as the person they act for or under an admin-provided service account; trust in the connection's service identity is chosen per source (no trust ⇒ passthrough-only).
- [20 — Admin semantics](issues/20-admin-semantics.md) — admins read source data with their own source rights; god-mode is configuration-only.
- [04 — Enforcement mode](issues/04-enforcement-mode-per-connection.md) — chosen per connection with no default (passthrough / mirror / service); mirror auto-falls back to passthrough for tables with row/column rules; service keeps working but flags detected protection.
- [06 — Formal core (Lean)](issues/06-formal-core-authorize-lean.md) — three levels; decision = source ∩ Agnes grant ∩ Agnes policy, unknown ⇒ hidden; service account = own principal usable only when admin-granted, its outputs viewable by those allowed to use it; 16 theorems checked.
- [13 — Derived-artifact labels](issues/13-derived-artifact-labels.md) — provenance (object + rows/columns where computable) re-checked at every read; multi-source digests only for readers of every input; shared chats/memory show only what the viewer may see; pre-existing derived content regenerated on switch-on, hand-written content is authored input.
- [12 — Local copies](issues/12-local-copies-guarantee.md) — nothing protected is persisted off the server (no pull/snapshot/knowledge.duckdb); the user's own query results may be shown; old local copies deleted on next pull; uploaded session transcripts are an accepted, documented limit.
- [15 — Non-interactive principals](issues/15-non-interactive-principals.md) — runs act as their person or an admin-provided service account; expired token ⇒ fail + notify, never fall back; data apps: viewer token or service account; external delivery is the author's audited export.
- [17 — Failure and freshness](issues/17-failure-and-freshness.md) — passthrough failures deny; mirror uses last-known ACL with a warning up to a limit (24 h proposed), then denies; every refusal carries a structured why + next step.
- [09 — Identity model](issues/09-identity-bridge-model.md) — principal from the source's own token (or immutable Agnes sign-in id in mirror), never e-mail; transitive directory groups without prefix for mirror; Keboola via admin-assigned bucket tokens per group/person.
- [16 — Decision point](issues/16-decision-point-interface.md) — one data-access gateway that authorises and executes, guarded in CI; source ∩ Agnes grant ∩ Agnes policy; migrate live queries first; a source switches on only when all its readers go through the gateway.
- [11 — Execution isolation](issues/11-execution-isolation.md) — measured: today's shared-connection secret swap leaks (HR's 8 rows returned to the analyst; 1/60 under concurrency); use the source API under the user's token by default, a fresh `:memory:` DuckDB per request when DuckDB is needed; never pooled/shared.
- [07 — Formal dynamics (TLA+)](issues/07-formal-dynamics-tla.md) — gateway model checks clean in passthrough and mirror; shared credential slot, service fallback and build-time labels pinned as rejected (`EXPECT: violation`), session upload as the accepted limit; mutation-checked.
- [19 — Test harness](issues/19-test-harness.md) — BigQuery sandbox recorded (provision/teardown/expected matrix); e2e tests live with the gateway under `tests/e2e/source_permissions/`, gated by `AGNES_E2E_BQ_SANDBOX_PROJECT`; Snowflake/SharePoint sandboxes are per-source prerequisites.

## Not yet specified

- UX of a denied or partially-masked answer: how the user and the agent learn *why*
  something is missing, and whether a "request access" path exists.
- Cross-source joins where each side is enforced by a different identity.
- Conversation leakage: a chat or agent session whose context already holds rows one
  participant may see and another may not (shared chats, handoffs, delegation).
- Semantic layer / metrics: exposing a metric whose SQL touches restricted rows or
  columns (aggregates as an inference channel).
- Migration and rollout for instances that run today in shared-identity mode.
- Performance budget of per-user checks and per-user caches at fleet scale.

- Reading BigQuery as a person whose IdP is not Google and who has no Google account
  (Workforce Identity Federation): [ticket 22](issues/22-okta-workforce-identity-federation.md).

## Out of scope

- Agnes as the **authoring** master of source permissions (policies are authored in
  the source; Agnes never writes permissions back).
- Retroactively revoking data already copied to a user's laptop (DRM). The spec
  states the guarantee boundary instead (ticket 12).
