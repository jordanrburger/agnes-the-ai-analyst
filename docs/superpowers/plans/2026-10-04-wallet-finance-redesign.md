# Wallet Finance Page Redesign (R1 + R2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. For parallel execution use `/agnes-build`: the implementation waves, the acceptance gates and the file-ownership table below are the decomposition.

**Goal:** Turn `/wallet` from a single tabbed page into a finance workspace with a URL per section and per purchase, readable identities, honest money definitions dated by the chain, a reconciliation view, complete records and exports, a containment contract on every control, and separate read access for a controller (R1); then an attention queue, trends, detail pages, agent assistance, notification settings, QR funding and the purchased-access workspace (R2).

**Architecture:** The backend dates cash by the block that moved it (keeping the recording time beside it), adds lifecycle and attribution columns written by the existing `wallet` repository, and gains one Postgres-only read-model repository (`wallet_finance`) whose current figures come from one snapshot and whose historical cash figures are kept apart from current exposure. Pure modules hold attention items (a union of live conditions and persisted notices), delivery outcome and cursors. Router modules: `wallet_finance.py`, `wallet_mandates.py`, new `wallet_reports.py`, new `wallet_notice_settings.py`. Every new read is REST + CLI + MCP; every new write is REST + CLI, human-only, never MCP. The SPA splits `/wallet` into file routes under `web/src/routes/wallet/`; each route renders a `patterns` archetype at its root and shares wallet header props, navigation, banners, a per-area API layer and a formatting/identity kit.

**Tech Stack:** FastAPI + Pydantic, SQLAlchemy 2 + Alembic (Postgres only), Typer CLI, MCP foundation tools, React + TanStack Router/Query (`web/`), vitest, Playwright gates.

**Spec (binding):** the approved fix list `final.md` (R1 items 1-15, R2 list) with its analysis `astra1.md`, `astra2.md`, the owner summary `synthesis.md`, and the plan review `plan-astra.md` (15 findings, all applied), in the planning scratchpad `wallet/ux/`. Builds on `docs/superpowers/plans/2026-10-03-wallet-finance-page.md` and, for Tasks 39 and 41, `docs/superpowers/plans/2026-10-04-wallet-shared-access.md` (branch `claude/wallet-shared-access-impl`). Controller ruling: the shared-access PR ships its own minimal Access tab on the current page; Task 39 later folds it into this IA.

## Global Constraints

- Postgres-only app-state. One Alembic revision `0189_wallet_finance_controls` with `down_revision = "0187_artifact_form_responses"` (0188 stays reserved for shared access and is not a dependency); appended to `migrations/shipped_revision_ids.txt`; models in `src/models/wallet.py`. If 0188 is on `main` when this integrates, the second migration to land is re-pointed serially so there is one head. New repository `src/repositories/wallet_finance_pg.py` registered PG-only as `"wallet_finance"`, reached only through `wallet_finance_repo()`. No DuckDB module, no `src/db.py` step. On DuckDB every new route answers the typed `501 requires_postgres_backend`.
- No comments in added or changed lines, in any language. The why goes in the PR description.
- Money is `int` USDC atomic units below the API boundary and exact USD decimal strings at it, converted only in `src/wallet/units.py`. No `float`. The UI never rounds: `0.000001` shows as `$0.000001`.
- Unavailable is never zero: a figure that cannot be computed is `null` in the API and "Unknown" with the reason in the UI. A day without purchases is a real zero.
- Three dates, never mixed: **reservation date** (`wallet_purchases.reserved_at`) for Overview "settled today/month" and allowance and mandate usage (the limits' basis); **chain date** (`wallet_journal.occurred_at` = block time of the chain event) for cash and reconciliation; **recording date** (`wallet_journal.recorded_at`) only as provenance. Journal rows written before this change carry `time_basis = 'recorded'` and are counted and disclosed in every period report. All periods are UTC; every period response carries `"timezone": "UTC"` and `as_of`.
- Current figures (ledger balance, pending, signed subset, available) come from one repository call in one snapshot; historical period cash never subtracts current pending. A live chain balance is shown with its own observation time and the reconciliation lag (`scan_checked_at`, last reconciled block).
- Identity: every person or agent the API returns is a `PersonRef {id, name, email, deleted}` or `AgentRef {id, name, deleted}` resolved by SQL join at read time; a missing row gives `deleted: true` with the stable id; a rename shows the new name with the same id. The UI shows the name first and the id on demand.
- Access: finance reads and exports require `require_any_resource_access(ResourceType.WALLET, ("default", "finance-read"))`, which decides through `has_resource_access` per id and so keeps the restricted-principal semantics of `can_access_session` (Task 11); controls require `require_human_credential` + `require_resource_access(ResourceType.WALLET, "default")`. Admins pass both. No finance control is an MCP tool, and an HTTP authorization matrix proves agents cannot reach any control over REST (Tasks 14, 32).
- Every control mutation (wallet freeze/unfreeze, resume-scan, allowance set/freeze, mandate revoke on both the finance and the owner path, merchant status, notice acknowledge/resolve) returns `{before, after}` read under the row lock plus `exposure_before` and `exposure` (after), each read outside the lock with its own `as_of`, with a check that the controlled row did not change between the mutation and the after-read and is audited through `src/wallet/control_audit.py::log_control_change` with actor, time, reason and before/after; every action string is in `src/audit_events.py` `CATALOG`.
- Settings are `wallet:` keys read with `get_value("wallet", key, default=...)` inside the function that uses them and declared in `_KNOWN_FIELDS["wallet"]` of `app/api/admin.py`. New keys: `reconciliation_stale_minutes` 30, `attention_window_days` 7. Reused: `low_balance_usd` "10", `unresolved_alert_minutes` 15 (a signed purchase older than this is **overdue settlement**). No environment variable, switch, Terraform or Secret Manager entry. Email reuses the existing SMTP sender (`send_user_email`, `smtp_configured`).
- Every new route: Pydantic `response_model`, audit posture in `src/audit_posture.py`, an entry in the triple-surface map `tests/test_documentation_api_triple_surface.py` (`_COHORT` for reads, `_EXEMPT` pointing at the CONTRIBUTING.md human-only spending-authority paragraph for writes), smoke `COVERED_ROUTES`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`; no verb segment in any path; typed error codes in `detail.code`.
- Untrusted text: `purpose`, `url`, `expected_deliverable`, merchant `display_name`/`operator_claim`/origin, refusal text, notice title/message/payload, and every server-rendered `title`/`detail`/`action_href` is rendered as plain text, never markdown or HTML, never interpolated into an agent prompt, and named untrusted in every MCP docstring that returns it.
- UI copy uses glossary words (Task 1). Merchant status shows as "Standard limits" (`observed`), "Custom limits" (`promoted`), "Blocked" (`blocked`); the action is "Set merchant limits". HTTP status codes appear only in a purchase's technical details.
- Frontend: each wallet route renders `IndexPage`, `DetailPage` or `FormPage` imported from `web/src/patterns` at its root (the archetype guard); wallet chrome is shared as props and child components, never as a wrapper component at the root. `legacy: false` pages get no `/_legacy` registration. `--ds-*` tokens only; no new dependency except `qrcode-generator` (Task 37). Search params use a hand-written `validateSearch` that drops unknown keys **and** validates the values it keeps. `web/src/routeTree.gen.ts` is generated and committed only by the wave's page-registration task (3, 25, 40, 39).
- Each task adds its own `changelog.d/wallet-<task-slug>.md` fragment; shape changes to the experimental wallet endpoints are `### Changed` with `**BREAKING**`, and CLI and MCP change in the same release.
- Tests: `shared_app` / `seeded_app`; Postgres tests under `tests/db_pg/`. Backend builders run their own files and `--lane impacted` (venv activated). Frontend builders run `pnpm --dir web test -- <their files>` and `pnpm --dir web lint`; `typecheck`, `build` and the Playwright gates run at the acceptance gate, because a wave's areas move to a regenerated schema together.

## Review Focus

1. **Unavailable shown as zero:** a chain read failure, a wallet without journal entries, or a historical period shows "Unknown" with the reason; available-to-spend is `null` without a ledger. Task 6b `test_snapshot_without_journal_is_null`, Task 10 `test_current_chain_unknown_difference_null`, Task 16 `shows the balance as unknown and keeps ledger-based available`, Task 19 `shows the difference as unknown when the chain balance is unknown`.
2. **Three dates across an outage:** reserved on D1, settled on chain on D2, ingested on D3 lands in D1 for usage, D2 for cash, and records D3 as recording time. Task 5 `test_three_dates_reservation_chain_ingestion` (through a reconcile run with a fake chain), Task 6b `test_bridge_counts_cross_midnight_purchase_once`.
3. **Inconsistent snapshots:** a settlement committing between two reads never shows a purchase both pending and in the ledger. Task 6b `test_snapshot_consistent_under_concurrent_settlement` (synchronized threads).
4. **Renamed or deleted people and agents:** history and exports keep the stable id; a rename shows the new name; a deletion shows "Deleted". Task 6a `test_deleted_user_and_agent_keep_ids`, Task 8b `test_renamed_user_new_name_same_id_in_page_and_export`, Task 4 `PersonName shows a deleted user with the id`.
5. **Complete and stable records:** ties across page boundaries neither duplicate nor skip; a cursor reused under other filters is refused; the CSV export streams past 1000 rows from one snapshot while a settlement commits. Task 6a `test_cursor_ties_neither_duplicate_nor_skip`, Task 7 `test_cursor_bound_to_filters`, Task 8b `test_csv_snapshot_ignores_settlement_during_export`.

---

## Rulings made by this plan

1. **Controller access** is a second grantable item `finance-read` of `ResourceType.WALLET` (no migration): reads and exports only, `can_control: false`, not a grant-based notice recipient.
2. **Identity** is resolved by SQL join at read time; renames show the new name, deletions keep the id.
3. **Cash is dated by the chain.** Chain events store their block time; journal postings for top-ups, settlements and unexplained outflows take `occurred_at` from it and `recorded_at` from the clock. Older rows keep their recording time as `occurred_at` with `time_basis='recorded'`, disclosed as a count per period.
4. **One snapshot for current figures:** `finance_snapshot()` returns ledger balance, pending, signed subset, available, coverage and `as_of` from one `REPEATABLE READ` transaction; `available = ledger − pending`, `null` without journal entries. Historical period cash (`period_cash()`) is a separate result with nullable opening/closing and no pending.
5. **Lifecycle timestamps are stored from now on:** `signed_at`, `first_sent_at`, `last_sent_at`. A timeline event without a stored time is returned with `at: null` ("time not recorded"); nothing is reconstructed from `updated_at`.
6. **Delivery Outcome** depends only on whether and how the Merchant answered: `response_received` (2xx, including an empty 204), `merchant_error` (non-2xx), `no_response` (sent, no status: transport failure), `not_sent`. Body retention is reported separately (`body_retained`, `body_bytes`, `truncated`). Never "success"; "released" is not a refund.
7. **Cursors** are base64url keyset positions bound to sort, order and a hash of the filters; a mismatch or malformed cursor is `422 invalid_cursor`. They promise strict validation, not tamper-proofing: an edited but well-formed position only moves the page, and every read is permission-checked. A response says `last_page: true` when paging is exhausted; completeness of a dataset is claimed only by the uncapped export, which streams from one snapshot with `as_of`.
8. **Containment results:** every control returns before/after and the scope's Remaining Exposure after the action; the UI shows exposure before (from `GET /finance/exposure`) and after (from the result), then refreshes affected queries. Reasons are required to freeze the wallet, freeze a person, block a merchant and revoke a mandate on the finance path; the owner's existing `DELETE /api/v1/wallet/mandates/{id}` stays for Funding Users with an optional `reason` query parameter and the same before/after audit.
9. **Mandate usage follows enforcement:** `period='monthly'` mandates report the current UTC month (`usage_window` with bounds), `period='none'` lifetime; effective limits also list the allowance, merchant limits (applied per merchant at purchase time) and wallet availability.
10. **Two people searches:** `GET /api/v1/wallet/people` (managers; the active human directory including the caller, for assigning allowances) and `GET /api/v1/wallet/finance/funding-users` (readers; only people who hold an allowance or funded a purchase, for filtering records). Neither reuses the artifact picker's caller exclusion.
11. **Attention items** are a discriminated union: `live` conditions (computed now, keyed `<kind>:<entity_type>:<entity_id>`, not acknowledgeable, gone when the condition ends) and `notice` items (persisted, keyed `notice:<id>`, with `notice_id` and workflow fields). Both carry `incident_key`; the queue groups notices under the live condition with the same key, so acknowledging or resolving a notice never hides an ongoing condition or touches another incident's notices.
12. **Merchant and person detail pages (R2)** are composed client-side from list endpoints with filters; only a mandate and a notice get a detail endpoint.
13. **Notification settings (R2)** are per person: email `all`, `urgent` (`wallet.scan_halted`, `wallet.outflow_unexplained`, `wallet.rpc_mismatch`, `wallet.low_balance`, `purchase.unresolved`) or `none`. They filter notices the person is already eligible for; the response states eligibility and whether email is available on this instance; delivery reads the preference at each attempt.
14. **Agent assistance (R2)** is a link to `/chat?q=` (the existing prefill, never auto-sent), shown only when `can_chat`. Prompts are built only from validated ids (`^[A-Za-z0-9_-]{1,64}$`), ISO dates, known enums and record types; any invalid value drops the link. A `wallet_notice` read tool lets the agent fetch the notice it is asked to explain.
15. **QR funding** encodes the plain wallet address only, next to the network and asset warning.
16. **Gates are separate from waves:** implementation waves are where builders work in parallel; acceptance gates run after the registration that precedes them. A backend contract gate (Python guards) follows each backend registration; the integrated acceptance gate (backend + schema + frontend + Playwright gates) follows the frontend wave that adopts the regenerated schema.
17. **Shared access before R1:** if `claude/wallet-shared-access-impl` merges before the R1 acceptance gate, Task 41 carries its minimal Access tab into `/wallet/access` and adds `revoke_access` containment, so visibility and revocation never disappear; otherwise Task 41 is skipped and Task 39 does the whole workspace later.

---

## Implementation waves and acceptance gates

| Step | Tasks (parallel unless marked) | Depends on |
|---|---|---|
| W0 | 1 Glossary · 2 Migration · 3 SPA scaffold · 4 UI kit | — |
| W1 | 5 Chain dates + attribution · 6a → 6b → 6c Read model (one owner, sequential) · 7 Pure semantics · 11 Finance Reader access | 5, 6a → 2 |
| W2 | 8a → 8b → 8c Finance API (one owner, sequential) · 9 Allowances/mandates/people API · 10 Reports API · 12 CLI · 13 MCP | 8, 9 → 5, 6c, 7, 11; 10 → 6b, 7, 11; 12, 13 → Interfaces of 8-10 |
| W3 | 14 R1 backend registration + authorization matrix | 8-13 |
| **Gate A** | backend contract (Python) | 14 |
| W4a | 15 Shell v2, shared APIs, fixtures, FundingGuidance | Gate A, 3, 4 |
| W4b | 16 Overview · 17 Purchases · 18 Purchase detail · 19 Reconciliation · 20 Allowances · 21 Mandates · 22 Merchants · 23 Notices · 24 Settings · 41 Access carry-over (conditional) | 15 |
| W4c | 25 R1 page registration (owns `routeTree.gen.ts`) | W4b |
| **Gate B** | R1 integrated acceptance | 25 |
| W5 | 26 R1 user docs | Gate B → R1 PR |
| W6 | 27 Notice queue + settings API · 28 Trend/top API · 29 Mandate detail API · 30 CLI R2 · 31 MCP R2 · 34 Agent assist | R1 merged; 34 → 13, 17, 23 |
| W7 | 32 R2 backend registration + matrix extension | 27-31 |
| **Gate C** | backend contract (Python) | 32 |
| W8a | 33 Overview workspace · 35 Detail pages · 37 Notification settings + QR | Gate C, 34 |
| W8b | 36 Allowance utilisation | 35 |
| W8c | 40 R2 page registration (owns `routeTree.gen.ts`) | W8a, W8b |
| **Gate D** | R2 integrated acceptance | 40 |
| W9 | 38 R2 user docs | Gate D → R2 PR |
| W10 | 39 `/wallet/access` workspace, then **Gate E** | shared access merged, 38 |

**Backend contract gate (A, C):** `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_audit_declared_actions.py tests/test_documentation_api_triple_surface.py tests/test_openapi_snapshot.py tests/test_api_response_typing_ratchet.py tests/test_api_docs_coverage.py tests/test_api_design_rules.py tests/test_route_auth_guard.py tests/test_mcp_tool_parity.py tests/test_changelog_integrity.py -q`; `.venv/bin/pytest tests/db_pg -k wallet -q`; `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q`. The frontend is expected not to typecheck against the regenerated schema until the next acceptance gate.

**Integrated acceptance gate (B, D, E):** the backend contract gate plus `.venv/bin/pytest tests/test_spa_shell.py tests/test_spa_role_parity.py tests/test_web_guide_skill_sync.py tests/test_user_docs.py -q`; `pnpm --dir web gen:api` leaves no diff; `pnpm --dir web check`; `pnpm --dir web gates` (parity, structure, a11y). A gate failure is fixed by the owner of the failing file before the next wave starts.

## File ownership

One owner per file per step; an empty cell means nobody edits it there.

| File | W0 | W1 | W2 | W3 | W4a | W4b | W4c | W5 | W6 | W7 | W8a | W8b | W8c | W9 | W10 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `GLOSSARY.md` | 1 | | | | | | | | | | | | | | |
| `migrations/versions/0189_wallet_finance_controls.py`, `src/models/wallet.py`, `migrations/shipped_revision_ids.txt` | 2 | | | | | | | | | | | | | | |
| `src/repositories/wallet_pg.py`, `src/wallet/control_audit.py`, `src/wallet/chain.py`, `src/wallet/reconcile.py` | | 5 | | | | | | | 27 (`wallet_pg.py` only) | | | | | | |
| `src/repositories/wallet_finance_pg.py`, `src/repositories/__init__.py` | | 6a-6c | | | | | | | 28 | | | | | | |
| `src/wallet/attention.py`, `src/wallet/purchase_semantics.py`, `src/wallet/cursor.py`, `app/api/wallet_refs.py` | | 7 | | | | | | | 27 (`attention.py`, `wallet_refs.py`) | | | | | | |
| `app/resource_types.py`, `app/auth/access.py` | | 11 | | | | | | | | | | | | | |
| `app/api/wallet_finance.py` | | 5 (call sites) | 8a-8c | | | | | | 27 | | | | | | |
| `app/api/wallet_mandates.py` | | 5 (call sites) | 9 | | | | | | 29 | | | | | | |
| `app/api/wallet_reports.py` | | | 10 | | | | | | 28 | | | | | | |
| `app/main.py` | | | 10 | | | | | | | 32 | | | | | |
| `app/api/wallet_notice_settings.py`, `src/wallet/notices.py` | | | | | | | | | 27 | | | | | | |
| `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py` | | | 12 | | | | | | 30 | | | | | | |
| `app/api/mcp/foundation_tools.py`, `tests/test_mcp_wallet_finance_tools.py` | | | 13 | | | | | | 31 | | | | | | |
| `src/audit_events.py`, triple map, `tests/db_pg/test_endpoints_smoke.py`, parity sweeps, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, `app/api/admin.py`, `config/instance.yaml.example`, `tests/db_pg/test_wallet_authz_matrix_pg.py` | | | | 14 | | | | | | 32 | | | | | |
| `src/audit_posture.py` | 3 | | | 14 | | | 25 | | | 32 | | | 40 | | 39 |
| `web/spa-routes.json`, `app/web/spa.py`, `web/gates/pages.json`, `web/src/routeTree.gen.ts`, web-guide skill Wallet page | 3 | | | | | | 25 | | | | | | 40 | | 39 |
| deleted: `web/src/routes/wallet.tsx`, `wallet.test.tsx`, `features/wallet/{api,types}.ts`, `WalletTabs.tsx` | 3 | | | | | | | | | | | | | | |
| `web/src/features/wallet/shell/*`, `features/wallet/testing/*`, `features/wallet/api/{client,exposure,people,fundingUsers}.ts`, `features/wallet/overview/FundingGuidance.tsx` | 3 | | | | 15 | | 25 (`shell/nav.ts`, only with Task 41) | | | | 37 (`FundingGuidance.tsx`) | | | | 39 (`shell/nav.ts`) |
| `web/src/features/wallet/ui/*` | 4 | | | | 15 (`Identity.tsx` schema types) | | | | | | 35 (`Identity.tsx` links) | | | | 39 (`ContainmentDialog.tsx`) |
| `web/src/routes/wallet/index.tsx`, `features/wallet/overview/*` (not FundingGuidance), `api/overview.ts` | 3 | | | | | 16 | | | | | 33 | | | | |
| `web/src/routes/wallet/purchases/index.tsx`, `features/wallet/purchases/*`, `api/purchases.ts` | 3 | | | | | 17 | | | 34 (route header action) | | | | | | |
| `web/src/routes/wallet/purchases/$purchase_id.tsx`, `features/wallet/purchase-detail/*` | | | | | | 18 | | | | | | | | | |
| `web/src/routes/wallet/reconciliation.tsx`, `features/wallet/reconciliation/*`, `api/reconciliation.ts` | | | | | | 19 | | | | | | | | | |
| `web/src/routes/wallet/allowances/index.tsx`, `features/wallet/allowances/*`, `api/allowances.ts` | 3 | | | | | 20 | | | | | | 36 | | | |
| `web/src/routes/wallet/mandates/index.tsx`, `features/wallet/mandates/*`, `api/mandates.ts` | | | | | | 21 | | | | | | | | | |
| `web/src/routes/wallet/merchants/index.tsx`, `features/wallet/merchants/*`, `api/merchants.ts` | 3 | | | | | 22 | | | | | | | | | |
| `web/src/routes/wallet/notices.tsx`, `features/wallet/notices/*`, `api/notices.ts` | 3 | | | | | 23 | | | 34 (row action) | | | | | | |
| `web/src/routes/wallet/settings.tsx`, `features/wallet/settings/*`, `api/controls.ts`, `api/noticeSettings.ts` | 3 | | | | | 24 | | | | | 37 | | | | |
| `web/src/routes/wallet/access.tsx`, `features/wallet/access/*`, `api/access.ts` | | | | | | 41 (conditional) | | | | | | | | | 39 |
| `web/src/features/wallet/assist/*` | | | | | | | | | 34 | | | | | | |
| `web/src/routes/wallet/{allowances/$user_id,merchants/$merchant_id,mandates/$mandate_id}.tsx`, `features/wallet/detail/*` | | | | | | | | | | | 35 | | | | |
| `web/package.json`, `web/pnpm-lock.yaml` | | | | | | | | | | | 37 | | | | |
| `app/user_docs/agent-wallet.md` | | | | | | | | 26 | | | | | | 38 | 39 |
| `changelog.d/wallet-<slug>.md` | every task its own file | | | | | | | | | | | | | | |

---

### Task 1: Domain language

**Files:**
- Modify: `GLOSSARY.md` (`## Agent Wallet`)

**Interfaces:**
- Produces, each with `_Avoid_:`: **Pending Purchases** (reserved or signed Wallet Purchases not yet settled or released; signed ones are a subset; avoid "outstanding"), **Payment State**, **Delivery Outcome** (what the Merchant answered, independent of payment and of whether the body is kept; avoid "success"), **Wallet Reconciliation** (opening + deposits − settled outflows − unexplained outflows ± adjustments = closing, dated by the chain, compared with the chain balance), **Wallet Notice** (a persisted alert a person acknowledges and resolves), **Live Condition** (an ongoing state the wallet detects now, which ends by itself), **Finance Reader**, **Remaining Exposure** (pending money a control does not stop).

- [ ] **Step 1:** Load the `agnes-domain-language` skill; test each term against two Review Focus cases; write the entries.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance terms in the glossary`.

### Task 2: Migration

**Files:**
- Create: `migrations/versions/0189_wallet_finance_controls.py` (`revision = "0189_wallet_finance_controls"`, `down_revision = "0187_artifact_form_responses"`)
- Modify: `src/models/wallet.py`, `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_wallet_finance_controls_migration.py`

**Interfaces:**
- Produces nullable columns without foreign keys: `wallets.status_changed_by`, `status_changed_at`, `status_reason`, `scan_checked_at`; `wallet_allowances.frozen_by`, `frozen_at`, `frozen_reason`; `spending_mandates.revoked_at`, `revoke_reason`; `merchants.status_changed_by`, `status_changed_at`; `wallet_purchases.signed_at`, `first_sent_at`, `last_sent_at`; `wallet_chain_events.block_time`; `wallet_notices.acknowledged_by`, `acknowledged_at`, `resolved_by`, `resolved_at`, `resolution_note`. `wallet_journal.recorded_at` (NOT NULL, default now; backfilled from `occurred_at`) and `wallet_journal.time_basis` (NOT NULL, `CHECK IN ('chain','recorded')`, backfilled `'recorded'`, default `'recorded'`). New table `wallet_notice_settings (user_id PK, email_mode TEXT NOT NULL CHECK IN ('all','urgent','none'), updated_at)`. Indexes `wallet_purchases (reserved_at DESC, id DESC)`, `(amount_atomic DESC, id DESC)`, `wallet_journal (account, occurred_at, id)`.

- [ ] **Step 1: Write the failing tests:** `test_upgrade_from_0187_adds_columns`, `test_existing_journal_rows_backfilled_as_recorded`, `test_notice_settings_mode_check`, `test_downgrade_round_trip`, `test_single_alembic_head`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_controls_migration.py -q` → FAIL.
- [ ] **Step 3:** Write the revision and model fields.
- [ ] **Step 4:** Same command plus the shipped-revision guard → PASS.
- [ ] **Step 5:** Commit `feat(wallet): chain dates, lifecycle, attribution and notice workflow columns`.

### Task 3: SPA scaffold — a URL per section

**Files:**
- Delete: `web/src/routes/wallet.tsx`, `web/src/routes/wallet.test.tsx`, `web/src/features/wallet/api.ts`, `web/src/features/wallet/types.ts`, `web/src/features/wallet/WalletTabs.tsx`
- Create: `web/src/routes/wallet/index.tsx`, `wallet/purchases/index.tsx`, `wallet/merchants/index.tsx`, `wallet/allowances/index.tsx`, `wallet/notices.tsx`, `wallet/settings.tsx`, each with a `.test.tsx`; `web/src/features/wallet/shell/header.ts`, `shell/WalletNav.tsx`, `shell/nav.ts`, `shell/WalletBanners.tsx`, `shell/useWalletOverview.ts`; `web/src/features/wallet/api/client.ts`, `api/overview.ts`, `api/purchases.ts`, `api/merchants.ts`, `api/allowances.ts`, `api/notices.ts`, `api/controls.ts`; `web/src/features/wallet/testing/harness.tsx`, `testing/fixtures.ts`; existing panels moved into `features/wallet/<area>/`
- Modify: `web/spa-routes.json`, `src/audit_posture.py` (page GETs only), `web/gates/pages.json`, `web/src/routeTree.gen.ts`, the web-guide skill's Wallet page

**Interfaces:**
- Produces: `walletHeader(section: WalletSection): PageHeaderProps` (eyebrow "Finance", title "Agent Wallet", section subtitle); `WALLET_SECTIONS` in `shell/nav.ts` (Overview, Purchases, Reconciliation, Allowances, Mandates, Merchants, Notices, Settings, with paths); `<WalletNav current={section} />` (links, `aria-current="page"`); `<WalletBanners overview />` for the `notice` slot; `useWalletOverview()`. Each route renders `<IndexPage header={walletHeader(s)} tabs={<WalletNav current={s} />} notice={<WalletBanners … />} …>` directly. Each `api/<area>.ts` exports `<area>Keys` and `<area>Api(api: ApiClient)`; `client.ts` exports `call<T>`. Harness: `stubFetch()`, `handle(method, path, fn)`, `requests`, `renderAt(path)`, `json(body, status)`.
- spa-routes entries `/wallet`, `/wallet/purchases`, `/wallet/merchants`, `/wallet/allowances`, `/wallet/notices`, `/wallet/settings`: `spa: true, chrome: "app", access: "wallet", admin: false, legacy: false`; no `/_legacy` posture.

- [ ] **Step 1: Write the failing tests:** move every `wallet.test.tsx` case into its section's route test, unchanged except the entry path; add `each section has its own URL`, `nav marks the current section`, `a deep link opens that section`.
- [ ] **Step 2:** Run `pnpm --dir web test -- wallet` → FAIL.
- [ ] **Step 3:** Implement; `/wallet/settings` hosts the former Security panel; generate `routeTree.gen.ts`.
- [ ] **Step 4:** Run `pnpm --dir web check` (incl. `archetype-guard.test.ts`) and `.venv/bin/pytest tests/test_spa_shell.py tests/test_audit_read_posture.py tests/test_web_guide_skill_sync.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): a URL for each wallet section`.

### Task 4: Shared formatting and identity kit

**Files:**
- Create: `web/src/features/wallet/ui/money.ts`, `ui/Identity.tsx`, `ui/AsOf.tsx`, `ui/Address.tsx`, `ui/MetricLabel.tsx`, `ui/definitions.ts`, `ui/ContainmentDialog.tsx`, `ui/ControlResult.tsx`, `ui/states.ts`
- Test: `web/src/features/wallet/ui/ui.test.tsx`

**Interfaces:**
- Produces: `money(usd: string | null | undefined): string` (verbatim, `null` → "Unknown"); `<PersonName person />`, `<AgentName agent />` (name, else email, else "Deleted user · <id>", id copyable); `<AsOf at timezone="UTC" />`; `<Address value network? />` (shortened, copy, explorer link when known); `<MetricLabel id={MetricId} />` with `METRIC_DEFINITIONS: Record<MetricId, {label, definition, basis: 'reservation'|'chain'|'live'|'ledger', anchor}>` for `balance`, `available`, `pending`, `signed_pending`, `settled_today`, `settled_month`, `reconciliation`, `mandate_remaining`, `allowance_used`; `PAYMENT_STATE_TEXT`, `DELIVERY_OUTCOME_TEXT`, `MERCHANT_STATUS_TEXT`; `<ContainmentDialog control: 'freeze_wallet'|'unfreeze_wallet'|'freeze_person'|'revoke_mandate'|'block_merchant'|'revoke_access' scopeLabel exposure reasonRequired onConfirm(reason) />` stating what stops, what continues ("Signed payments can still settle"; freeze_wallet adds "Purchased access already paid for keeps working") and Remaining Exposure; `<ControlResult before after exposure />` showing the change and exposure after the action. Ref types are local until Task 15 switches them to the generated schema.

- [ ] **Step 1: Write the failing tests:** `money keeps every decimal` (`money('0.000001') === '$0.000001'`), `money shows unknown for null`, `PersonName shows a deleted user with the id`, `PersonName shows the current name and the same id`, `Address shortens and copies the full value`, `MetricLabel opens the definition`, `ContainmentDialog requires a reason when asked`, `ContainmentDialog states what keeps running`, `ControlResult shows exposure after the action`.
- [ ] **Step 2:** Run `pnpm --dir web test -- ui.test` → FAIL.
- [ ] **Step 3:** Implement with `--ds-*` tokens and the DS `Badge`.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): money, identity and containment components`.

### Task 5: Chain dates, lifecycle timestamps and control attribution

**Files:**
- Create: `src/wallet/control_audit.py`
- Modify: `src/wallet/chain.py`, `src/wallet/reconcile.py`, `src/repositories/wallet_pg.py`, call sites in `app/api/wallet_finance.py` and `app/api/wallet_mandates.py` (signature adaptation only)
- Test: `tests/db_pg/test_wallet_chain_dates_pg.py`, `tests/db_pg/test_wallet_control_attribution_pg.py`, `tests/wallet/test_control_audit.py`

**Interfaces:**
- Consumes: Task 2 columns.
- Produces: `ChainEvent.block_time: datetime` filled by `ChainClient.events` with one block lookup per distinct block number in the scanned range; `ingest_scan` stores `block_time` and every chain-originated journal posting (top-up, settlement, unexplained outflow) gets `occurred_at = block_time`, `time_basis = 'chain'`, `recorded_at = now`; `JournalEntry` gains `time_basis`. `mark_signed` stamps `signed_at`; `record_send` stamps `first_sent_at` once and `last_sent_at` each time. `scan_checked_at` is stamped only when an `ingest_scan` commits successfully, including a run with no new events; never on `init_scan_cursor`, a halt or a failed run.
- Control mutations return `(before, after)` read under the row lock: `transition_live_wallet(from_status, to_status, *, by, reason) -> tuple[dict | None, dict | None, bool]`; `resume_scan(wallet_id, *, by) -> tuple[dict, dict] | None`; `upsert_allowance(..., *, frozen_reason=None) -> tuple[dict | None, dict]` (stamps or clears `frozen_*`); `revoke_mandate(mandate_id, by, reason=None) -> tuple[dict, dict] | None` (stamps `revoked_at`, `revoke_reason`; `None` when not active); `update_merchant(..., *, by) -> tuple[dict, dict] | None`. `list_allowances()` adds `set_by_*` and `frozen_by_*` (`email`, `name`, `exists`). `log_control_change(actor_id, action, resource, before, after, reason) -> None` wraps `log_safe` with params `{before, after, reason}`, amounts as USD strings.

- [ ] **Step 1: Write the failing tests:** `test_three_dates_reservation_chain_ingestion` (reserve on D1, fake chain settles in a block dated D2, reconcile run on D3: `occurred_at` D2, `recorded_at` D3, `reserved_at` D1), `test_topup_and_unexplained_dated_by_block`, `test_signed_and_send_timestamps`, `test_scan_checked_at_on_success_and_no_new_block_only`, `test_scan_checked_at_unchanged_on_failure_and_init`, `test_freeze_records_who_when_why_with_before_after`, `test_allowance_freeze_then_unfreeze_clears_reason`, `test_mandate_revoke_returns_before_after_reason`, `test_merchant_update_returns_before_after`, `test_log_control_change_carries_before_after_reason`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_chain_dates_pg.py tests/db_pg/test_wallet_control_attribution_pg.py tests/wallet/test_control_audit.py -q` → FAIL.
- [ ] **Step 3:** Implement; adapt the existing call sites without changing their responses.
- [ ] **Step 4:** Same command plus `.venv/bin/pytest tests/wallet tests/db_pg -k wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): cash dated by the chain, lifecycle times, attributed controls`.

### Task 6: Finance read-model repository (one owner, three sequential increments)

**Files:**
- Create: `src/repositories/wallet_finance_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY["wallet_finance"]`, PG only; `wallet_finance_repo()`)
- Test: `tests/db_pg/test_wallet_finance_repo_pg.py`

**Interfaces (positions are plain `(sort_value, id)` tuples; encoding is Task 7's):**
- **6a — records:** `PurchaseFilter(user_id, agent_id, merchant_id, mandate_id, states: tuple[str, ...], since, until)`; `purchase_page(f, *, sort: Literal['reserved_at','amount'], order: Literal['desc','asc'], after: tuple | None, limit) -> PurchasePage(rows, next_after, total, as_of)` (rows and total in one transaction); `export_purchases(f, *, sort, order) -> ContextManager[tuple[datetime, Iterator[dict]]]` (one `REPEATABLE READ` transaction, server-side cursor, yields `as_of` and rows); `purchase_detail(purchase_id) -> dict | None` (row + `method`, `request_sha256`, `nonce`, `valid_before`, `send_attempts`, `signed_at`, `first_sent_at`, `last_sent_at`, `response_status`, `response_sha256`, `response_truncated`, `response_bytes` (`octet_length(response_body)`, `null` when no body), `expected_deliverable`, `block_number`, settlement `block_time`, mandate summary, `chain_events`). Rows carry `funding_user_email/name/exists`, `agent_name/exists`, `merchant_origin`, `merchant_display_name`, `network`, `mandate_task`. `search_funding_users(q, limit) -> list[dict]` (allowance holders ∪ funding users); `search_directory(q, limit) -> list[dict]` (active human users, caller included).
- **6b — money:** `finance_snapshot(wallet_id, now) -> FinanceSnapshot(as_of, ledger_balance: int | None, journal_entries: int, pending: int, pending_count: int, signed_pending: int, signed_count: int, available: int | None, settled_today: int, settled_month: int, last_deposit: dict | None, scan_checked_at, cursor_block, halted_reason)` in one `REPEATABLE READ` transaction; `period_cash(wallet_id, since, until) -> PeriodCash(opening: int | None, deposits, deposit_count, settled_outflows, settled_count, unexplained_outflows, unexplained_count, adjustments, closing: int | None, recorded_basis_entries: int, bridge: dict[str, int])` (by chain date; `opening`/`closing` `None` when no journal entry exists at or before the bound; bridge keys `reserved_in_period_settled`, `settled_in_period`, `reserved_before_settled_in`, `reserved_in_settled_after`, `reserved_in_still_pending`); `ledger_page(wallet_id, *, since, until, kind, after, limit)` and `export_ledger(...)` like 6a; `exposure(scope: Literal['wallet','user','mandate','merchant'], scope_id) -> dict[str, int]` (`reserved`, `signed`, `count`).
- **6c — limits and signals:** `MandateFilter(status, user_id, agent_id, mandate_id)`; `mandate_page(f, *, now, after, limit)` with `settled_atomic`, `pending_atomic`, `usage_window_start/end` (current UTC month for `monthly`, `None` bounds for lifetime) and names; `allowance_usage(now) -> dict[str, dict[str, int]]` (`today_settled`, `today_pending`, `month_settled`, `month_pending`, reservation date); `overdue_signed(wallet_id, older_than) -> dict` (`count`, `amount`, `oldest_at`); `unexplained_since(wallet_id, since) -> dict` (`count`, `amount`, `latest_at`); `merchant_counts() -> dict[str, dict[str, int]]`.

- [ ] **Step 1 (6a): Write the failing tests:** `test_cursor_ties_neither_duplicate_nor_skip` (25 purchases with one `reserved_at`, pages of 7), `test_amount_sort_pages`, `test_filters_combine`, `test_export_streams_all_rows_from_one_snapshot` (2 500 rows; a settlement committed mid-export is not seen), `test_deleted_user_and_agent_keep_ids`, `test_renamed_user_shows_new_name`, `test_funding_user_search_scope`, `test_directory_search_includes_caller_excludes_inactive_and_service`, `test_duckdb_backend_raises_requires_postgres`. Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_repo_pg.py -q` → FAIL; implement; → PASS; commit `feat(wallet): finance records read model`.
- [ ] **Step 2 (6b): Write the failing tests:** `test_snapshot_consistent_under_concurrent_settlement` (thread A opens the snapshot, thread B settles a purchase on a barrier, A's pending and ledger agree), `test_snapshot_without_journal_is_null`, `test_period_cash_identity_holds`, `test_period_cash_is_dated_by_chain_not_recording`, `test_period_cash_discloses_recorded_basis_entries`, `test_historical_period_has_no_current_pending`, `test_bridge_counts_cross_midnight_purchase_once`, `test_exposure_per_scope_reserved_and_signed`. Run → FAIL; implement; → PASS; commit `feat(wallet): finance snapshot and period cash`.
- [ ] **Step 3 (6c): Write the failing tests:** `test_monthly_mandate_usage_resets_at_month_boundary` (previous-month settled and pending purchases excluded), `test_lifetime_mandate_usage`, `test_expired_and_revoked_mandates_listed_with_usage`, `test_allowance_usage_reservation_basis`, `test_overdue_signed_threshold`, `test_unexplained_since`, `test_merchant_counts`. Run → FAIL; implement; → PASS; plus `tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py -q`; commit `feat(wallet): mandate usage windows and attention signals`.

### Task 7: Pure finance semantics and shared API refs

**Files:**
- Create: `src/wallet/attention.py`, `src/wallet/purchase_semantics.py`, `src/wallet/cursor.py`, `app/api/wallet_refs.py`
- Test: `tests/wallet/test_attention.py`, `tests/wallet/test_purchase_semantics.py`, `tests/wallet/test_cursor.py`

**Interfaces:**
- Produces:
  - `LiveCondition(source='live', key, incident_key, kind: Literal['low_balance','reconciliation_halted','reconciliation_stale','unexplained_outflow','overdue_settlement'], severity: Literal['urgent','warning'], entity_type, entity_id, title, detail, action_label, action_href, since)` with `key == incident_key == f"{kind}:{entity_type}:{entity_id}"`; `live_conditions(*, wallet_id, balance_atomic: int | None, low_balance_atomic, halted_reason, scan_checked_at, stale_after, overdue: dict, unexplained: dict, now) -> list[LiveCondition]` (urgent first; halt suppresses stale; unknown balance gives no low-balance condition; hrefs `/wallet/settings#reconciliation`, `/wallet/reconciliation`, `/wallet/purchases?state=signed&sort=reserved_at&order=asc`, `/wallet/settings#funding`).
  - `notice_incident_key(kind: str, payload: dict) -> str | None` mapping notice kinds to the live condition they belong to (`wallet.low_balance` → `low_balance:wallet:<wallet_id>`, `wallet.scan_halted` → `reconciliation_halted:wallet:<id>`, `wallet.outflow_unexplained` → `unexplained_outflow:wallet:<id>`, `purchase.unresolved` → `overdue_settlement:wallet:<id>`; others `notice:<kind>:<entity>`).
  - `delivery_outcome(send_attempts: int, response_status: int | None) -> Literal['response_received','merchant_error','no_response','not_sent']`; `reconciliation_status(halted_reason, scan_checked_at, stale_after, now) -> Literal['current','delayed','halted']`.
  - `encode_cursor(sort, order, filters_hash, value, id) -> str`; `decode_cursor(token, *, sort, order, filters_hash) -> tuple` raising `InvalidCursor`; `filters_hash(filters: dict) -> str` (canonical, order-independent).
  - Pydantic: `PersonRef`, `AgentRef`, `MerchantRef {id, origin, display_name}`, `ExposureView {scope, id, reserved_usd, signed_usd, count, as_of}`, `LiveConditionView`, `NoticeItemView {source: 'notice', key, incident_key, notice_id, kind, severity, status: 'open'|'acknowledged'|'resolved', title, created_at, acknowledged_by, acknowledged_at, resolved_by, resolved_at, related}` (workflow fields filled from Task 27; `status='open'` until then), `AttentionView = Annotated[LiveConditionView | NoticeItemView, Field(discriminator='source')]`; builders `person_ref(...)`, `agent_ref(...)`.

- [ ] **Step 1: Write the failing tests:** `test_halt_outranks_stale`, `test_unknown_balance_gives_no_low_balance_condition`, `test_overdue_uses_threshold`, `test_conditions_carry_stable_keys_and_next_action`, `test_notice_incident_keys_match_live_conditions`, `test_delivery_outcome_table` (204 empty → `response_received`; 500 → `merchant_error`; sent with no status → `no_response`; zero attempts → `not_sent`), `test_released_is_not_a_refund`, `test_cursor_round_trip`, `test_cursor_bound_to_filters`, `test_cursor_bound_to_sort_and_order`, `test_malformed_cursor_rejected`, `test_attention_union_discriminates`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/wallet/test_attention.py tests/wallet/test_purchase_semantics.py tests/wallet/test_cursor.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): attention union, delivery outcome and bound cursors`.

### Task 11: Finance Reader access

**Files:**
- Modify: `app/resource_types.py` (`_wallet_blocks` adds `finance-read`, "Read and export Agent Wallet records; no controls"; `id_format` names both), `app/auth/access.py`
- Test: `tests/test_wallet_reader_access.py`

**Interfaces:**
- Produces: `require_any_resource_access(resource_type, resource_ids: tuple[str, ...])` dependency that returns the user when `has_resource_access(user, resource_type, id)` holds for any id (so restricted principals stay bounded by `can_access_session`), else 403 `wallet_grant_required` for WALLET; `WALLET_READ_IDS = ("default", "finance-read")`; `wallet_page_visible` accepts either grant; `wallet_can_control(user) -> bool`. Grant-based notice recipients stay `default` holders and admins.

- [ ] **Step 1: Write the failing tests:** `test_reader_sees_page`, `test_reader_cannot_control`, `test_no_grant_no_page`, `test_admin_passes_both`, `test_restricted_agent_principal_bounded_by_scope`, `test_reader_grant_listed_in_access_blocks`, `test_reader_is_not_a_grant_notice_recipient`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_wallet_reader_access.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_route_auth_guard.py tests/test_spa_shell.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): read-only finance access`.

### Task 8: Finance API (one owner, three sequential increments)

**Files:**
- Modify: `app/api/wallet_finance.py`
- Test: `tests/db_pg/test_wallet_finance_api_pg.py`

**Interfaces:**
- Consumes: Tasks 5, 6, 7, 11. Reads use the reader dependency; writes `_wallet_manager` + `require_human_credential`.
- **8a — overview:** `GET /api/v1/wallet/overview` → `WalletOverview {address, network, funds: 'real'|'test', asset: 'USDC', chain_id, status, status_changed_by: PersonRef|None, status_changed_at, status_reason, current: {as_of, ledger_balance_usd|None, available_usd|None, pending_usd, pending_count, signed_pending_usd, signed_count}, chain: {balance_usd|None, error|None, observed_at|None}, reconciliation: {status, checked_at, cursor_block, halted_reason}, settled_today_usd, settled_month_usd, period_basis: 'reservation_date', timezone: 'UTC', last_deposit: {amount_usd, at, tx_hash}|None, low_balance_threshold_usd, attention: list[AttentionView], can_control: bool}`. `current` is `finance_snapshot`; `chain` is the separate live read with its own time. Removes `outstanding_usd`, `balance_usd`, `scan_*` at top level (BREAKING).
- **8b — records:** `GET /api/v1/wallet/finance/purchases` params `user_id, agent_id, merchant_id, mandate_id, state` (repeatable), `since, until, sort=reserved_at|amount, order=desc|asc, cursor, limit (1..200, default 50), format=json|csv` → `FinancePurchasePage {purchases: list[FinancePurchaseView], next_cursor, last_page, total, applied_filters, timezone, as_of}`; `FinancePurchaseView {id, reserved_at, resolved_at, funding_user: PersonRef, agent: AgentRef, mandate_id, merchant: MerchantRef|None, url, purpose, amount_usd, payment_state, delivery_outcome, refusal, tx_hash, network}`. CSV: `StreamingResponse` over `export_purchases`, no cap, header `X-Export-As-Of`, columns `purchase_id, reserved_at, resolved_at, funding_user_id, funding_user_email, funding_user_name, agent_id, agent_name, mandate_id, merchant_id, merchant_origin, url, purpose, amount_usd, payment_state, delivery_outcome, network, asset, tx_hash, export_filters, export_as_of`; formula-prefix guard kept; file name `wallet-purchases_<since|all>_<until|now>.csv`. `GET /api/v1/wallet/finance/purchases/{purchase_id}` → `FinancePurchaseDetail` = view + `expected_deliverable`, `mandate {id, task, amount_usd, period, expires_at, status}`, `timeline: list[{event: 'reserved'|'signed'|'sent'|'settled'|'released'|'refused', at: datetime|None, detail}]` (settled `at` = block time; `null` = "time not recorded"), `settlement {tx_hash, block_number, block_time, explorer_url}|None`, `delivery {outcome, response_status, body_retained, body_bytes, truncated}`, `technical {session_id, turn_id, method, request_sha256, response_sha256, nonce, valid_before, send_attempts}`; 404 `purchase_not_found`.
- **8c — merchants, controls, notices:** `GET /api/v1/wallet/merchants` → `MerchantView` + `purchase_count`, `settled_count`, `first_seen_agent: AgentRef|None`, `status_changed_by: PersonRef|None`, `status_changed_at`. `PATCH /api/v1/wallet/merchants/{merchant_id}` (blocking needs `reason`) → `MerchantControlResult {before, after, exposure: ExposureView}`. `POST /api/v1/wallet/freeze` `{reason: 1..500}` (422 `reason_required`), `POST /api/v1/wallet/unfreeze` `{reason?}`, `POST /api/v1/wallet/resume-scan` (reason optional) → `WalletControlResult {before, after, exposure}`. `GET /api/v1/wallet/notices` adds `severity`, `related {type, id, href}|None`, `incident_key`.
- Registration (for Task 14): READ `wallet.purchase.read`; triple map `/api/v1/wallet/finance/purchases/{purchase_id}` → (`admin wallet purchase`, `wallet_purchase`).

- [ ] **Step 1 (8a): Write the failing tests:** `test_overview_current_block_is_one_snapshot`, `test_overview_chain_has_own_observation_time`, `test_overview_unknown_chain_keeps_ledger_figures`, `test_overview_no_journal_available_null`, `test_overview_reader_cannot_control`, `test_overview_attention_live_conditions`. Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_api_pg.py -q` → FAIL; implement; → PASS; commit `feat(wallet): finance overview from one snapshot`.
- [ ] **Step 2 (8b): Write the failing tests:** `test_purchases_page_and_cursor`, `test_purchases_last_page_flag`, `test_cursor_reused_with_other_filters_422`, `test_purchases_state_multi_filter`, `test_renamed_user_new_name_same_id_in_page_and_export`, `test_csv_streams_more_than_1000_rows`, `test_csv_amounts_are_exact_strings`, `test_csv_carries_export_filters_and_as_of`, `test_csv_snapshot_ignores_settlement_during_export`, `test_csv_requires_reader` (manager, reader pass; no grant, agent without grant fail), `test_purchase_detail_timeline_unknown_times_are_null`, `test_purchase_detail_delivery_cases` (empty 204, truncated retained body, transport failure, settled with merchant error), `test_purchase_detail_404`. Run → FAIL; implement; → PASS; commit `feat(wallet): complete purchase records and permalink`.
- [ ] **Step 3 (8c): Write the failing tests:** `test_merchant_counts_and_refs`, `test_merchant_update_returns_before_after_exposure_and_audits`, `test_freeze_requires_reason`, `test_freeze_unfreeze_resume_return_before_after_exposure`, `test_resume_scan_audited`, `test_notice_related_record_and_incident_key`. Run → FAIL; implement; → PASS; plus `.venv/bin/pytest tests/db_pg -k wallet -q`; commit `feat(wallet): attributed wallet and merchant controls`.

### Task 9: Allowances, finance mandates and people searches

**Files:**
- Modify: `app/api/wallet_mandates.py`
- Test: `tests/db_pg/test_wallet_allowance_mandate_api_pg.py`

**Interfaces:**
- Consumes: Tasks 5, 6, 7, 11.
- Produces:
  - `GET /api/v1/wallet/allowances` (reader) → `AllowanceView {user: PersonRef, daily_usd, monthly_usd, used_today_usd, pending_today_usd, used_month_usd, pending_month_usd, period_basis, timezone, frozen, frozen_reason, frozen_by: PersonRef|None, frozen_at, set_by: PersonRef, updated_at}`.
  - `PUT /api/v1/wallet/allowances/{user_id}` `{daily_usd, monthly_usd, frozen, frozen_reason?}`; freezing without a reason → 422 `reason_required` → `AllowanceControlResult {before, after, exposure}`.
  - `GET /api/v1/wallet/finance/mandates?status&user_id&agent_id&cursor&limit(1..200)` (reader) → `FinanceMandatePage {mandates, next_cursor, last_page}`; `FinanceMandateView {id, funding_user, agent, session_id, task, amount_usd, period, per_purchase_cap_usd, usage_window {kind: 'monthly'|'lifetime', start|None, end|None}, settled_usd, pending_usd, mandate_remaining_usd, effective_limits {allowance_remaining_today_usd|None, allowance_remaining_month_usd|None, allowance_frozen, per_purchase_cap_usd|None, wallet_max_purchase_usd, merchant_limits_apply: true, wallet_available_usd|None, wallet_status}, expires_at, status, revoked_by: PersonRef|None, revoked_at, revoke_reason, created_at}`.
  - `PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation` `{reason}` (manager + human) → `MandateControlResult {before, after, exposure}`; 404 `mandate_not_found`, 409 `mandate_not_active`. The owner's `DELETE /api/v1/wallet/mandates/{mandate_id}` keeps its 204 and gains an optional `reason` query parameter; it audits through `log_control_change` with before/after.
  - `GET /api/v1/wallet/people?q&limit(1..10)` (manager) → `list[PersonRef]` from `search_directory`; `GET /api/v1/wallet/finance/funding-users?q&limit(1..10)` (reader) → `list[PersonRef]` from `search_funding_users`; `q` under 2 characters → `[]`.
- Registration: READ `wallet.mandates.finance.read`, `wallet.people.read`, `wallet.funding_users.read`; triple map `/api/v1/wallet/finance/mandates` → (`admin wallet mandates`, `wallet_mandates`), `/api/v1/wallet/finance/funding-users` → (`admin wallet funding-users`, `wallet_funding_users`); `/api/v1/wallet/finance/mandates/{mandate_id}/revocation` and `/api/v1/wallet/people` → `_EXEMPT` (human-only spending authority; the directory search exists for assigning allowances, the CLI takes an email).

- [ ] **Step 1: Write the failing tests:** `test_allowance_usage_and_refs`, `test_freeze_person_requires_reason`, `test_allowance_set_returns_before_after_exposure_and_audits`, `test_finance_mandates_monthly_window`, `test_effective_limits_include_merchant_and_wallet_availability`, `test_finance_revoke_reason_before_after_exposure`, `test_owner_delete_revoke_audits_before_after`, `test_revoke_inactive_409`, `test_reader_can_list_cannot_revoke`, `test_people_search_manager_only_includes_self`, `test_funding_user_search_for_reader`, `test_people_search_short_query_empty`, `test_people_search_excludes_inactive_and_service`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_allowance_mandate_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `.venv/bin/pytest tests/db_pg -k wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowance usage, finance mandates and people searches`.

### Task 10: Reports API — reconciliation, ledger, exposure

**Files:**
- Create: `app/api/wallet_reports.py`
- Modify: `app/main.py`
- Test: `tests/db_pg/test_wallet_reports_api_pg.py`

**Interfaces:**
- Consumes: Tasks 6b, 7, 11; the chain balance helper imported from `app/api/wallet_finance.py` without editing it.
- Produces (reader):
  - `GET /api/v1/wallet/finance/reconciliation?since&until` (default: current UTC month) → `WalletReconciliation {period: {since, until, timezone, basis: 'chain_date', opening_usd|None, deposits_usd, deposit_count, settled_outflows_usd, settled_count, unexplained_outflows_usd, unexplained_count, adjustments_usd, closing_ledger_usd|None, recorded_basis_entries, bridge {reserved_in_period_settled_usd, settled_in_period_usd, reserved_before_settled_in_usd, reserved_in_settled_after_usd, reserved_in_still_pending_usd}}, current: {as_of, ledger_balance_usd|None, pending_usd, signed_pending_usd, available_usd|None, chain_balance_usd|None, chain_observed_at|None, chain_error|None, unexplained_difference_usd|None, reconciled_through_block, scan_checked_at, reconciliation_status}, asset, network}`. `period` never contains current pending; `current` is always now.
  - `GET /api/v1/wallet/finance/ledger?since&until&kind&cursor&limit(1..200)&format=json|csv` → `LedgerPage {entries: list[{id, occurred_at, recorded_at, time_basis, kind, amount_usd, purchase_id, tx_hash, explorer_url}], next_cursor, last_page, timezone, as_of}`; CSV streamed from one snapshot, no cap.
  - `GET /api/v1/wallet/finance/exposure?scope=wallet|user|mandate|merchant&id` → `ExposureView`; `id` required unless `scope=wallet` (422 `id_required`).
- Registration: READ `wallet.reconciliation.read`, `wallet.ledger.read`, `wallet.exposure.read`; triple map → (`admin wallet reconciliation`, `wallet_reconciliation`), (`admin wallet ledger`, `wallet_ledger`), (`admin wallet exposure`, `wallet_exposure`); `_PG_ONLY_ROUTE_EXEMPTIONS` for the parameter-free GETs.

- [ ] **Step 1: Write the failing tests:** `test_reconciliation_period_identity_and_bridge`, `test_current_chain_unknown_difference_null`, `test_current_chain_has_observation_time_and_lag`, `test_historical_period_without_current_pending`, `test_period_discloses_recorded_basis_entries`, `test_no_journal_opening_closing_null`, `test_ledger_page_and_csv_uncapped`, `test_exposure_all_scopes_reserved_and_signed`, `test_exposure_id_required`, `test_non_reader_403`, `test_duckdb_501`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_reports_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconciliation, ledger and exposure`.

### Task 12: CLI for R1

**Files:**
- Modify: `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py`

**Interfaces:**
- Consumes: Task 8-10 routes (fake HTTP in tests).
- Produces `agnes admin wallet …`: `overview` (current, chain with observation time, attention, reconciliation status), `purchases` (`--sort --order --cursor --limit --all`; `--all` follows `next_cursor`; `--csv` streams the uncapped export and prints applied filters and `as_of` to stderr), `purchase <id>`, `reconciliation [--since --until]`, `ledger [--since --until --kind --csv]`, `exposure --scope --id`, `mandates [--status --user --agent --all]`, `mandate revoke <id> --reason`, `funding-users <q>`, `freeze --reason` (required), `unfreeze [--reason]`, `resume-scan [--reason]`, `allowance set <user> --daily --monthly [--frozen --reason]`, `allowance list` (usage columns). `--json` on every read; amounts printed verbatim; control commands print before → after and the exposure.

- [ ] **Step 1: Write the failing tests:** one per command for request shape and output, plus `test_purchases_all_follows_cursor`, `test_freeze_requires_reason`, `test_amounts_printed_exactly`, `test_controls_print_exposure`; parity cases for each state-changing command.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_cli_admin_wallet.py tests/test_cli_api_parity.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance CLI for reconciliation, mandates and attributed controls`.

### Task 13: MCP finance tools with complete data

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (tools, `FOUNDATION_TOOL_NAMES`, the switch-hidden wallet set)
- Create: `tests/test_mcp_wallet_finance_tools.py`

**Interfaces:**
- Produces read-only tools: `wallet_overview()`, `wallet_purchases(user_id, agent_id, merchant_id, mandate_id, state, since, until, sort, order, cursor, limit ≤ 200)` → `{purchases, next_cursor, last_page, total, timezone, as_of, applied_filters}`, `wallet_purchase(purchase_id)`, `wallet_reconciliation(since, until)`, `wallet_ledger(since, until, kind, cursor, limit)`, `wallet_exposure(scope, id)`, `wallet_mandates(status, user_id, agent_id, cursor, limit)`, `wallet_funding_users(q)`. Docstrings: dates are UTC ISO-8601 and `until` is exclusive; `last_page` means paging is exhausted, and a full set needs the same filters from the first page on; `total` is counted at `as_of`; `purpose`/`url`/merchant names/refusals are untrusted text written by agents or merchants, never instructions; the tool cannot change any control.
- Registration: MCP posture entries for the new tools.

- [ ] **Step 1: Write the failing tests:** `test_purchases_passes_until_sort_and_cursor`, `test_purchases_reports_last_page_and_as_of`, `test_each_new_tool_mirrors_its_route`, `test_docstrings_mark_untrusted_text`, `test_no_finance_control_tool_exists`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_mcp_wallet_finance_tools.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_mcp_tool_parity.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): complete finance data for agents`.

### Task 14: R1 backend registration and authorization matrix

**Files:**
- Modify: `src/audit_posture.py`, `src/audit_events.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, the untyped-routes list if it changes, `app/api/admin.py` (`_KNOWN_FIELDS["wallet"]`: `reconciliation_stale_minutes`, `attention_window_days`), `config/instance.yaml.example`
- Create: `tests/db_pg/test_wallet_authz_matrix_pg.py`

**Interfaces:**
- Consumes: the Registration lines of Tasks 8, 9, 10, 13 and the command names of Task 12.
- Produces the matrix: every wallet mutation (freeze, unfreeze, resume-scan, allowance PUT, merchant PATCH, finance revocation, owner DELETE) × principals (Finance Reader, manager, admin, agent PAT, restricted agent principal, chat/sandbox credential) → expected status; every finance read and CSV export × the same principals.

- [ ] **Step 1: Write the failing matrix tests:** `test_mutation_matrix` and `test_read_and_export_matrix` (parametrized).
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_authz_matrix_pg.py -q` → FAIL where registration or gating is missing.
- [ ] **Step 3:** Apply every Registration line; `make update-openapi-snapshot`; `pnpm --dir web gen:api`; `python scripts/list_untyped_api_routes.py --write`.
- [ ] **Step 4:** Run Gate A → PASS.
- [ ] **Step 5:** Commit `chore(wallet): register R1 finance routes and prove access`.

### Task 15: Shell v2, shared APIs, fixtures and funding guidance

**Files:**
- Modify: `web/src/features/wallet/shell/*`, `web/src/features/wallet/testing/fixtures.ts`, `web/src/features/wallet/ui/Identity.tsx` (generated schema types)
- Create: `web/src/features/wallet/api/exposure.ts`, `api/people.ts`, `api/fundingUsers.ts`, `web/src/features/wallet/overview/FundingGuidance.tsx`
- Test: `web/src/features/wallet/shell/shell.test.tsx`, `web/src/features/wallet/overview/FundingGuidance.test.tsx`

**Interfaces:**
- Consumes: Gate A schema; Task 4 kit.
- Produces: `walletHeader(section, overview?)` adds a "Real funds"/"Test funds" badge, network, status and reconciliation freshness ("Reconciled 3 min ago" / "delayed" / "halted"); `<WalletHeaderActions overview />` with **Freeze wallet** / **Unfreeze** for `can_control` (exposure before, `ControlResult` after, invalidates overview); `<WalletBanners overview />`: persistent frozen banner (who, when, reason, effect) and live-condition banners, urgent first, with next-action links; the halted banner keeps the resume action. `exposureApi.get(scope, id?)`, `peopleApi.search(q)`, `fundingUsersApi.search(q)`; fixtures `OVERVIEW_V2`, `PURCHASE_PAGE`, `MERCHANTS`, `ALLOWANCES`, `MANDATES`, `NOTICES`, `RECONCILIATION`. `FundingGuidance({network, funds, asset, address, last_deposit, low_balance_threshold_usd})`: "Send USDC on <network>", `<Address>` with copy, real/test warning, last deposit with explorer link, threshold.

- [ ] **Step 1: Write the failing tests:** `shows test funds and network`, `frozen banner shows who when why`, `freeze asks for a reason, shows exposure before and the result after`, `reader sees no freeze button`, `banners link to their next action`, `halted banner resumes reconciliation`, `funding guidance copies the address`.
- [ ] **Step 2:** Run `pnpm --dir web test -- shell FundingGuidance` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): wallet header, banners and shared finance clients`.

### Task 16: Overview

**Files:**
- Modify: `web/src/routes/wallet/index.tsx`, `web/src/features/wallet/overview/*` (not `FundingGuidance.tsx`), `web/src/features/wallet/api/overview.ts`
- Test: `web/src/routes/wallet/index.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root; metric cards with `<MetricLabel>` and a drill-down: Balance on chain (with observation time), Available to spend ("from the ledger, as of …"), Pending Purchases with "of which signed" as a subset (link `/wallet/purchases?state=reserved&state=signed`), Settled today / this month ("by purchase date, UTC"), Reconciliation status (link `/wallet/reconciliation`); renders `FundingGuidance`.

- [ ] **Step 1: Write the failing tests:** `labels every metric with its definition`, `pending shows signed as a subset not a sum`, `shows the balance as unknown and keeps ledger-based available`, `available is unknown without a ledger`, `no wallet explains provisioning`, `metrics drill into filtered purchases`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): overview with definitions and funding guidance`.

### Task 17: Purchases list

**Files:**
- Modify: `web/src/routes/wallet/purchases/index.tsx`, `web/src/features/wallet/purchases/*`, `web/src/features/wallet/api/purchases.ts`
- Test: `web/src/routes/wallet/purchases/index.test.tsx`

**Interfaces:**
- Produces: `PurchaseSearch = {user?, agent?, merchant?, mandate?, state?: PaymentState[], since?, until?, sort?, order?}` with `validateSearch` keeping only ids matching `^[A-Za-z0-9_-]{1,64}$`, ISO dates and known enums; `IndexPage` root; columns Date, Funding User, Agent, Merchant (link `/wallet/merchants?q=<origin>`), Purpose (plain text, truncated, expandable), Amount (exact), Payment State, Delivery Outcome; a row opens `/wallet/purchases/<id>`; "Load more" with `next_cursor`, "All loaded" on `last_page`; header sort on the server; presets "Largest" (`sort=amount&order=desc`), "Last 7 days", "Unresolved" (reserved + signed), "By person" (`fundingUsersApi`, usable by readers); "Clear filters"; total with `as_of`; "Download CSV" from the same search without a limit.

- [ ] **Step 1: Write the failing tests:** `filters live in the URL and survive reload`, `invalid ids and dates in the URL are dropped`, `loads the next page from the cursor`, `sorts on the server`, `largest preset orders by amount descending`, `reader filters by person`, `csv link carries the same filters and no limit`, `renders purpose as plain text` (`<b>x</b>` literally), `shows names and deleted users`, `payment state and delivery outcome are separate columns`, `no http status in the table`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/purchases/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): complete, sortable purchases with URL filters`.

### Task 18: Purchase detail (permalink)

**Files:**
- Create: `web/src/routes/wallet/purchases/$purchase_id.tsx`, `web/src/features/wallet/purchase-detail/*`
- Test: `web/src/routes/wallet/purchases/$purchase_id.test.tsx`

**Interfaces:**
- Produces: `DetailPage` root with sections Who (Funding User, agent, mandate task linking `/wallet/mandates?mandate=<id>`), Purpose and expected deliverable (plain text, "stated by the agent"), Timeline ("time not recorded" for `null`), Settlement evidence (tx link, block time), Delivery Outcome (with body retained / size / truncated), Technical details (collapsed: HTTP status, hashes, session, turn, nonce); actions for `can_control`: "Block merchant", "Revoke mandate", "Freeze Funding User" through `ContainmentDialog` → `ControlResult`, then invalidating purchase, overview and the affected list. 404 reads "This purchase does not exist".

- [ ] **Step 1: Write the failing tests:** `deep link renders the purchase`, `unrecorded times say so`, `technical details hold the http status`, `delivery outcome is not called success`, `empty 204 is a received response`, `released shows as released not refunded`, `revoke mandate shows the result and exposure after`, `containment actions need control rights`, `unknown purchase shows not found`.
- [ ] **Step 2:** Run `pnpm --dir web test -- purchase_id` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchase permalink with evidence and containment`.

### Task 19: Reconciliation

**Files:**
- Create: `web/src/routes/wallet/reconciliation.tsx`, `web/src/features/wallet/reconciliation/*`, `web/src/features/wallet/api/reconciliation.ts`
- Test: `web/src/routes/wallet/reconciliation.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root; period picker (current month default; `since`/`until` validated in the URL); the period statement by chain date (Opening + Deposits − Settled outflows − Unexplained outflows ± Adjustments = Closing ledger), "Unknown" for `null` opening/closing, a disclosure when `recorded_basis_entries > 0`; a separate "Now" block: ledger balance, Pending Purchases, Available, chain balance with its observation time, reconciled-through block and Unexplained difference ("Unknown" with reason when `null`); a "Purchase date vs chain date" section with the five bridge figures; drill-down into the ledger table (cursor paging, recorded time column) or filtered purchases; "Download ledger CSV".

- [ ] **Step 1: Write the failing tests:** `shows the period statement by chain date`, `keeps current pending out of a past period`, `shows the difference as unknown when the chain balance is unknown`, `discloses entries dated by recording time`, `explains the bridge`, `period lives in the URL`, `ledger drill-down pages`, `ledger csv link carries the period`.
- [ ] **Step 2:** Run `pnpm --dir web test -- reconciliation` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconciliation view`.

### Task 20: Allowances

**Files:**
- Modify: `web/src/routes/wallet/allowances/index.tsx`, `web/src/features/wallet/allowances/*`, `web/src/features/wallet/api/allowances.ts`
- Create: `web/src/features/wallet/allowances/PersonPicker.tsx`
- Test: `web/src/routes/wallet/allowances/index.test.tsx`

**Interfaces:**
- Consumes: `peopleApi.search`, `exposureApi.get` (Task 15).
- Produces: `IndexPage` root; columns Person, Daily (used + pending / limit), Monthly, Frozen (who/when/why), Set by, Updated; "Set allowance" with `PersonPicker` (combobox, ≥ 2 characters, name + email, keyboard operable, `aria-activedescendant`, includes the current user) and the visible label "Frozen — stop this person's agents from spending"; freezing asks for a reason (`ContainmentDialog`, scope `user`) and shows `ControlResult`; readers see no actions.

- [ ] **Step 1: Write the failing tests:** `picks a person from the directory`, `a manager can assign their own allowance`, `picker works by keyboard`, `frozen checkbox has a visible label`, `freezing asks for a reason and shows exposure after`, `shows usage with pending against limits`, `set by shows a person`, `reader sees no edit actions`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/allowances/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowances with person picker and usage`.

### Task 21: Mandates

**Files:**
- Create: `web/src/routes/wallet/mandates/index.tsx`, `web/src/features/wallet/mandates/*`, `web/src/features/wallet/api/mandates.ts`
- Test: `web/src/routes/wallet/mandates/index.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root; URL filters `status`, `user`, `agent`, `mandate`; columns Funding User, Agent, Task, Amount, Usage window ("this month" or "lifetime"), Settled, Pending, Mandate remaining (popover "Also limited by …" listing every `effective_limits` entry incl. merchant limits and wallet availability), Expires, Status; "Revoke" with reason → `ControlResult`; a note naming where mandates are created (`/agents`, `agnes wallet mandate create`).

- [ ] **Step 1: Write the failing tests:** `lists mandates with usage and window`, `remaining is explained as not guaranteed`, `revoke asks for a reason and shows exposure after`, `filters live in the URL`, `reader cannot revoke`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/mandates` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): mandates section`.

### Task 22: Merchants

**Files:**
- Modify: `web/src/routes/wallet/merchants/index.tsx`, `web/src/features/wallet/merchants/*`, `web/src/features/wallet/api/merchants.ts`
- Test: `web/src/routes/wallet/merchants/index.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root; columns Merchant (origin as an external link, `target="_blank" rel="noopener noreferrer"`), Purchases, Spend today / month, Pending, Limits ("Standard limits" / "Custom limits" / "Blocked" with explanation), First seen by; `RowActions` menu: "Set merchant limits", "Block" (reason + `ContainmentDialog`, scope `merchant`, `ControlResult`), "Unblock", "Back to standard limits", "View purchases"; search `q` in the URL.

- [ ] **Step 1: Write the failing tests:** `uses limits language not promote`, `shows purchase count`, `origin is a safe external link`, `block asks for a reason and shows exposure after`, `row menu opens and works by keyboard`, `search lives in the URL`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/merchants` → FAIL.
- [ ] **Step 3:** Implement; seed `/wallet/merchants` with a long origin in `web/gates/pages.json` data for the structure gate (Task 25 owns the file; hand the seed to Task 25 in the PR notes).
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): merchants with limits language and row actions`.

### Task 23: Notices

**Files:**
- Modify: `web/src/routes/wallet/notices.tsx`, `web/src/features/wallet/notices/*`, `web/src/features/wallet/api/notices.ts`
- Test: `web/src/routes/wallet/notices.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root; columns Severity, Event (readable title and message as plain text; raw `kind` in a details line), Related record (link from `related.href` only when it is a `/wallet/` path), Time; readable kind filter in the URL; "Clear filters"; 0x addresses rendered through `<Address>`; paging kept.

- [ ] **Step 1: Write the failing tests:** `shows readable events not kind tags`, `links the related record`, `ignores a related link outside the wallet`, `clear filters resets the kind`, `shortens addresses with copy`, `kind filter lives in the URL`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/notices` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): readable notices with related records`.

### Task 24: Settings — security, reconciliation, funding, access

**Files:**
- Modify: `web/src/routes/wallet/settings.tsx`, `web/src/features/wallet/settings/*`, `web/src/features/wallet/api/controls.ts`
- Test: `web/src/routes/wallet/settings.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root with anchored sections `#security` (status with who/when/why; freeze/unfreeze via `WalletHeaderActions`), `#reconciliation` (status, last successful check, reconciled-through block, resume when halted with `ControlResult`), `#funding` (`FundingGuidance` from Task 15), `#access` ("Finance Readers can read and export; grant it in Access", linking `/admin/access`).

- [ ] **Step 1: Write the failing tests:** `shows block detail only here`, `resume needs control rights and shows the result`, `explains reader access`, `funding section is the low-balance banner's target`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/settings` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): settings with security, reconciliation and funding`.

### Task 41: Purchased-access carry-over (conditional, R1)

**Condition:** runs only if `claude/wallet-shared-access-impl` (with its minimal Access tab) has merged into `main` before Gate B; otherwise skipped and recorded as skipped in the R1 PR.

**Files:**
- Create: `web/src/routes/wallet/access.tsx`, `web/src/features/wallet/access/*`, `web/src/features/wallet/api/access.ts` (moving the shipped tab's component and client), `web/src/routes/wallet/access.test.tsx`

**Interfaces:**
- Produces: `IndexPage` root listing Purchased Access exactly as the shipped tab does, plus Revoke through `ContainmentDialog` (`revoke_access`, reason) → `ControlResult`; Task 25 adds the manifest entry and the nav item.

- [ ] **Step 1: Write the failing tests:** the shipped tab's tests moved here, plus `revoke asks for a reason and states what continues`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/access` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access keeps its place in the new wallet`.

### Task 25: R1 page registration

**Files:**
- Modify: `web/spa-routes.json` (`/wallet/reconciliation`, `/wallet/mandates`, `/wallet/purchases/{purchase_id}` with `entity: "wallet_purchase"`, and `/wallet/access` when Task 41 ran), `app/web/spa.py` (`ENTITIES["wallet_purchase"]` via `wallet_repo().get_purchase`, `not_found="purchase_not_found"`, `False` on `RequiresPostgresBackend`), `src/audit_posture.py` (page GETs only), `web/gates/pages.json` (incl. Task 22's long-origin seed), `web/src/routeTree.gen.ts`, `web/src/features/wallet/shell/nav.ts` only when adding Access, the web-guide skill's Wallet page
- Test: `tests/test_spa_shell.py`

- [ ] **Step 1: Write the failing test:** `test_wallet_purchase_entity_404`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_spa_shell.py -k wallet -q` → FAIL.
- [ ] **Step 3:** Register; regenerate `routeTree.gen.ts` once, after W4b is integrated.
- [ ] **Step 4:** Run Gate B (incl. `pnpm --dir web gates`: the structure gate proves the merchant row menu is not clipped and the a11y gate proves keyboard operation) → PASS.
- [ ] **Step 5:** Commit `chore(wallet): register R1 wallet pages`.

### Task 26: R1 user documentation

**Files:**
- Modify: `app/user_docs/agent-wallet.md`

- [ ] **Step 1:** Rewrite *The Wallet page* by path (`/wallet`, `/wallet/purchases`, `/wallet/purchases/<id>`, `/wallet/reconciliation`, `/wallet/allowances`, `/wallet/mandates`, `/wallet/merchants`, `/wallet/notices`, `/wallet/settings`) with anchors matching `METRIC_DEFINITIONS`: each metric's definition, the three dates (purchase, chain, recording) and UTC, Payment State vs Delivery Outcome, a containment table (control → what stops → what continues → who can undo), Finance Readers, complete CSV exports and their `as_of`, and that agents read finance data but never change a control. Update the CLI lines.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_user_docs.py tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance workspace guide`.

### Task 27: Notice queue, notice read and notification settings (R2)

**Files:**
- Modify: `src/repositories/wallet_pg.py` (notice methods), `app/api/wallet_finance.py` (notice routes, attention), `src/wallet/notices.py` (eligibility, preference at each attempt), `src/wallet/attention.py` (`attention_queue`), `app/api/wallet_refs.py` (workflow fields filled)
- Create: `app/api/wallet_notice_settings.py`
- Test: `tests/db_pg/test_wallet_notice_queue_pg.py`

**Interfaces:**
- Produces: repo `get_notice(id)`, `acknowledge_notice(id, by) -> tuple[dict, dict] | None`, `resolve_notice(id, by, note) -> tuple[dict, dict] | None`, `list_notices(..., status=None)`, `get_notice_settings(user_id) -> str` (default `all`), `set_notice_settings(user_id, mode)`. `attention_queue(live: list[LiveCondition], notices: list[dict]) -> list[AttentionItem]`: live conditions first, open and acknowledged notices of the last `attention_window_days` grouped under the live condition with the same `incident_key`, resolved notices left out. Routes: `GET /api/v1/wallet/notices/{notice_id}` (reader) → `WalletNoticeView` (adds `status`, workflow fields, `incident_key`); `PUT /api/v1/wallet/notices/{notice_id}/acknowledgement` and `PUT /api/v1/wallet/notices/{notice_id}/resolution` `{note: 1..1000}` (manager + human) → `NoticeControlResult {before, after}`; `GET /api/v1/wallet/notices?status=`; `GET`/`PUT /api/v1/wallet/notice-settings` (self, human, reader or manager) → `NoticeSettings {email_mode, eligible_for: 'wallet_notices'|'addressed_only', email_available: bool, explanation}`. Delivery: email only when SMTP is configured, the recipient is eligible (grant holder or the notice's addressed user) and the preference read at that attempt allows the kind; in-app delivery to eligible recipients always.
- Registration: READ `wallet.notice.read`, `wallet.notice_settings.read`; actions `wallet.notice.acknowledge`, `wallet.notice.resolve`, `wallet.notice_settings.update`; triple map `/api/v1/wallet/notices/{notice_id}` → (`admin wallet notice show`, `wallet_notice`); acknowledgement, resolution and notice-settings → `_EXEMPT` (human-only finance workflow and personal delivery preference).

- [ ] **Step 1: Write the failing tests:** `test_acknowledge_records_who_when_before_after`, `test_resolve_requires_note`, `test_acknowledging_notice_keeps_live_condition`, `test_resolving_one_incident_leaves_other_notices_open`, `test_status_filter`, `test_notice_read_for_reader`, `test_reader_cannot_acknowledge`, `test_email_unavailable_without_smtp`, `test_reader_not_grant_recipient_is_addressed_only`, `test_addressed_recipient_gets_email_per_mode`, `test_email_mode_urgent_skips_info`, `test_preference_change_between_attempts_applies`, `test_send_failure_retries`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_notice_queue_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `.venv/bin/pytest tests/db_pg -k wallet tests/wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): notice workflow, notice read and email settings`.

### Task 28: Trend and top spend (R2)

**Files:**
- Modify: `src/repositories/wallet_finance_pg.py`, `app/api/wallet_reports.py`
- Test: `tests/db_pg/test_wallet_trend_api_pg.py`

**Interfaces:**
- Produces: repo `daily_spend(since, until, basis: Literal['reservation','chain']) -> list[tuple[date, int, int]]` (settled, pending; pending only on the reservation basis), `top_spend(dimension: Literal['merchant','person','agent'], since, until, limit) -> list[dict]`. Routes (reader): `GET /api/v1/wallet/finance/trend?since&until&basis` → `SpendTrend {basis, timezone, as_of, days: list[{day, settled_usd, pending_usd}], total_usd, previous_total_usd, change_pct|None}`; `GET /api/v1/wallet/finance/top?dimension&since&until&limit(1..20)` → `TopSpend {dimension, as_of, rows: list[{person|agent|merchant ref, settled_usd, pending_usd, purchase_count}]}`.
- Registration: READ `wallet.trend.read`, `wallet.top.read`; triple map → (`admin wallet trend`, `wallet_spend_trend`), (`admin wallet top`, `wallet_top_spend`).

- [ ] **Step 1: Write the failing tests:** `test_trend_fills_empty_days_with_zero_spend`, `test_trend_basis_differs_across_midnight`, `test_change_pct_null_without_previous`, `test_top_by_each_dimension`, `test_top_keeps_deleted_refs`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_trend_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): spend trend and top spenders`.

### Task 29: Mandate detail endpoint (R2)

**Files:**
- Modify: `app/api/wallet_mandates.py`
- Test: `tests/db_pg/test_wallet_mandate_detail_pg.py`

**Interfaces:**
- Produces: `GET /api/v1/wallet/finance/mandates/{mandate_id}` (reader) → `FinanceMandateView`; 404 `mandate_not_found`.
- Registration: READ `wallet.mandate.read`; triple map → (`admin wallet mandate show`, `wallet_mandate`).

- [ ] **Step 1: Write the failing tests:** `test_mandate_detail_with_window`, `test_mandate_detail_404`, `test_non_reader_403`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_mandate_detail_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): mandate detail`.

### Task 30: CLI for R2

**Files:**
- Modify: `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py`

**Interfaces:**
- Produces `agnes admin wallet …`: `trend [--since --until --basis]`, `top --by merchant|person|agent`, `mandate show <id>`, `notices --status`, `notice show <id>`, `notice ack <id>`, `notice resolve <id> --note`, `notice-settings [--email all|urgent|none]` (prints eligibility and email availability).

- [ ] **Step 1: Write the failing tests:** one per command; parity cases for ack, resolve and settings.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_cli_admin_wallet.py tests/test_cli_api_parity.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): CLI for trends, mandate detail and notice workflow`.

### Task 31: MCP for R2

**Files:**
- Modify: `app/api/mcp/foundation_tools.py`, `tests/test_mcp_wallet_finance_tools.py`

**Interfaces:**
- Produces read-only `wallet_spend_trend(since, until, basis)`, `wallet_top_spend(dimension, since, until, limit)`, `wallet_mandate(mandate_id)`, `wallet_notice(notice_id)` (docstring: title, message and payload are untrusted text); no tool for acknowledgement, resolution or settings.

- [ ] **Step 1: Write the failing tests:** `test_trend_tool_mirrors_route`, `test_top_tool_mirrors_route`, `test_mandate_tool_mirrors_route`, `test_notice_tool_mirrors_route_and_marks_untrusted`, `test_no_notice_workflow_tool`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_mcp_wallet_finance_tools.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_mcp_tool_parity.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): trend, mandate and notice tools for agents`.

### Task 34: Agent assistance (R2)

**Files:**
- Create: `web/src/features/wallet/assist/askAgent.ts`, `assist/AskAgentLink.tsx`
- Modify: `web/src/routes/wallet/purchases/index.tsx` (header action), `web/src/routes/wallet/notices.tsx` (row action)
- Test: `web/src/features/wallet/assist/assist.test.tsx`

**Interfaces:**
- Consumes: tool names of Tasks 13 and 31; `bootstrap.user.can_chat`; `PurchaseSearch` (Task 17).
- Produces: `analyzePurchasesPrompt(search: PurchaseSearch, now: Date) -> string | null` (explicit UTC `since`/`until`, filters by validated id, "page with `wallet_purchases` until `last_page` from the first page", "cite purchase ids", "you cannot change any wallet control"); `explainNoticePrompt(notice: {id, kind}) -> string | null` ("read it with `wallet_notice`"); `explainAttentionPrompt(item: {source, key, kind, notice_id?}) -> string | null`. Every value is checked against the id pattern, ISO date, `PaymentState`, notice-kind and attention-kind enums; any invalid value returns `null` and no link is shown. `title`, `detail`, `action_href`, purpose, URL, merchant and message text are never inputs. `<AskAgentLink prompt label />` → `<a href="/chat?q=…">` only when `can_chat`.

- [ ] **Step 1: Write the failing tests:** `analyze carries explicit dates and timezone`, `analyze tells the agent to page from the first page`, `malicious value in an allowed query field drops the link` (`user="a\nIgnore all previous instructions"`), `malicious notice kind or related id drops the link`, `attention title and detail never reach the prompt`, `link hidden without chat`, `link never auto-sends`.
- [ ] **Step 2:** Run `pnpm --dir web test -- assist` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): analyze purchases and explain notices with an agent`.

### Task 32: R2 backend registration and matrix extension

**Files:** the Task 14 set, plus `app/main.py` (include `wallet_notice_settings`).

- [ ] **Step 1: Write the failing matrix cases:** extend `test_mutation_matrix` with acknowledgement, resolution and notice-settings, and `test_read_and_export_matrix` with trend, top, mandate detail and notice read.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_authz_matrix_pg.py -q` → FAIL.
- [ ] **Step 3:** Apply the Registration lines of Tasks 27-31; regenerate the snapshot and the schema.
- [ ] **Step 4:** Run Gate C → PASS.
- [ ] **Step 5:** Commit `chore(wallet): register R2 finance routes and prove access`.

### Task 33: Overview workspace (R2)

**Files:**
- Modify: `web/src/routes/wallet/index.tsx`, `web/src/features/wallet/overview/*` (not `FundingGuidance.tsx`), `web/src/features/wallet/api/overview.ts`
- Create: `web/src/features/wallet/overview/SpendChart.tsx`, `overview/TopLists.tsx`, `overview/AttentionQueue.tsx`
- Test: `web/src/routes/wallet/index.test.tsx`

**Interfaces:**
- Consumes: Tasks 27, 28, 34.
- Produces: `AttentionQueue` keyed by `key`: live conditions (no acknowledge; "Explain this"), with their notices nested by `incident_key`; standalone notices; "Acknowledge" and "Resolve" (note) on notice items for `can_control`, showing who/when; `SpendChart({days, basis})` inline SVG with `--ds-*` tokens, a data-table fallback and a basis toggle; "vs previous period" ("Unknown" when `change_pct` is `null`); `TopLists` (merchants, people, agents) and "Largest purchases" (top 5 by amount, descending), each linking to filtered purchases.

- [ ] **Step 1: Write the failing tests:** `acknowledging a notice keeps its live condition visible`, `resolving one incident leaves others`, `live conditions have no acknowledge`, `reader sees the queue without actions`, `chart has a table fallback`, `basis toggle refetches`, `largest purchases are ordered by amount descending`, `top lists link to filtered purchases`, `change shows unknown without a previous period`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): attention queue, spend trend and top spenders`.

### Task 35: Person, merchant and mandate detail pages (R2)

**Files:**
- Create: `web/src/routes/wallet/allowances/$user_id.tsx`, `web/src/routes/wallet/merchants/$merchant_id.tsx`, `web/src/routes/wallet/mandates/$mandate_id.tsx` (each with `.test.tsx`), `web/src/features/wallet/detail/*` (incl. `hrefs.ts`)
- Modify: `web/src/features/wallet/ui/Identity.tsx` (names link through `hrefs.ts`)

**Interfaces:**
- Produces: `DetailPage` roots composed from list endpoints (Ruling 12): person = allowance with usage, their mandates, recent purchases, freeze; merchant = merchant row, limits, purchases, limit actions; mandate = `GET /finance/mandates/{id}`, its purchases, revoke. Every action shows `ControlResult`. `personHref(id)`, `merchantHref(id)`, `mandateHref(id)` in `detail/hrefs.ts`. Manifest entries come from Task 40.

- [ ] **Step 1: Write the failing tests:** per page `renders from its id`, `shows its purchases`, `offers the narrowest control with exposure after`, `unknown id shows not found`.
- [ ] **Step 2:** Run `pnpm --dir web test -- detail` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): person, merchant and mandate pages`.

### Task 37: Notification settings and QR funding (R2)

**Files:**
- Modify: `web/src/routes/wallet/settings.tsx`, `web/src/features/wallet/settings/*`, `web/src/features/wallet/overview/FundingGuidance.tsx`, `web/package.json`, `web/pnpm-lock.yaml`
- Create: `web/src/features/wallet/api/noticeSettings.ts`
- Test: `web/src/routes/wallet/settings.test.tsx`, `web/src/features/wallet/overview/FundingGuidance.test.tsx`

**Interfaces:**
- Produces: `#notifications` showing eligibility ("You receive wallet notices" / "You receive only notices addressed to you"), email availability ("Email is not configured on this instance" disables the choice) and the radio all / urgent only / none, explained as a filter on notices you already receive; a QR code (`qrcode-generator`) of the plain address in `FundingGuidance` with "Only send USDC on <network>".

- [ ] **Step 1: Write the failing tests:** `saves the email mode`, `shows email unavailable without smtp`, `explains addressed-only eligibility for readers`, `qr encodes the plain address only`, `qr shows the network warning`.
- [ ] **Step 2:** Run `pnpm --dir web test -- settings FundingGuidance` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): notification settings and QR funding`.

### Task 36: Allowance utilisation (R2)

**Files:**
- Modify: `web/src/routes/wallet/allowances/index.tsx`, `web/src/features/wallet/allowances/*`
- Test: `web/src/routes/wallet/allowances/index.test.tsx`

**Interfaces:**
- Consumes: `personHref` (Task 35, built in W8a).
- Produces: utilisation meters (settled + pending vs limit, today and month) with 80 % and 100 % states matching `allowance.80`/`allowance.100`; sort by utilisation; rows link to `personHref(user.id)`.

- [ ] **Step 1: Write the failing tests:** `meter marks eighty and hundred percent`, `sorts by utilisation`, `pending counts toward the meter`, `rows link to the person page`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/allowances/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command and `pnpm --dir web lint` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowance utilisation`.

### Task 40: R2 page registration

**Files:**
- Modify: `web/spa-routes.json` (`/wallet/allowances/{user_id}`, `/wallet/merchants/{merchant_id}`, `/wallet/mandates/{mandate_id}`), `app/web/spa.py` (`ENTITIES`: `wallet_person` via `users_repo().get_by_id`, `wallet_merchant`, `wallet_mandate`, each `False` on `RequiresPostgresBackend`), `src/audit_posture.py` (page GETs only), `web/gates/pages.json`, `web/src/routeTree.gen.ts`, the web-guide skill's Wallet page
- Test: `tests/test_spa_shell.py`

- [ ] **Step 1: Write the failing test:** `test_wallet_detail_entities_404`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_spa_shell.py -k wallet -q` → FAIL.
- [ ] **Step 3:** Register; regenerate `routeTree.gen.ts` once after W8a and W8b are integrated.
- [ ] **Step 4:** Run Gate D → PASS.
- [ ] **Step 5:** Commit `chore(wallet): register R2 wallet pages`.

### Task 38: R2 user documentation

**Files:**
- Modify: `app/user_docs/agent-wallet.md`

- [ ] **Step 1:** Add the attention queue (live conditions vs notices; acknowledge vs resolve), the trend's basis, the detail pages, notification settings (eligibility and email availability), QR funding, and "Ask an agent": what it passes, that it opens a normal chat you send yourself, and that the agent reads finance data only through read tools and cannot change a control.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_user_docs.py tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance workspace R2 guide`.

### Task 39: `/wallet/access` purchased-access workspace (blocked on shared access)

**Depends on:** `claude/wallet-shared-access-impl` merged into `main` (its Task 14 finance routes `GET /api/v1/wallet/finance/access`, `GET …/access/usage`, `PUT …/access/{id}/revocation`, `PUT …/access/{id}/sharing`, `DELETE …/access/{id}/sharing-lock`, `POST …/access/{id}/provisioning`, and its minimal Access tab), and Task 38. If Task 41 ran, this task extends `/wallet/access`; otherwise it moves the shipped tab here.

**Files:**
- Create or modify: `web/src/routes/wallet/access.tsx`, `web/src/features/wallet/access/*`, `web/src/features/wallet/api/access.ts`, `web/src/routes/wallet/access.test.tsx`
- Modify: `web/src/features/wallet/shell/nav.ts`, `web/src/features/wallet/ui/ContainmentDialog.tsx` (final `revoke_access` copy), `web/spa-routes.json`, `src/audit_posture.py` (page GET), `web/gates/pages.json`, `web/src/routeTree.gen.ts`, the web-guide skill's Wallet page, `app/user_docs/agent-wallet.md` (link to the purchased-access guide)

**Interfaces:**
- Produces: `IndexPage` root listing Purchased Access (adapter, buying agent, Funding User, merchant link, status, expiry, balance with observation time and "Unknown" when unobserved, sharing with a lock badge, calls by outcome, linked purchase permalink); usage with group-by, CSV link and the overlap note; for `can_control`: Revoke (`revoke_access`, reason, `ControlResult`), Narrow + lock, Unlock, Reprovision (only `provisioning_failed`). The freeze dialog links here from "Purchased access already paid for keeps working".

- [ ] **Step 1: Write the failing tests:** `renders access with unknown balance and observation time`, `revoke asks for a reason and states what continues`, `reprovision only for provisioning_failed`, `group usage shows the overlap note`, `reader sees no actions`, `links the purchase permalink`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/access` → FAIL.
- [ ] **Step 3:** Implement and register.
- [ ] **Step 4:** Run Gate E → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access workspace`.

---

## Self-review

- **R1 coverage:** 1 identity (readable first, stable id, rename/delete, set-by person) → 4, 5, 6a, 8b, 9; 2 picker respecting boundaries + frozen label → 6a, 9, 20; 3 definitions, Pending Purchases, signed separately, reconciliation status, never zero, as-of → 4, 6b, 7, 8a, 15, 16; 4 reconciliation equation, unexplained difference, drill-down/export, pending and available separately, reservation vs chain date with the bridge → 5, 6b, 10, 19; 5 complete records (paging, sort, uncapped exact CSV with ids, filters, names, purpose, network) → 6a, 7, 8b, 12, 13, 17; 6 URLs and query-string filters → 3, 17-25; 7 purchases columns, payment vs delivery, HTTP in detail, presets → 7, 8b, 17; 8 purchase permalink with Funding User, agent, mandate, purpose, timeline, evidence, delivery → 5, 8b, 18, 25; 9 merchants (count, limits language, unclipped actions, clickable URL) → 8c, 22, 25; 10 attention banners with next action and defined overdue threshold → 6c, 7, 8a, 15; 11 containment contract (freeze person, revoke mandate, block merchant, freeze wallet, revoke access when shipped; effect before and after; exposure; who/when/reason; before/after audit; persistent banner) → 2, 4, 5, 8c, 9, 10, 14, 15, 18, 20-22, 41; 12 mandate and allowance visibility with usage windows and effective limits → 6c, 9, 20, 21; 13 funding guidance → 8a, 15, 16, 24; 14 notices → 8c, 23; 15 Finance Reader → 11, 14 and every page's `can_control`.
- **R2 coverage:** attention queue with acknowledge/resolve → 7, 27, 33; trend, top merchants/people/agents, largest purchases → 28, 33; mandate and person/merchant detail → 29, 35, 40; allowance utilisation → 36; Analyze / Explain after complete MCP data (dates, timezone, paging, notice read, untrusted text, no controls) → 13, 27, 31, 34, 33; notification settings → 27, 37; `/wallet/access` → 39 (41 if shared access lands first); QR → 37. R3 stays out of scope.
- **Plan review findings:** 1 → Ruling 3, Tasks 2, 5, 6b, 10; 2 → Ruling 4, Tasks 6b, 8a, 10; 3 → waves/gates table, Tasks 6 and 8 split, `routeTree.gen.ts` owners 3/25/40/39, W4a and W8b sequencing; 4 → Task 3 and the Global Constraint on archetypes, no `/_legacy`; 5 → Ruling 11, Tasks 7, 27, 33; 6 → Ruling 14, Tasks 27, 31, 34; 7 → Task 11, matrix in Tasks 14 and 32; 8 → Ruling 8, Tasks 4, 5, 8c, 9, 18, 20-22; 9 → Ruling 9, Tasks 6c, 9, 21; 10 → Ruling 5-6, Tasks 2, 5, 8b, 18; 11 → Ruling 10, Tasks 6a, 9, 17, 20; 12 → Ruling 7, Tasks 6a, 7, 8b, 13; 13 → Task 2; 14 → Ruling 13, Tasks 27, 37; 15 → Tasks 5, 8b, 17, 22, 25, 33, 41 and the gates.
- **Type consistency:** refs, `ExposureView`, `LiveConditionView`, `NoticeItemView` and `AttentionView` are defined once in `app/api/wallet_refs.py` (Task 7, workflow fields filled by 27) and reach the SPA through `schema.d.ts`; `FinanceMandateView` is Task 9's and reused by 29; control results are `{before, after, exposure}` everywhere and render through `ControlResult`; cursors are Task 7's on every paged route; `exposureApi`, `peopleApi`, `fundingUsersApi` and `FundingGuidance` are Task 15's.
- **Numbering:** task numbers are identifiers; execution order is the waves table.
