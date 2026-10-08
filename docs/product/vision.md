# Agnes — product vision and design envelope

- **Status:** MVP draft — observed facts filled in, decisions open
- **Owner:** <product owner>
- **Last reviewed:** 2026-09-24 (review quarterly)
- **Tracking:** keboola/agnes-the-ai-analyst#2856

<!--
How to read this page.

The vision says what Agnes SHOULD be and for what scale. It decides between two
technically valid designs: the same feature is built differently for 10 data
apps than for 10 000, and an agent that does not know which one we want picks
at random.

Every section has two parts:
- "Observed" — what the repository shows today, with evidence. Written by
  agents from code and the maps listed at the bottom. Descriptive, not binding.
- "Decide" — numbered decisions (V1, V2, ...) only the product owner can make,
  each with options and a proposed default. Until a decision is made, its
  proposed default is NOT binding; an agent that depends on it stops and asks.

When a decision is made, replace its block with the resulting statement, keep
the "V" number, and link the ADR in docs/decisions/ if the decision is
architectural. The finished page should fit on two screens.
-->

## Order to decide in

Later decisions depend on earlier ones. Suggested sessions:

| Session | Decisions | Why first |
|---|---|---|
| 1 | V1 tenancy, V2 target customer, V3 primary user | Everything else is sized for someone |
| 2 | V4 design envelope, V5 deployment models | Turns "for whom" into numbers an agent can design against |
| 3 | V6 non-negotiables, V7 non-goals, V8 feature portfolio | Stops over- and under-engineering |
| 4 | V9 direction, V10 trade-off principles, V11 DuckDB app-state end | Sets the next 6–12 months |

---

## 1. Who Agnes is for

**Observed**

- One instance serves **one organization**; there is no tenant boundary in the
  schema and Agnes "is not a hardened multi-tenant platform" (`SECURITY.md:43-48`).
  Separation between customers is separate instances.
- Four user roles appear consistently (`docs/c4/model/model.dsl`, `README.md`):
  - **Analyst** — CLI + local DuckDB inside Claude Code (`agnes pull/query/push`); the macOS client wraps the CLI.
  - **Business user** — web chat, Slack, Telegram, hosted data apps.
  - **Administrator** — web `/admin`, CLI `agnes admin`, REST.
  - **External caller** — agent API (`/api/v1/agents/{slug}/responses`), MCP, PAT-authenticated.
- License is PolyForm Small Business 1.0.0: free use only for organizations with
  fewer than 100 people **and** under 1M USD prior-year revenue (2019 dollars, adjusted for inflation) (`LICENSE:35-37`);
  anyone larger needs a commercial license.
- Real deployments are far above that profile: `docs/DEPLOYMENT.md:61,81`
  records a 64-vCPU / ~250 GiB VM OOM-killed serving DuckDB queries, and an
  operator running six replicas by hand on it.

**Decide**

- **V1 — Tenancy.** Confirm "one organization per instance; many customers = many instances (fleet)" as a non-negotiable?
  - Options: (a) confirm; (b) plan for multi-tenant within 12 months.
  - *Proposed default:* (a). It is how the code, security model and infra already work; (b) would change almost every design.
- **V2 — Target customer.** Which organizations do we design for?
  - Options: (a) small businesses matching the license; (b) mid-size data teams (≈100–2 000 people) under commercial license; (c) enterprise.
  - *Proposed default:* (b). Observed deployments and features (SSO, RBAC, access policies, audit) point there; the license then describes the free tier, not the target. Confirm the license is intended.
- **V3 — Primary user.** When two roles' needs conflict, who wins?
  - Options: analyst in Claude Code; business user in chat; administrator/operator.
  - *Proposed default:* **needs a decision** — the repo invests heavily in all three (CLI distribution, chat/agents, admin console), and that is the root of scope sprawl.

## 2. Design envelope

**Observed**

| Dimension | What exists | Source | Kind |
|---|---|---|---|
| Deployment tiers | S = single process, 2 vCPU / 2 GB minimum; M = role-split api/gateway/worker + Postgres + Redis on one VM; L = multi-VM, object-store distribution | `docs/DEPLOYMENT.md:260`, `:1010`, `:1283` | design |
| Concurrent analysts | 50 (catalog/query mix, query p95 < 2 s over ≥10 M rows) | `docs/superpowers/specs/2026-07-16-three-plane-scalable-architecture.md:173` (Draft v2) | **target**, not measured |
| Concurrent chat sessions | 100 with a fake-agent runner, only a small real-sandbox sample (frame p95 < 500 ms); 3 per user | same spec `:177`; `app/chat/config.py:60` | target (not real-agent load); per-user cap is code |
| Concurrent downloads | 200 | same spec `:174` | target |
| Chat spend | 20 USD/day per sender (not per instance — instance spend scales with active users) | `app/chat/config.py:64-70` | code default |
| Data apps | per-app caps on tables, columns, rows per request, storage | `config/instance.yaml.example` (`data_apps`) | code default |
| Remote query cost | 5 GiB scan cap (BigQuery remote), 10 GiB per materialize | `CLAUDE.md`, instance config | code default |
| Largest real VM | 64 vCPU / ~250 GiB, OOM-killed; six replicas by hand | `docs/DEPLOYMENT.md:61,81` | observed incident |
| Load-test tooling | runner exists; one three-turn journey measured ≈1.20 USD | `docs/load-testing.md` | tooling |

No number exists anywhere for: users per instance, registered tables, total data
volume, largest supported table, data apps per instance, instances per fleet,
marketplace plugins, connected sources.

**Decide**

- **V4 — Envelope.** Fill each row as *observed today / design target / tested limit*. The design target is what new designs must fit; the tested limit is what we promise.

  | Dimension | Observed today | Design target | Tested limit |
  |---|---|---|---|
  | Named users per instance | ? | ? | — |
  | Concurrent analysts | ? | 50 (spec) | not measured |
  | Concurrent chat sessions | ? | 100 (spec) | not measured |
  | Registered tables | ? | ? | — |
  | Largest table (rows / bytes) | ? | ? | — |
  | Hosted data apps per instance | ? | ? | — |
  | Instances per fleet | ? | ? | — |
  | Connected sources per instance | ? | ? | — |

  *Proposed approach:* an agent fills "observed today" from fleet telemetry; you set the design target; "tested limit" stays empty until a load test proves it. A design above the target by 10× is over-engineering; below it is a bug.

## 3. Deployment and operators

**Observed**

- **Managed fleet:** per-customer GCP project, private infra repo pinning `infra/modules/customer-instance`, auto-upgrade from release channels (`docs/ONBOARDING.md`, `docs/DEPLOYMENT.md`, `docs/ecosystem-map.md`).
- **Self-host:** Docker Compose on Linux (`docs/on-prem-deployment.md`); operator owns TLS, backups, upgrades.
- **Local dev:** native uvicorn or Compose.
- App-state: DuckDB is the default; Postgres is recommended for production and is the only backend that grows (A3 ratchet, `CLAUDE.md`).
- Configuration today spans seven layers (`docs/planning/configuration-surface-map.md`); some changes need a VM reboot.

**Decide**

- **V5 — Supported deployment models and their priority.** When managed-fleet convenience and self-host simplicity conflict, which wins?
  - Options: (a) managed fleet first, self-host best-effort; (b) both first-class; (c) self-host first.
  - *Proposed default:* (a), stated explicitly, with self-host limited to documented Compose profiles.
  - Also decide: is any cloud other than GCP in scope for the next 12 months? Who is the operator we design for (Keboola ops, customer IT, a data engineer)?

## 4. Non-negotiables

**Observed** — principles already stated and partly enforced:

- One organization per instance (`SECURITY.md`).
- Agnes authorizes its own entities; the upstream credential is the real boundary for upstream systems (`docs/RBAC.md`).
- Every surface (web, Slack, Telegram, MCP, CLI, agent API) goes through the same RBAC, audit and credential brokering (`README.md`).
- An agent can never exceed its owner's grants ∩ its declared scope (`CLAUDE.md`, agent profiles).
- Postgres-first for app-state; no new DuckDB app-state surfaces (A3).
- New configuration changes take effect without restart (`CLAUDE.md`, not yet true for existing values).
- Nothing customer-specific ships in the image (`CLAUDE.md`).

**Decide**

- **V6 — Confirm, cut or add.** Which of the above are truly non-negotiable (a feature is rejected rather than bend them), and what is missing? Candidates to consider: data never leaves the customer's instance except to configured LLM providers; every agent action is attributable to a human; per-user row/column access where an access policy exists.

## 5. Non-goals

**Observed** — already stated somewhere:

- Multi-tenant SaaS (`SECURITY.md`).
- Pseudonymization key rotation (`docs/table-access-policies.md`).
- Chat message retention policy (`docs/observability.md`, deliberately out of scope).
- macOS client as an admin console (`clients/macos/README.md`).

**Decide**

- **V7 — Explicit non-goals for the next 12 months.** Candidates to confirm or reject: multi-tenancy; clouds other than GCP for the managed fleet; compliance certifications (SOC 2 / ISO) as a design driver; a public SaaS; supporting instances beyond the V4 design target; a general BI/dashboard product competing with existing BI tools. Each confirmed non-goal is one question an agent never has to ask.

## 6. Feature portfolio

**Observed** — core surfaces (always on) and optional ones (off by default, feature-flagged or behind a Compose profile), per `_review/capabilities.md` on branch `PADAK/security-review` and `CLAUDE.md`:

- Core: source registration and sync, catalog and SQL, RBAC and PATs, marketplace/store, agents and agent API, MCP, admin/audit/observability.
- Optional: table access policies, hosted data apps, session analysis and clustering, corporate memory, Slack/Telegram bots, Databricks/Snowflake/SharePoint connectors, DuckLake, Unity Catalog attach. A Teams bot exists only partially (signature verification, no route).

**Decide**

- **V8 — For each optional feature: strategic, experimental or candidate for removal?**
  - *Proposed approach:* an agent produces the list with usage signals (enabled on how many instances, last change); you mark each. "Experimental" features get a review date; "removal" features stop receiving new work. Unused half-built surfaces are anti-patterns agents copy.

## 7. Direction (next 6–12 months)

**Observed** — main investment themes in the last two months (`CHANGELOG.md`, `docs/superpowers/specs/`): data apps (viewer identity, sharing, app-owned tables); agent operations and agent builder; session analysis; horizontal scaling (three-plane architecture, Postgres app-state); semantic layer; issue reporting with support-tracker sync; web frontend contracts.

**Decide**

- **V9 — Two or three outcomes, ranked**, each with an observable "done" (not a feature list). Everything not on the list is maintenance.

## 8. Trade-off principles

**Decide**

- **V10 — Ranked principles for when goals collide.** Candidates: simple over configurable; one way to do a thing over flexibility; operator effort over developer effort; safe default over feature completeness; delete over maintain. Rank them; an agent applies them in order.
- **V11 — End of the DuckDB app-state backend.** It is frozen but maintained (~65 repository pairs), which doubles the patterns every agent sees. Options: (a) set a removal date; (b) keep indefinitely for small self-host. *Proposed default:* (a), aligned with V5.

## 9. Open questions

Product questions not yet answered. An agent that hits one stops and asks the owner.

- All V-decisions above until resolved.

---

## Where "Observed" comes from

The vision is normative; these maps are descriptive. They should be generated
from the code, dated, cite evidence for every claim, and be regenerated by the
gardening agent (#2856) so drift between reality and this page is visible.

| Map | What it describes | State |
|---|---|---|
| `_review/codemap.md` (branch `PADAK/security-review`) | entry points, trust boundaries, sensitive sinks | generated 2026-08-26, not on `main` |
| `_review/capabilities.md` (same branch) | business capabilities × surfaces (API, CLI, MCP, UI, jobs, docs, tests) | generated 2026-08-26, not on `main` |
| `docs/planning/configuration-surface-map.md` | configuration layers and precedence | hand-written, 2026-09 |
| `docs/ecosystem-map.md` | repos and tiers around the product | hand-written |
| `docs/c4/` | system context, containers, components | hand-written model; the macOS client and Teams bot are missing |
