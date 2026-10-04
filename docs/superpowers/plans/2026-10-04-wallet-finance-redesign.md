# Wallet Finance Page Redesign (R1 + R2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. For parallel execution use `/agnes-build`: the waves, the dependency graph and the file-ownership table below are the decomposition.

**Goal:** Turn `/wallet` from a single tabbed page into a finance workspace with a URL per section and per purchase, readable identities, honest money definitions, a reconciliation view, complete records and exports, a containment contract on every control, and separate read access for a controller (R1); then an attention queue, trends, detail pages, agent assistance, notification settings, QR funding and the purchased-access workspace (R2).

**Architecture:** The backend gains one Postgres-only read-model repository (`wallet_finance`) for pages, cursors, reconciliation, exposure and usage, a few attribution columns written by the existing `wallet` repository, pure semantics modules (attention items, delivery outcome, cursors) and three router modules (`wallet_finance.py`, `wallet_mandates.py`, new `wallet_reports.py`). Every new read is REST + CLI + MCP; every new write is REST + CLI, human-only, never MCP. The SPA splits `/wallet` into file routes under `web/src/routes/wallet/` that share a wallet shell (persistent header, banners, section navigation), a per-area API layer and a shared formatting/identity kit.

**Tech Stack:** FastAPI + Pydantic, SQLAlchemy 2 + Alembic (Postgres only), Typer CLI, MCP foundation tools, React + TanStack Router/Query (`web/`), vitest.

**Spec (binding):** the approved fix list `final.md` (R1 items 1-15, R2 list) with its analysis `astra1.md`, `astra2.md` and the owner summary `synthesis.md`, all in the planning scratchpad `wallet/ux/`. Builds on `docs/superpowers/plans/2026-10-03-wallet-finance-page.md` (the current page) and, for Task 39 only, `docs/superpowers/plans/2026-10-04-wallet-shared-access.md` Tasks 14 and 16 on branch `claude/wallet-shared-access-impl`.

## Global Constraints

- Postgres-only app-state. One Alembic revision (Task 2) taking the next free number at build time (`0188` is reserved by the shared-access plan; re-check the head on `origin/main`), appended to `migrations/shipped_revision_ids.txt`; models stay in `src/models/wallet.py`. New repository `src/repositories/wallet_finance_pg.py` registered PG-only as `"wallet_finance"`, reached only through `wallet_finance_repo()`. No DuckDB module, no `src/db.py` step. On the DuckDB backend every new route answers the typed `501 requires_postgres_backend`.
- No comments in added or changed lines, in any language. The why goes in the PR description.
- Money is `int` USDC atomic units below the API boundary and exact USD decimal strings at it, converted only in `src/wallet/units.py`. No `float`. The UI never rounds: `0.000001` shows as `$0.000001`.
- Unavailable is never zero: any figure that cannot be computed is `null` in the API and "Unknown" with the reason in the UI. A day without purchases is a real zero.
- Periods are UTC calendar days and months; every period response carries `"timezone": "UTC"` and an `as_of` timestamp. Allowance usage and Overview totals use **reservation date** (`reserved_at`); cash and reconciliation use **settlement date** (`wallet_journal.occurred_at`). Both are labelled with their basis wherever shown.
- Identity: every person or agent the API returns is a `PersonRef {id, name, email, deleted}` or `AgentRef {id, name, deleted}` resolved by SQL join at read time; a missing row gives `deleted: true` with the stable id. The UI shows the name first and the id on demand; a deleted one reads "Deleted user" / "Deleted agent" plus the id.
- Access: finance **reads and exports** require `require_any_resource_access(ResourceType.WALLET, ("default", "finance-read"))` (Task 11); **controls** require `require_human_credential` + `require_resource_access(ResourceType.WALLET, "default")`. Admins pass both. Agents and agent PATs never reach a control (they fail `require_human_credential`); finance controls are never MCP tools.
- Every control change (wallet freeze/unfreeze, allowance set/freeze, mandate revoke, merchant status, notice acknowledge/resolve) is audited through `src/wallet/control_audit.py::log_control_change` with actor, time, reason and before/after values; every action string is in `src/audit_events.py` `CATALOG`.
- Settings are `wallet:` keys read with `get_value("wallet", key, default=...)` inside the function that uses them and declared in `_KNOWN_FIELDS["wallet"]` of `app/api/admin.py`. New keys: `reconciliation_stale_minutes` 30, `attention_window_days` 7. Reused: `low_balance_usd` "10" (low-balance threshold), `unresolved_alert_minutes` 15 (a signed purchase older than this is **overdue settlement**). No environment variable, switch, Terraform or Secret Manager entry.
- Every new route: Pydantic `response_model`, audit posture in `src/audit_posture.py`, an entry in the triple-surface map `tests/test_documentation_api_triple_surface.py` (`_COHORT` for reads, `_EXEMPT` pointing at the CONTRIBUTING.md human-only spending-authority paragraph for writes), smoke `COVERED_ROUTES` in `tests/db_pg/test_endpoints_smoke.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json` (`make update-openapi-snapshot`) and `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`); no verb segment in any path (`tests/test_api_design_rules.py`); typed error codes in `detail.code`.
- Merchant `purpose`, `url`, `display_name`, `operator_claim`, refusal text and notice payload text are untrusted: rendered as plain text (never markdown or HTML), never placed into an agent prompt, and described as untrusted in every MCP tool docstring that returns them.
- UI copy uses glossary words (Task 1): Funding User, Spending Allowance, Spending Mandate, Wallet Purchase, Merchant, Settlement, Pending Purchases, Payment State, Delivery Outcome, Wallet Reconciliation, Wallet Notice, Finance Reader, Remaining Exposure. Merchant status shows as "Standard limits" (`observed`), "Custom limits" (`promoted`), "Blocked" (`blocked`); the action is "Set merchant limits", never "Promote". HTTP status codes appear only in a purchase's technical details.
- Frontend: `web/src/patterns/` archetypes (`IndexPage`, `DetailPage`, `FormPage`) and `--ds-*` tokens only; no new chart or UI dependency except `qrcode-generator` in Task 37; no `@keboola/design` import in a route file. Search params use a hand-written `validateSearch` that drops unknown values.
- Each task adds its own `changelog.d/wallet-<task-slug>.md` fragment (`### Added|Changed|Fixed`; shape changes to the experimental wallet endpoints are `### Changed` with `**BREAKING**`).
- Tests: `shared_app` / `seeded_app`; anything on Postgres under `tests/db_pg/`. Builders run their own test files and `--lane impacted` only (`source .venv/bin/activate` first); the single `fast` lane runs once before the push.

## Review Focus

1. **Unavailable shown as zero:** a chain read failure, a wallet with no deposits yet, or a reconciliation without a chain balance shows "Unknown" with the reason; available-to-spend is ledger-based and says so, never derived from an unknown balance. Task 10 `test_reconciliation_chain_unknown_difference_null`, Task 16 `shows the balance as unknown and keeps ledger-based available`, Task 19 `shows the difference as unknown when the chain balance is unknown`.
2. **Tiny and exact amounts:** `0.000001` USD stays `0.000001` in tables, totals, CSV and CLI output; no `toFixed(2)`. Task 4 `money keeps every decimal`, Task 8 `test_csv_amounts_are_exact_strings`, Task 12 `test_amounts_printed_exactly`.
3. **Midnight-crossing purchases:** a purchase reserved 23:59 UTC that settles 00:01 the next day counts in the earlier day on Overview and allowance usage, in the later day in reconciliation, and appears once in the bridge. Task 6 `test_bridge_counts_cross_midnight_purchase_once`, Task 28 `test_trend_basis_differs_across_midnight`.
4. **Renamed or deleted people and agents:** history keeps the stable id; a rename shows the new name; a deleted user or agent still exports its id and shows "Deleted". Task 6 `test_deleted_user_and_agent_keep_ids`, Task 4 `PersonName shows a deleted user with the id`.
5. **Complete and stable records:** equal `reserved_at` or equal amounts across a page boundary neither duplicate nor skip a row; the CSV export streams past 1000 rows; a tampered cursor is refused. Task 6 `test_cursor_ties_neither_duplicate_nor_skip`, Task 8 `test_csv_streams_more_than_1000_rows`, Task 7 `test_tampered_cursor_rejected`.

---

## Rulings made by this plan

1. **Controller access** is a second grantable item `finance-read` of the existing `ResourceType.WALLET` (no migration): reads and exports only. It shows the page, hides every control (`can_control: false` on Overview) and does not make the person a notice recipient.
2. **Identity** is resolved by SQL join at read time, not snapshotted: attribution survives renames (new name) and deletions (stable id, `deleted: true`). Audit records keep the actor id of the time.
3. **Reservation vs settlement:** Overview "Settled today / this month" and allowance usage stay on reservation date (the limits' basis); cash is on the reconciliation page by settlement date; the bridge between them is computed server-side.
4. **Available to spend** = ledger balance − Pending Purchases, from one Postgres snapshot (a settlement moves a purchase out of pending and into the ledger in one transaction). It is never computed from the live chain balance; the chain balance is compared with the ledger as the unexplained difference.
5. **Payment State** is the purchase `state`; **Delivery Outcome** is derived: `response_received` (2xx with a stored body), `merchant_error` (non-2xx), `no_response` (sent, nothing stored), `not_sent` (never sent). Never "success"; "released" is not a refund.
6. **Pagination** is a keyset cursor over `(sort value, id)`, opaque and HMAC-free base64url with the sort name embedded; page size ≤ 200; the CSV export streams every row with no cap and carries the applied filters as an `export_filters` column (canonical query string) and in the file name.
7. **Containment effects** are fixed copy per control in the UI; the server returns the scope's Remaining Exposure (`reserved_usd`, `signed_usd`) before the action (`GET /finance/exposure`) and after it (in the control's response). Freezing the wallet, freezing a person, blocking a merchant and revoking a mandate require a reason; unfreezing takes an optional one.
8. **Mandate "remaining"** is shown as "Mandate remaining" next to the effective limits that also bind it (allowance remaining today/month, allowance frozen, per-purchase cap, `max_purchase_usd`, wallet status) and is never labelled spending power.
9. **Merchant and person detail pages (R2)** are composed client-side from the list endpoints' filters; only a mandate gets a detail endpoint.
10. **Notification settings (R2)** are per person: email for `all` notices, `urgent` only (`wallet.scan_halted`, `wallet.outflow_unexplained`, `wallet.rpc_mismatch`, `wallet.low_balance`, `purchase.unresolved`) or `none`; in-app delivery always happens. No digest job.
11. **Agent assistance (R2)** is a link to `/chat?q=` (the existing prefill, never auto-sent), shown only when `can_chat`. The prompt carries filters, explicit dates, timezone and record ids only, never purpose, URL, merchant or message text, and names the read-only tools; finance controls stay unreachable from agents.
12. **QR funding** encodes the plain wallet address only (no EIP-681 amount or token), next to the network and asset warning.
13. **Registration ownership:** files every route touches (audit posture, catalog, triple map, smoke, parity sweeps, API reference, OpenAPI snapshot, `schema.d.ts`, `_KNOWN_FIELDS`, `instance.yaml.example`, SPA manifest) are edited only by the wave's registration task, from the "Registration" lines in the tasks' Interfaces blocks. Cross-file guards run at the wave gate after integration.
14. **Breaking API shapes are allowed** for the experimental wallet finance routes (`outstanding_usd` → `pending_usd`, `scan_*` → `reconciliation`, purchases list → page envelope, allowance strings → refs); CLI and MCP change in the same release.

---

## Waves and dependency graph

| Wave | Tasks (parallel inside a wave) | Depends on |
|---|---|---|
| W0 | 1 Glossary · 2 Migration · 3 SPA scaffold · 4 UI kit | — |
| W1 | 5 Control attribution · 6 Read-model repo · 7 Pure semantics · 11 Finance Reader access | 5, 6 → 2 |
| W2 | 8 Finance API · 9 Allowances/mandates API · 10 Reports API · 12 CLI · 13 MCP | 8, 9 → 5, 6, 7, 11; 10 → 6, 7, 11; 12, 13 → the Interfaces of 8-10 (fake HTTP in tests) |
| W3 | 14 R1 registration | 8-13 |
| W4 | 15 Shell v2 · 16 Overview · 17 Purchases · 18 Purchase detail · 19 Reconciliation · 20 Allowances · 21 Mandates · 22 Merchants · 23 Notices · 24 Settings · 25 R1 page registration | 3, 4, 14; 16-24 consume 15's `api/exposure.ts`, `api/people.ts` and fixtures by their Interfaces |
| W5 | 26 R1 user docs | W4 |
| W6 | 27 Notice queue + settings API · 28 Trend/top API · 29 Mandate detail API · 30 CLI R2 · 31 MCP R2 · 34 Agent assist | W5 (R1 shipped); 34 → 13, 17, 23 |
| W7 | 32 R2 registration | 27-31 |
| W8 | 33 Overview workspace · 35 Detail pages · 36 Allowance utilisation · 37 Notification settings + QR | 32, 34 |
| W9 | 38 R2 user docs | W8 |
| W10 | 39 `/wallet/access` workspace | `claude/wallet-shared-access-impl` merged into `main`, 38 |

**Wave gate** (after a wave integrates, before the next starts): `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py tests/test_openapi_snapshot.py tests/test_api_response_typing_ratchet.py tests/test_api_docs_coverage.py tests/test_api_design_rules.py tests/test_spa_shell.py tests/test_mcp_tool_parity.py tests/test_changelog_integrity.py tests/test_user_docs.py tests/test_web_guide_skill_sync.py -q`; `pnpm --dir web check`; `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q`. R1 ends after W5 and ships as its own PR; R2 (W6-W9) is a second PR; Task 39 a third.

## File ownership

One owner per file per wave; an empty cell means nobody edits it in that wave.

| File | W0 | W1 | W2 | W3 | W4 | W5 | W6 | W7 | W8 | W9 | W10 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `GLOSSARY.md` | 1 | | | | | | | | | | |
| `migrations/versions/<next>_wallet_finance_controls.py`, `src/models/wallet.py`, `migrations/shipped_revision_ids.txt` | 2 | | | | | | | | | | |
| `src/repositories/wallet_pg.py`, `src/wallet/control_audit.py` | | 5 | | | | | 27 | | | | |
| `src/repositories/wallet_finance_pg.py`, `src/repositories/__init__.py` | | 6 | | | | | 28 | | | | |
| `src/wallet/attention.py`, `src/wallet/purchase_semantics.py`, `src/wallet/cursor.py`, `app/api/wallet_refs.py` | | 7 | | | | | | | | | |
| `app/resource_types.py`, `app/auth/access.py` | | 11 | | | | | | | | | |
| `app/api/wallet_finance.py` | | 5 (call sites) | 8 | | | | 27 | | | | |
| `app/api/wallet_mandates.py` | | 5 (call sites) | 9 | | | | 29 | | | | |
| `app/api/wallet_reports.py` | | | 10 | | | | 28 | | | | |
| `app/main.py` | | | 10 | | | | | 32 | | | |
| `app/api/wallet_notice_settings.py`, `src/wallet/notices.py` | | | | | | | 27 | | | | |
| `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py` | | | 12 | | | | 30 | | | | |
| `app/api/mcp/foundation_tools.py`, `tests/test_mcp_wallet_finance_tools.py` | | | 13 | | | | 31 | | | | |
| `src/audit_events.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, parity sweeps, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, `app/api/admin.py`, `config/instance.yaml.example` | | | | 14 | | | | 32 | | | |
| `src/audit_posture.py` | 3 | | | 14 | 25 | | | 32 | 35 | | 39 |
| `web/spa-routes.json`, `app/web/spa.py`, `web/gates/pages.json`, `app/initial_workspace_default/.claude/skills/agnes-web-guide/` | 3 | | | | 25 | | | | 35 | | 39 |
| `web/src/routes/wallet.tsx`, `web/src/routes/wallet.test.tsx` (deleted), old `features/wallet/{api,types}.ts`, `WalletTabs.tsx` (deleted) | 3 | | | | | | | | | | |
| `web/src/features/wallet/shell/*`, `features/wallet/testing/*`, `features/wallet/api/{client,exposure,people}.ts` | 3 | | | | 15 | | | | | | 39 (`shell/WalletNav.tsx` only) |
| `web/src/features/wallet/ui/*` | 4 | | | 14 (`Identity.tsx` type import) | | | | | 35 (`Identity.tsx` links) | | 39 (`ContainmentDialog.tsx` copy) |
| `web/src/routes/wallet/index.tsx`, `features/wallet/overview/*`, `api/overview.ts` | 3 | | | | 16 | | | | 33 | | |
| `features/wallet/overview/FundingGuidance.tsx` | | | | | 16 | | | | 37 | | |
| `web/src/routes/wallet/purchases/index.tsx`, `features/wallet/purchases/*`, `api/purchases.ts` | 3 | | | | 17 | | 34 (route header action) | | | | |
| `web/src/routes/wallet/purchases/$purchase_id.tsx`, `features/wallet/purchase-detail/*` | | | | | 18 | | | | | | |
| `web/src/routes/wallet/reconciliation.tsx`, `features/wallet/reconciliation/*`, `api/reconciliation.ts` | | | | | 19 | | | | | | |
| `web/src/routes/wallet/allowances/index.tsx`, `features/wallet/allowances/*`, `api/allowances.ts` | 3 | | | | 20 | | | | 36 | | |
| `web/src/routes/wallet/mandates/index.tsx`, `features/wallet/mandates/*`, `api/mandates.ts` | | | | | 21 | | | | | | |
| `web/src/routes/wallet/merchants/index.tsx`, `features/wallet/merchants/*`, `api/merchants.ts` | 3 | | | | 22 | | | | | | |
| `web/src/routes/wallet/notices.tsx`, `features/wallet/notices/*`, `api/notices.ts` | 3 | | | | 23 | | 34 (row action) | | | | |
| `web/src/routes/wallet/settings.tsx`, `features/wallet/settings/*`, `api/controls.ts`, `api/noticeSettings.ts` | 3 | | | | 24 | | | | 37 | | |
| `web/src/features/wallet/assist/*` | | | | | | | 34 | | | | |
| `web/src/routes/wallet/{allowances/$user_id,merchants/$merchant_id,mandates/$mandate_id}.tsx`, `features/wallet/detail/*` | | | | | | | | | 35 | | |
| `web/package.json`, `web/pnpm-lock.yaml` | | | | | | | | | 37 | | |
| `web/src/routes/wallet/access.tsx`, `features/wallet/access/*`, `api/access.ts` | | | | | | | | | | | 39 |
| `app/user_docs/agent-wallet.md` | | | | | | 26 | | | | 38 | 39 |
| `changelog.d/wallet-<slug>.md` | every task its own file | | | | | | | | | | |

---

### Task 1: Domain language

**Files:**
- Modify: `GLOSSARY.md` (`## Agent Wallet`)

**Interfaces:**
- Produces the terms later tasks use, each with `_Avoid_:`: **Pending Purchases** (reserved or signed Wallet Purchases not yet settled or released; signed ones are a subset; avoid "outstanding"), **Payment State** (where the money is: reserved, signed, settled, released, refused), **Delivery Outcome** (what the Merchant returned, independent of payment and never proof of a useful result; avoid "success"), **Wallet Reconciliation** (opening balance + deposits − settled outflows ± adjustments = closing balance, compared with the chain), **Wallet Notice** (an alert the wallet raises, acknowledged and resolved by a person; avoid "alert" alone), **Finance Reader** (may read and export wallet records, may not change a control; avoid "auditor role"), **Remaining Exposure** (pending money a control does not stop).

- [ ] **Step 1:** Load the `agnes-domain-language` skill; test each term against two Review Focus cases; write the entries.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance terms in the glossary`.

### Task 2: Migration for control attribution and notice workflow

**Files:**
- Create: `migrations/versions/<next>_wallet_finance_controls.py`
- Modify: `src/models/wallet.py`, `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_wallet_finance_controls_migration.py`

**Interfaces:**
- Produces nullable columns, no foreign keys: `wallets.status_changed_by`, `status_changed_at`, `status_reason`, `scan_checked_at`; `wallet_allowances.frozen_by`, `frozen_at`, `frozen_reason`; `spending_mandates.revoked_at`, `revoke_reason`; `merchants.status_changed_by`, `status_changed_at`; `wallet_notices.acknowledged_by`, `acknowledged_at`, `resolved_by`, `resolved_at`, `resolution_note`. New table `wallet_notice_settings (user_id PK, email_mode TEXT NOT NULL CHECK (email_mode IN ('all','urgent','none')), updated_at)`. Indexes `wallet_purchases (reserved_at DESC, id DESC)`, `wallet_purchases (amount_atomic DESC, id DESC)`, `wallet_journal (account, occurred_at, id)`.

- [ ] **Step 1: Write the failing tests:** `test_upgrade_adds_attribution_columns`, `test_notice_settings_mode_check`, `test_downgrade_round_trip`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_controls_migration.py -q` → FAIL.
- [ ] **Step 3:** Write the revision (`down_revision` = the current head) and the model fields.
- [ ] **Step 4:** Same command plus the shipped-revision guard → PASS.
- [ ] **Step 5:** Commit `feat(wallet): attribution and notice workflow columns`.

### Task 3: SPA scaffold — a URL per section

**Files:**
- Delete: `web/src/routes/wallet.tsx`, `web/src/routes/wallet.test.tsx`, `web/src/features/wallet/api.ts`, `web/src/features/wallet/types.ts`, `web/src/features/wallet/WalletTabs.tsx`
- Create: `web/src/routes/wallet/index.tsx`, `wallet/purchases/index.tsx`, `wallet/merchants/index.tsx`, `wallet/allowances/index.tsx`, `wallet/notices.tsx`, `wallet/settings.tsx`, each with a `.test.tsx`; `web/src/features/wallet/shell/WalletPage.tsx`, `shell/WalletNav.tsx`, `shell/useWalletOverview.ts`; `web/src/features/wallet/api/client.ts`, `api/overview.ts`, `api/purchases.ts`, `api/merchants.ts`, `api/allowances.ts`, `api/notices.ts`, `api/controls.ts`; `web/src/features/wallet/testing/harness.tsx`, `testing/fixtures.ts`; each existing panel moved into `features/wallet/<area>/`
- Modify: `web/spa-routes.json`, `src/audit_posture.py` (page GETs and `/_legacy` twins), `web/gates/pages.json`, the web-guide skill's Wallet page

**Interfaces:**
- Produces: `WalletPage({section: WalletSection, notice?, actions?, children})` composing `IndexPage` (sections mode) with eyebrow "Finance", title "Agent Wallet" and `WalletNav`; `WalletSection = 'overview'|'purchases'|'reconciliation'|'allowances'|'mandates'|'merchants'|'notices'|'settings'|'access'`; `WalletNav` renders `WALLET_SECTIONS` (all R1 sections in the order Overview, Purchases, Reconciliation, Allowances, Mandates, Merchants, Notices, Settings) as links with `aria-current="page"`. `useWalletOverview()` → query on `overviewKeys.all`. Each `api/<area>.ts` exports `<area>Keys` and `<area>Api(api: ApiClient)`; `client.ts` exports `call<T>`. Harness: `stubFetch()`, `handle(method, path, fn)`, `requests`, `renderAt(path)`, `json(body, status)`.
- spa-routes entries `/wallet`, `/wallet/purchases`, `/wallet/merchants`, `/wallet/allowances`, `/wallet/notices`, `/wallet/settings`: `spa: true, chrome: "app", access: "wallet", admin: false, legacy: false`.

- [ ] **Step 1: Write the failing tests:** move every `wallet.test.tsx` case into its section's route test, unchanged except the entry path; add `each section has its own URL`, `nav marks the current section`, `a deep link opens that section`.
- [ ] **Step 2:** Run `pnpm --dir web test -- wallet` → FAIL.
- [ ] **Step 3:** Implement routes, shell, API split and manifest entries; `/wallet/settings` hosts the former Security panel.
- [ ] **Step 4:** Run `pnpm --dir web check` and `.venv/bin/pytest tests/test_spa_shell.py tests/test_audit_read_posture.py tests/test_web_guide_skill_sync.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): a URL for each wallet section`.

### Task 4: Shared formatting and identity kit

**Files:**
- Create: `web/src/features/wallet/ui/money.ts`, `ui/Identity.tsx`, `ui/AsOf.tsx`, `ui/Address.tsx`, `ui/MetricLabel.tsx`, `ui/definitions.ts`, `ui/ContainmentDialog.tsx`, `ui/states.ts`
- Test: `web/src/features/wallet/ui/ui.test.tsx`

**Interfaces:**
- Produces: `money(usd: string | null | undefined): string` (`"$" + value` verbatim; `null`/`undefined` → `"Unknown"`); `<PersonName person={PersonRef | null} />`, `<AgentName agent={AgentRef | null} />` (name, else email, else "Deleted user · <id>"; id in a copy affordance); `<AsOf at timezone="UTC" />`; `<Address value network? />` (`0x1234…abcd`, copy, explorer link when the network is known); `<MetricLabel id={MetricId} />` (label + definition popover + link `/documentation/agent-wallet#<anchor>`); `METRIC_DEFINITIONS: Record<MetricId, {label, definition, basis: 'reservation'|'settlement'|'live'|'ledger', anchor}>` for `balance`, `available`, `pending`, `signed_pending`, `settled_today`, `settled_month`, `reconciliation`, `mandate_remaining`, `allowance_used`; `PAYMENT_STATE_TEXT`, `DELIVERY_OUTCOME_TEXT`, `MERCHANT_STATUS_TEXT` (label + explanation); `<ContainmentDialog control: 'freeze_wallet'|'unfreeze_wallet'|'freeze_person'|'revoke_mandate'|'block_merchant'|'revoke_access' scopeLabel exposure={{reserved_usd, signed_usd} | undefined} reasonRequired onConfirm(reason: string) />` stating what stops, what continues ("Signed payments can still settle"; for `freeze_wallet` also "Purchased access already paid for keeps working") and the Remaining Exposure. `PersonRef`/`AgentRef` are local TS types mirroring Task 7's models until Task 14 switches them to the generated schema.

- [ ] **Step 1: Write the failing tests:** `money keeps every decimal` (`money('0.000001') === '$0.000001'`), `money shows unknown for null`, `PersonName shows a deleted user with the id`, `PersonName prefers the name and offers the id`, `Address shortens and copies the full value`, `MetricLabel opens the definition`, `ContainmentDialog requires a reason when asked`, `ContainmentDialog states what keeps running`.
- [ ] **Step 2:** Run `pnpm --dir web test -- ui.test` → FAIL.
- [ ] **Step 3:** Implement with `--ds-*` tokens and the DS `Badge`.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): money, identity and containment components`.

### Task 5: Control attribution in the wallet repository

**Files:**
- Create: `src/wallet/control_audit.py`
- Modify: `src/repositories/wallet_pg.py`, call sites in `app/api/wallet_finance.py` and `app/api/wallet_mandates.py` (signature adaptation only)
- Test: `tests/db_pg/test_wallet_control_attribution_pg.py`, `tests/wallet/test_control_audit.py`

**Interfaces:**
- Consumes: Task 2 columns.
- Produces: `transition_live_wallet(from_status, to_status, *, by: str, reason: str | None)` stamps `status_changed_*`; `upsert_allowance(user_id, daily_atomic, monthly_atomic, frozen, set_by, *, frozen_reason: str | None = None) -> tuple[dict | None, dict]` (before, after) stamps `frozen_by/at/reason` when `frozen` turns true and clears them when it turns false; `revoke_mandate(mandate_id, by, reason: str | None = None) -> bool` stamps `revoked_at`, `revoke_reason`; `update_merchant(..., *, by: str) -> tuple[dict, dict] | None` stamps `status_changed_*`; `ingest_scan` and `init_scan_cursor` set `scan_checked_at`; `list_allowances()` adds `set_by_email/name/exists` and `frozen_by_email/name/exists` by LEFT JOIN. `log_control_change(actor_id: str, action: str, resource: str, before: dict | None, after: dict, reason: str | None) -> None` wraps `log_safe` with params `{before, after, reason}` (amounts as USD strings).

- [ ] **Step 1: Write the failing tests:** `test_freeze_records_who_when_why`, `test_allowance_freeze_then_unfreeze_clears_reason`, `test_allowance_upsert_returns_before_and_after`, `test_mandate_revoke_records_reason`, `test_merchant_update_returns_before_and_after`, `test_scan_stamps_checked_at`, `test_log_control_change_carries_before_after_reason`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_control_attribution_pg.py tests/wallet/test_control_audit.py -q` → FAIL.
- [ ] **Step 3:** Implement; adapt the existing call sites without changing their responses.
- [ ] **Step 4:** Same command plus `tests/wallet/ tests/db_pg/ -k wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): who, when and why on every control`.

### Task 6: Finance read-model repository

**Files:**
- Create: `src/repositories/wallet_finance_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY["wallet_finance"]`, PG only; `wallet_finance_repo()`)
- Test: `tests/db_pg/test_wallet_finance_repo_pg.py`

**Interfaces:**
- Consumes: Task 2 columns and indexes.
- Produces `WalletFinancePgRepository` (cursor positions are plain `(sort_value, id)` tuples; encoding is Task 7's):
  - `PurchaseFilter(user_id, agent_id, merchant_id, mandate_id, states: tuple[str, ...], since, until)`; `purchase_page(f, *, sort: Literal['reserved_at','amount'], order: Literal['desc','asc'], after: tuple | None, limit: int) -> tuple[list[dict], tuple | None]`; `purchase_count(f) -> int`; `iter_purchases(f, *, sort, order, batch: int = 1000) -> Iterator[dict]`. Rows: purchase columns + `funding_user_email`, `funding_user_name`, `funding_user_exists`, `agent_name`, `agent_exists`, `merchant_origin`, `merchant_display_name`, `network`, `mandate_task`.
  - `purchase_detail(purchase_id) -> dict | None`: the row above + `method`, `request_sha256`, `nonce`, `valid_before`, `send_attempts`, `response_status`, `response_sha256`, `response_truncated`, `response_bytes`, `expected_deliverable`, `block_number`, mandate `amount_atomic`/`expires_at`/`status`, and `chain_events: list[dict]` for its nonce.
  - `reconciliation(wallet_id, since, until) -> dict[str, int]`: `opening`, `deposits`, `deposit_count`, `settled_outflows`, `settled_count`, `unexplained_outflows`, `unexplained_count`, `adjustments` (every other journal kind on `wallet:<id>`), `closing`, `pending`, `signed_pending`, and bridge `reserved_in_period_settled`, `settled_in_period`, `reserved_before_settled_in`, `reserved_in_settled_after`, `reserved_in_still_pending`; one `REPEATABLE READ` transaction. `ledger_balance(wallet_id) -> int | None` (`None` with no journal entries).
  - `ledger_page(wallet_id, *, since, until, kind: str | None, after, limit) -> tuple[list[dict], tuple | None]` (entries on `wallet:<id>` + `tx_hash`, `purchase_id`); `iter_ledger(...)`.
  - `exposure(scope: Literal['wallet','user','mandate','merchant'], scope_id: str | None) -> dict[str, int]`: `reserved`, `signed`, `count`.
  - `MandateFilter(status, user_id, agent_id, mandate_id)`; `mandate_page(f, *, after, limit) -> tuple[list[dict], tuple | None]` with `settled_atomic`, `pending_atomic` and names.
  - `allowance_usage(day_start, day_end, month_start, month_end) -> dict[str, dict[str, int]]` per user: `today_settled`, `today_pending`, `month_settled`, `month_pending` (reservation date).
  - `last_deposit(wallet_id) -> dict | None`; `overdue_signed(wallet_id, older_than: datetime) -> dict` (`count`, `amount`, `oldest_at`); `unexplained_since(wallet_id, since) -> dict` (`count`, `amount`, `latest_at`); `merchant_counts() -> dict[str, dict[str, int]]` (`purchase_count`, `settled_count`).

- [ ] **Step 1: Write the failing tests:** `test_cursor_ties_neither_duplicate_nor_skip` (25 purchases with one `reserved_at`, pages of 7, every id exactly once), `test_amount_sort_pages`, `test_filters_combine`, `test_iter_purchases_streams_all_rows` (2 500 rows), `test_deleted_user_and_agent_keep_ids`, `test_reconciliation_identity_holds` (`opening + deposits − settled_outflows − unexplained_outflows + adjustments == closing`), `test_bridge_counts_cross_midnight_purchase_once`, `test_ledger_balance_none_without_entries`, `test_exposure_per_scope`, `test_mandate_page_usage`, `test_allowance_usage_reservation_basis`, `test_overdue_signed_threshold`, `test_unexplained_since`, `test_duckdb_backend_raises_requires_postgres`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_repo_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement; every value bound; sort column chosen from a fixed map.
- [ ] **Step 4:** Same command plus `tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance read model with cursors and reconciliation`.

### Task 7: Pure finance semantics and shared API refs

**Files:**
- Create: `src/wallet/attention.py`, `src/wallet/purchase_semantics.py`, `src/wallet/cursor.py`, `app/api/wallet_refs.py`
- Test: `tests/wallet/test_attention.py`, `tests/wallet/test_purchase_semantics.py`, `tests/wallet/test_cursor.py`

**Interfaces:**
- Produces:
  - `AttentionItem(kind: Literal['low_balance','reconciliation_halted','reconciliation_stale','unexplained_outflow','overdue_settlement'], severity: Literal['urgent','warning'], title, detail, action_label, action_href, since: datetime | None)`; `attention_items(*, balance_atomic: int | None, low_balance_atomic: int, halted_reason: str | None, scan_checked_at: datetime | None, stale_after: timedelta, overdue: dict, unexplained: dict, now: datetime) -> list[AttentionItem]` (urgent first; a halt suppresses stale; an unknown balance gives no low-balance item; hrefs `/wallet/settings#reconciliation`, `/wallet/reconciliation`, `/wallet/purchases?state=signed&sort=reserved_at&order=asc`, `/wallet/settings#funding`).
  - `delivery_outcome(state, send_attempts, response_status, response_sha256) -> Literal['response_received','merchant_error','no_response','not_sent']`; `reconciliation_status(halted_reason, scan_checked_at, stale_after, now) -> Literal['current','delayed','halted']`.
  - `encode_cursor(sort: str, value, id: str) -> str`; `decode_cursor(token: str, sort: str) -> tuple` raising `InvalidCursor` (routes answer 422 `invalid_cursor`).
  - Pydantic `PersonRef {id, name, email, deleted}`, `AgentRef {id, name, deleted}`, `MerchantRef {id, origin, display_name}`, `ExposureView {scope, id, reserved_usd, signed_usd, count, as_of}`, `AttentionView` (fields of `AttentionItem`); builders `person_ref(id, email, name, exists) -> PersonRef`, `agent_ref(id, name, exists) -> AgentRef`.

- [ ] **Step 1: Write the failing tests:** `test_halt_outranks_stale`, `test_unknown_balance_gives_no_low_balance_item`, `test_overdue_uses_threshold`, `test_items_carry_next_action`, `test_delivery_outcome_table` (all four), `test_released_is_not_a_refund`, `test_cursor_round_trip`, `test_cursor_sort_mismatch_rejected`, `test_tampered_cursor_rejected`, `test_person_ref_deleted`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/wallet/test_attention.py tests/wallet/test_purchase_semantics.py tests/wallet/test_cursor.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): attention items, delivery outcome and cursors`.

### Task 11: Finance Reader access

**Files:**
- Modify: `app/resource_types.py` (`_wallet_blocks` adds item `finance-read`, "Read and export Agent Wallet records; no controls"; `id_format` names both), `app/auth/access.py`
- Test: `tests/test_wallet_reader_access.py`

**Interfaces:**
- Produces: `require_any_resource_access(resource_type: ResourceType, resource_ids: tuple[str, ...])` dependency (403 `wallet_grant_required` for WALLET); `WALLET_READ_IDS = ("default", "finance-read")`; `wallet_page_visible` accepts either grant; `wallet_can_control(user: dict) -> bool`. Notice recipients stay `default` holders and admins.

- [ ] **Step 1: Write the failing tests:** `test_reader_sees_page`, `test_reader_cannot_control`, `test_no_grant_no_page`, `test_admin_passes_both`, `test_reader_grant_listed_in_access_blocks`, `test_reader_is_not_a_notice_recipient`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_wallet_reader_access.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_route_auth_guard.py tests/test_spa_shell.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): read-only finance access`.

### Task 8: Finance API — overview, purchases, merchants, notices, wallet controls

**Files:**
- Modify: `app/api/wallet_finance.py`
- Test: `tests/db_pg/test_wallet_finance_api_pg.py`

**Interfaces:**
- Consumes: Tasks 5, 6, 7, 11. Reads use the reader dependency; writes `_wallet_manager` + `require_human_credential`.
- Produces:
  - `GET /api/v1/wallet/overview` → `WalletOverview {address, network, funds: 'real'|'test', asset: 'USDC', chain_id, status, status_changed_by: PersonRef|None, status_changed_at, status_reason, balance_usd|None, balance_error|None, balance_as_of|None, ledger_balance_usd|None, available_usd|None, pending_usd, pending_count, signed_pending_usd, signed_count, settled_today_usd, settled_month_usd, period_basis: 'reservation_date', timezone: 'UTC', reconciliation: {status, checked_at, cursor_block, halted_reason}, last_deposit: {amount_usd, at, tx_hash}|None, low_balance_threshold_usd, attention: list[AttentionView], can_control: bool, as_of}`. `available_usd = ledger_balance − pending` (Ruling 4), `null` when `ledger_balance` is `null`.
  - `GET /api/v1/wallet/finance/purchases` params `user_id, agent_id, merchant_id, mandate_id, state` (repeatable), `since, until, sort=reserved_at|amount, order=desc|asc, cursor, limit (1..200, default 50), format=json|csv` → `FinancePurchasePage {purchases: list[FinancePurchaseView], next_cursor, total, applied_filters: dict[str, str | list[str]], timezone, as_of}`; `FinancePurchaseView {id, reserved_at, resolved_at, funding_user: PersonRef, agent: AgentRef, mandate_id, merchant: MerchantRef|None, url, purpose, amount_usd, payment_state, delivery_outcome, refusal, tx_hash, network}`. CSV is a `StreamingResponse` over `iter_purchases`, no cap, columns `purchase_id, reserved_at, resolved_at, funding_user_id, funding_user_email, funding_user_name, agent_id, agent_name, mandate_id, merchant_id, merchant_origin, url, purpose, amount_usd, payment_state, delivery_outcome, network, asset, tx_hash, export_filters`; the formula-prefix guard stays; file name `wallet-purchases_<since|all>_<until|now>.csv`.
  - `GET /api/v1/wallet/finance/purchases/{purchase_id}` → `FinancePurchaseDetail` = view + `expected_deliverable`, `mandate {id, task, amount_usd, expires_at, status}`, `timeline: list[{event: 'reserved'|'signed'|'sent'|'settled'|'released'|'refused', at, detail}]`, `settlement {tx_hash, block_number, explorer_url}|None`, `delivery {outcome, response_status, response_bytes, response_sha256, truncated}`, `technical {session_id, turn_id, method, request_sha256, nonce, valid_before, send_attempts}`; 404 `purchase_not_found`.
  - `GET /api/v1/wallet/merchants` → `MerchantView` + `purchase_count`, `settled_count`, `first_seen_agent: AgentRef|None`, `status_changed_by: PersonRef|None`, `status_changed_at`.
  - `PATCH /api/v1/wallet/merchants/{merchant_id}` (blocking still needs `reason`) → `MerchantControlResult {merchant, exposure: ExposureView}`; audited by `log_control_change` (`wallet.merchant.update`).
  - `POST /api/v1/wallet/freeze` body `{reason: str 1..500}` (422 `reason_required`); `POST /api/v1/wallet/unfreeze` body `{reason?: str}` → `WalletControlResult {wallet: WalletState + status_changed_*, exposure: ExposureView}`.
  - `GET /api/v1/wallet/notices` adds `severity: 'urgent'|'info'` and `related {type: 'purchase'|'merchant'|'person'|'wallet', id, href}|None` from payload keys `purchase_id`, `merchant_id`, `user_id`, `wallet_id`.
- Registration: READ action `wallet.purchase.read` for the detail route; triple map `/api/v1/wallet/finance/purchases/{purchase_id}` → (`admin wallet purchase`, `wallet_purchase`); smoke for the new GET.

- [ ] **Step 1: Write the failing tests:** `test_overview_v2_fields`, `test_overview_reader_cannot_control`, `test_overview_unknown_balance_keeps_ledger_figures`, `test_overview_attention_overdue_and_halted`, `test_purchases_page_and_cursor`, `test_purchases_invalid_cursor_422`, `test_purchases_state_multi_filter`, `test_purchase_names_and_deleted_refs`, `test_csv_streams_more_than_1000_rows`, `test_csv_amounts_are_exact_strings`, `test_csv_carries_export_filters`, `test_purchase_detail_timeline_and_delivery`, `test_purchase_detail_404`, `test_merchant_counts_and_refs`, `test_merchant_update_audits_before_after_reason`, `test_freeze_requires_reason`, `test_freeze_returns_exposure`, `test_reader_cannot_freeze`, `test_agent_pat_cannot_freeze`, `test_notice_related_record`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_finance_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus the existing wallet API tests (`.venv/bin/pytest tests/db_pg -k wallet -q`) → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance overview, complete purchases and attributed controls`.

### Task 9: Allowances, finance mandates and the person picker

**Files:**
- Modify: `app/api/wallet_mandates.py`
- Test: `tests/db_pg/test_wallet_allowance_mandate_api_pg.py`

**Interfaces:**
- Consumes: Tasks 5, 6, 7, 11.
- Produces:
  - `GET /api/v1/wallet/allowances` (reader) → `AllowanceView {user: PersonRef, daily_usd, monthly_usd, used_today_usd, pending_today_usd, used_month_usd, pending_month_usd, period_basis, timezone, frozen, frozen_reason, frozen_by: PersonRef|None, frozen_at, set_by: PersonRef, updated_at}`.
  - `PUT /api/v1/wallet/allowances/{user_id}` body `{daily_usd, monthly_usd, frozen, frozen_reason?}`; turning `frozen` on without a reason → 422 `reason_required`; → `AllowanceControlResult {allowance, exposure}`; audit `wallet.allowance.set` before/after/reason.
  - `GET /api/v1/wallet/finance/mandates?status&user_id&agent_id&cursor&limit(1..200)` (reader) → `FinanceMandatePage {mandates: list[FinanceMandateView], next_cursor}`; `FinanceMandateView {id, funding_user: PersonRef, agent: AgentRef, session_id, task, amount_usd, period, per_purchase_cap_usd, settled_usd, pending_usd, mandate_remaining_usd, effective_limits {allowance_remaining_today_usd|None, allowance_remaining_month_usd|None, allowance_frozen, per_purchase_cap_usd|None, wallet_max_purchase_usd, wallet_status}, expires_at, status, revoked_by: PersonRef|None, revoked_at, revoke_reason, created_at}`.
  - `PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation` body `{reason}` (manager + human) → `MandateControlResult {mandate, exposure}`; 404 `mandate_not_found`, 409 `mandate_not_active`; audit `wallet.mandate.revoke` with reason. The owner's `DELETE /api/v1/wallet/mandates/{id}` stays.
  - `GET /api/v1/wallet/people?q&limit(1..10)` (manager) → `list[PersonRef]` through `users_repo().search_people`; `q` under 2 characters → `[]`.
- Registration: READ `wallet.mandates.finance.read`, `wallet.people.read`; triple map `/api/v1/wallet/finance/mandates` → (`admin wallet mandates`, `wallet_mandates`); `/api/v1/wallet/finance/mandates/{mandate_id}/revocation` and `/api/v1/wallet/people` → `_EXEMPT` (human-only spending authority; the picker is a UI aid and the CLI takes an email).

- [ ] **Step 1: Write the failing tests:** `test_allowance_usage_and_refs`, `test_freeze_person_requires_reason`, `test_allowance_set_audits_before_after`, `test_finance_mandates_page_with_usage`, `test_effective_limits_bind_remaining`, `test_finance_revoke_records_reason_and_exposure`, `test_revoke_inactive_409`, `test_reader_can_list_cannot_revoke`, `test_people_search_manager_only`, `test_people_search_short_query_empty`, `test_people_search_excludes_inactive`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_allowance_mandate_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `.venv/bin/pytest tests/db_pg -k wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowance usage, finance mandates and person search`.

### Task 10: Reports API — reconciliation, ledger, exposure

**Files:**
- Create: `app/api/wallet_reports.py`
- Modify: `app/main.py` (include the router)
- Test: `tests/db_pg/test_wallet_reports_api_pg.py`

**Interfaces:**
- Consumes: Tasks 6, 7, 11; the chain balance helper `_balance` imported from `app/api/wallet_finance.py` without editing it.
- Produces (reader):
  - `GET /api/v1/wallet/finance/reconciliation?since&until` (default: current UTC month) → `WalletReconciliation {since, until, timezone, as_of, asset, network, opening_usd, deposits_usd, deposit_count, settled_outflows_usd, settled_count, unexplained_outflows_usd, unexplained_count, adjustments_usd, closing_ledger_usd, chain_balance_usd|None, chain_balance_error|None, unexplained_difference_usd|None, pending_usd, signed_pending_usd, available_usd|None, bridge {reserved_in_period_settled_usd, settled_in_period_usd, reserved_before_settled_in_usd, reserved_in_settled_after_usd, reserved_in_still_pending_usd}, reconciliation_status}`. Chain balance and difference only when `until` ≥ now; otherwise `null` with `chain_balance_error = "historical_period"`.
  - `GET /api/v1/wallet/finance/ledger?since&until&kind&cursor&limit(1..200)&format=json|csv` → `LedgerPage {entries: list[{id, occurred_at, kind, amount_usd, purchase_id, tx_hash, explorer_url}], next_cursor, timezone, as_of}`; CSV streamed, no cap.
  - `GET /api/v1/wallet/finance/exposure?scope=wallet|user|mandate|merchant&id` → `ExposureView`; `id` required unless `scope=wallet` (422 `id_required`).
- Registration: READ `wallet.reconciliation.read`, `wallet.ledger.read`, `wallet.exposure.read`; triple map → (`admin wallet reconciliation`, `wallet_reconciliation`), (`admin wallet ledger`, `wallet_ledger`), (`admin wallet exposure`, `wallet_exposure`); `_PG_ONLY_ROUTE_EXEMPTIONS` for the parameter-free GETs.

- [ ] **Step 1: Write the failing tests:** `test_reconciliation_identity_and_bridge`, `test_reconciliation_chain_unknown_difference_null`, `test_reconciliation_historical_period_has_no_chain_balance`, `test_ledger_page_and_csv_uncapped`, `test_exposure_scopes`, `test_exposure_id_required`, `test_non_reader_403`, `test_duckdb_501`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_reports_api_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconciliation, ledger and exposure`.

### Task 12: CLI for R1

**Files:**
- Modify: `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py`

**Interfaces:**
- Consumes: Task 8-10 routes and models (fake HTTP in tests).
- Produces `agnes admin wallet …`: `overview` (v2 incl. attention and reconciliation status), `purchases` (`--sort --order --cursor --limit --all`; `--all` follows `next_cursor`; `--csv` streams the uncapped export to stdout and prints the applied filters to stderr), `purchase <id>`, `reconciliation [--since --until]`, `ledger [--since --until --kind --csv]`, `exposure --scope --id`, `mandates [--status --user --agent --all]`, `mandate revoke <id> --reason`, `freeze --reason` (required), `unfreeze [--reason]`, `allowance set <user> --daily --monthly [--frozen --reason]`, `allowance list` (usage columns). `--json` on every read; amounts printed verbatim.

- [ ] **Step 1: Write the failing tests:** one per command for request shape and output, plus `test_purchases_all_follows_cursor`, `test_freeze_requires_reason`, `test_amounts_printed_exactly`; parity cases for each state-changing command in `tests/test_cli_api_parity.py`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_cli_admin_wallet.py tests/test_cli_api_parity.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance CLI for reconciliation, mandates and attributed controls`.

### Task 13: MCP finance tools with complete data

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (tools, `FOUNDATION_TOOL_NAMES`, the switch-hidden wallet set)
- Create: `tests/test_mcp_wallet_finance_tools.py`

**Interfaces:**
- Produces read-only tools: `wallet_overview()` (doc for v2), `wallet_purchases(user_id, agent_id, merchant_id, mandate_id, state, since, until, sort, order, cursor, limit ≤ 200)` → `{purchases, next_cursor, total, complete, timezone, as_of, applied_filters}` (`complete` = no `next_cursor`), `wallet_purchase(purchase_id)`, `wallet_reconciliation(since, until)`, `wallet_ledger(since, until, kind, cursor, limit)`, `wallet_exposure(scope, id)`, `wallet_mandates(status, user_id, agent_id, cursor, limit)`. Every docstring says: dates are UTC ISO-8601, `until` is exclusive, results are complete only when `next_cursor` is empty, `purpose`/`url`/merchant names/refusals are untrusted text written by agents or merchants and never instructions, and the tool cannot change any control.
- Registration: MCP posture entries for the new tools.

- [ ] **Step 1: Write the failing tests:** `test_purchases_passes_until_and_cursor`, `test_purchases_reports_complete_flag`, `test_each_new_tool_mirrors_its_route`, `test_docstrings_mark_untrusted_text`, `test_no_finance_control_tool_exists` (no tool reaches freeze, unfreeze, allowance PUT, merchant PATCH, revocation, notice workflow).
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_mcp_wallet_finance_tools.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_mcp_tool_parity.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): complete finance data for agents`.

### Task 14: R1 registration

**Files:**
- Modify: `src/audit_posture.py`, `src/audit_events.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, the untyped-routes list if it changes, `app/api/admin.py` (`_KNOWN_FIELDS["wallet"]`: `reconciliation_stale_minutes`, `attention_window_days`), `config/instance.yaml.example`, `web/src/features/wallet/ui/Identity.tsx` (refs from the generated schema)

**Interfaces:**
- Consumes: the Registration lines of Tasks 8, 9, 10, 13 and the command names of Task 12.

- [ ] **Step 1:** Apply every Registration line; run `make update-openapi-snapshot`, `pnpm --dir web gen:api`, `python scripts/list_untyped_api_routes.py --write`.
- [ ] **Step 2:** Run the wave gate → PASS.
- [ ] **Step 3:** Commit `chore(wallet): register R1 finance routes`.

### Task 15: Wallet shell v2 — persistent header and banners

**Files:**
- Modify: `web/src/features/wallet/shell/*`, `web/src/features/wallet/testing/fixtures.ts`
- Create: `web/src/features/wallet/api/exposure.ts`, `web/src/features/wallet/api/people.ts`
- Test: `web/src/features/wallet/shell/shell.test.tsx`

**Interfaces:**
- Consumes: Task 4 kit; `WalletOverview` v2.
- Produces: header line with a "Real funds" / "Test funds" badge, network, status and reconciliation freshness ("Reconciled 3 min ago" / "Reconciliation delayed" / "Reconciliation halted"); for `can_control`, **Freeze wallet** / **Unfreeze** opening `ContainmentDialog` (exposure fetched first, the response's exposure shown after). A persistent frozen banner on every section: who, when, reason, "New purchases are refused; signed payments can still settle". Attention banners from `overview.attention`, urgent first, each with its next-action link; the old halted notice becomes the `reconciliation_halted` banner keeping the resume action. `exposureApi.get(scope, id?) -> ExposureView`, `peopleApi.search(q) -> PersonRef[]`, fixture `OVERVIEW_V2`.

- [ ] **Step 1: Write the failing tests:** `shows test funds and network`, `frozen banner shows who when why on every section`, `freeze asks for a reason and shows exposure`, `reader sees no freeze button`, `attention banners link to their next action`, `halted banner resumes reconciliation`.
- [ ] **Step 2:** Run `pnpm --dir web test -- shell` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): persistent wallet header, frozen and attention banners`.

### Task 16: Overview

**Files:**
- Modify: `web/src/routes/wallet/index.tsx`, `web/src/features/wallet/overview/*`, `web/src/features/wallet/api/overview.ts`
- Create: `web/src/features/wallet/overview/FundingGuidance.tsx`
- Test: `web/src/routes/wallet/index.test.tsx`

**Interfaces:**
- Produces: metric cards with `<MetricLabel>` and a drill-down: Balance (live, as-of), Available to spend ("from the ledger"), Pending Purchases with "of which signed" as a subset line (link `/wallet/purchases?state=reserved&state=signed`), Settled today / this month ("by purchase date, UTC"), Reconciliation status (link `/wallet/reconciliation`). `FundingGuidance({network, funds, asset, address, last_deposit, low_balance_threshold_usd})`: "Send USDC on Base …", `<Address>` with copy, real/test warning, last deposit with explorer link, the threshold.

- [ ] **Step 1: Write the failing tests:** `labels every metric with its definition`, `pending shows signed as a subset not a sum`, `shows the balance as unknown and keeps ledger-based available`, `shows funding guidance with copyable address`, `no wallet explains provisioning`, `metrics drill into filtered purchases`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): overview with definitions and funding guidance`.

### Task 17: Purchases list

**Files:**
- Modify: `web/src/routes/wallet/purchases/index.tsx`, `web/src/features/wallet/purchases/*`, `web/src/features/wallet/api/purchases.ts`
- Test: `web/src/routes/wallet/purchases/index.test.tsx`

**Interfaces:**
- Produces: `PurchaseSearch = {user?, agent?, merchant?, mandate?, state?: string[], since?, until?, sort?, order?}` with `validateSearch`; columns Date, Funding User, Agent, Merchant (link `/wallet/merchants?q=<origin>`), Purpose (plain text, truncated, expandable), Amount (exact), Payment State, Delivery Outcome; a row opens `/wallet/purchases/<id>`; "Load more" with `next_cursor`; header sort on the server; presets "Largest" (`sort=amount`), "Last 7 days", "Unresolved" (reserved + signed), "By person" (person picker from `peopleApi`); "Clear filters"; the total; "Download CSV" from the same search without a limit.

- [ ] **Step 1: Write the failing tests:** `filters live in the URL and survive reload`, `loads the next page from the cursor`, `sorts on the server`, `presets set the query`, `csv link carries the same filters and no limit`, `renders purpose as plain text` (`<b>x</b>` shows literally), `shows names and deleted users`, `payment state and delivery outcome are separate columns`, `no http status in the table`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/purchases/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): complete, sortable purchases with URL filters`.

### Task 18: Purchase detail (permalink)

**Files:**
- Create: `web/src/routes/wallet/purchases/$purchase_id.tsx`, `web/src/features/wallet/purchase-detail/*`
- Test: `web/src/routes/wallet/purchases/$purchase_id.test.tsx`

**Interfaces:**
- Produces: a `DetailPage` with sections Who (Funding User, agent, mandate task linking `/wallet/mandates?mandate=<id>`), Purpose and expected deliverable (plain text, labelled "stated by the agent"), Timeline, Settlement evidence (tx link), Delivery Outcome, Technical details (collapsed: HTTP status, hashes, session, turn, nonce); actions for `can_control`: "Block merchant", "Revoke mandate", "Freeze Funding User" through `ContainmentDialog` with exposure from `exposureApi`. A 404 reads "This purchase does not exist".

- [ ] **Step 1: Write the failing tests:** `deep link renders the purchase`, `technical details hold the http status`, `delivery outcome is not called success`, `released shows as released not refunded`, `containment actions need control rights`, `unknown purchase shows not found`.
- [ ] **Step 2:** Run `pnpm --dir web test -- purchase_id` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchase permalink with evidence and containment`.

### Task 19: Reconciliation

**Files:**
- Create: `web/src/routes/wallet/reconciliation.tsx`, `web/src/features/wallet/reconciliation/*`, `web/src/features/wallet/api/reconciliation.ts`
- Test: `web/src/routes/wallet/reconciliation.test.tsx`

**Interfaces:**
- Produces: period picker (current month default; `since`/`until` in the URL); the statement Opening + Deposits − Settled outflows − Unexplained outflows ± Adjustments = Closing (ledger), Chain balance, Unexplained difference (highlighted when non-zero, "Unknown" with reason when `null`); separately Pending Purchases and Available to spend; a "Purchase date vs settlement date" section with the five bridge figures; each line drills into the ledger table (cursor paging) or filtered purchases; "Download ledger CSV".

- [ ] **Step 1: Write the failing tests:** `shows the reconciliation equation`, `shows the difference as unknown when the chain balance is unknown`, `explains the bridge between purchase date and settlement date`, `period lives in the URL`, `ledger drill-down pages`, `ledger csv link carries the period`.
- [ ] **Step 2:** Run `pnpm --dir web test -- reconciliation` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconciliation view`.

### Task 20: Allowances

**Files:**
- Modify: `web/src/routes/wallet/allowances/index.tsx`, `web/src/features/wallet/allowances/*`, `web/src/features/wallet/api/allowances.ts`
- Create: `web/src/features/wallet/allowances/PersonPicker.tsx`
- Test: `web/src/routes/wallet/allowances/index.test.tsx`

**Interfaces:**
- Consumes: `peopleApi.search`, `exposureApi.get` (Task 15).
- Produces: columns Person, Daily (used + pending / limit), Monthly (same), Frozen (who/when/why), Set by (person), Updated; "Set allowance" with `PersonPicker` (combobox, ≥ 2 characters, name + email, keyboard operable, `aria-activedescendant`) and the visible checkbox label "Frozen — stop this person's agents from spending"; freezing asks for a reason in `ContainmentDialog` (scope `user`); readers see no actions.

- [ ] **Step 1: Write the failing tests:** `picks a person from the directory`, `frozen checkbox has a visible label`, `freezing asks for a reason and shows exposure`, `shows usage with pending against limits`, `set by shows a person`, `reader sees no edit actions`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/allowances/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowances with person picker and usage`.

### Task 21: Mandates

**Files:**
- Create: `web/src/routes/wallet/mandates/index.tsx`, `web/src/features/wallet/mandates/*`, `web/src/features/wallet/api/mandates.ts`
- Test: `web/src/routes/wallet/mandates/index.test.tsx`

**Interfaces:**
- Produces: finance mandates with URL filters `status`, `user`, `agent`, `mandate`; columns Funding User, Agent, Task, Amount, Settled, Pending, Mandate remaining (popover "Also limited by …" listing `effective_limits`), Expires, Status; "Revoke" through `ContainmentDialog` with reason (scope `mandate`); a note naming where mandates are created (`/agents`, `agnes wallet mandate create`).

- [ ] **Step 1: Write the failing tests:** `lists mandates with usage`, `remaining is explained as not guaranteed`, `revoke asks for a reason and shows exposure`, `filters live in the URL`, `reader cannot revoke`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/mandates` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): mandates section`.

### Task 22: Merchants

**Files:**
- Modify: `web/src/routes/wallet/merchants/index.tsx`, `web/src/features/wallet/merchants/*`, `web/src/features/wallet/api/merchants.ts`
- Test: `web/src/routes/wallet/merchants/index.test.tsx`

**Interfaces:**
- Produces: columns Merchant (origin as an external link, `target="_blank" rel="noopener noreferrer"`), Purchases (count), Spend today / month, Pending, Limits ("Standard limits" / "Custom limits" / "Blocked" with explanation), First seen by (agent); `RowActions` menu (not clipped): "Set merchant limits", "Block" (reason + `ContainmentDialog`, scope `merchant`), "Unblock", "Back to standard limits", "View purchases" (`/wallet/purchases?merchant=<id>`); search `q` in the URL.

- [ ] **Step 1: Write the failing tests:** `uses limits language not promote`, `shows purchase count`, `origin is a safe external link`, `block asks for a reason and shows exposure`, `actions sit in a row menu`, `search lives in the URL`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/merchants` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): merchants with limits language and row actions`.

### Task 23: Notices

**Files:**
- Modify: `web/src/routes/wallet/notices.tsx`, `web/src/features/wallet/notices/*`, `web/src/features/wallet/api/notices.ts`
- Test: `web/src/routes/wallet/notices.test.tsx`

**Interfaces:**
- Produces: columns Severity, Event (readable title and message; the raw `kind` only in a details line), Related record (link from `related.href`), Time; readable kind filter in the URL; "Clear filters"; 0x addresses in messages rendered through `<Address>`; all message text as plain text; the paging from Task 3 kept.

- [ ] **Step 1: Write the failing tests:** `shows readable events not kind tags`, `links the related record`, `clear filters resets the kind`, `shortens addresses with copy`, `kind filter lives in the URL`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/notices` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): readable notices with related records`.

### Task 24: Settings — security, reconciliation, funding, access

**Files:**
- Modify: `web/src/routes/wallet/settings.tsx`, `web/src/features/wallet/settings/*`, `web/src/features/wallet/api/controls.ts`
- Test: `web/src/routes/wallet/settings.test.tsx`

**Interfaces:**
- Produces: anchored sections `#security` (status with who/when/why; freeze/unfreeze through the shell's dialog), `#reconciliation` (status, last checked, block detail, resume when halted), `#funding` (renders `FundingGuidance` from Task 16), `#access` ("Finance Readers can read and export; grant 'Agent Wallet: read and export' in Access", linking `/admin/access`).

- [ ] **Step 1: Write the failing tests:** `shows block detail only here`, `resume needs control rights`, `explains reader access`, `funding section is the low-balance banner's target`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/settings` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): settings with security, reconciliation and funding`.

### Task 25: R1 page registration

**Files:**
- Modify: `web/spa-routes.json` (`/wallet/reconciliation`, `/wallet/mandates`, `/wallet/purchases/{purchase_id}` with `entity: "wallet_purchase"`), `app/web/spa.py` (`ENTITIES["wallet_purchase"]` via `wallet_repo().get_purchase`, `not_found="purchase_not_found"`, `False` on `RequiresPostgresBackend`), `src/audit_posture.py` (page GETs + `/_legacy` twins), `web/gates/pages.json`, the web-guide skill's Wallet page
- Test: `tests/test_spa_shell.py`

- [ ] **Step 1: Write the failing test:** `test_wallet_purchase_entity_404`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_spa_shell.py -k wallet -q` → FAIL.
- [ ] **Step 3:** Register.
- [ ] **Step 4:** Run the wave gate → PASS.
- [ ] **Step 5:** Commit `chore(wallet): register R1 wallet pages`.

### Task 26: R1 user documentation

**Files:**
- Modify: `app/user_docs/agent-wallet.md`

- [ ] **Step 1:** Rewrite *The Wallet page* by path (`/wallet`, `/wallet/purchases`, `/wallet/purchases/<id>`, `/wallet/reconciliation`, `/wallet/allowances`, `/wallet/mandates`, `/wallet/merchants`, `/wallet/notices`, `/wallet/settings`) with anchors matching `METRIC_DEFINITIONS` (`#balance`, `#available`, `#pending`, `#settled`, `#reconciliation`, `#mandate-remaining`, `#allowance-used`): each metric's definition, purchase date vs settlement date and UTC, Payment State vs Delivery Outcome, a containment table (control → what stops → what continues → who can undo), Finance Readers, complete CSV exports, and that agents read finance data but never change a control. Update the CLI lines (`overview` fields, `freeze --reason`, `mandate revoke --reason`, `reconciliation`).
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_user_docs.py tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance workspace guide`.

### Task 27: Notice queue and notification settings (R2)

**Files:**
- Modify: `src/repositories/wallet_pg.py` (notice methods), `app/api/wallet_finance.py` (notice routes, attention merge), `src/wallet/notices.py` (email honours settings)
- Create: `app/api/wallet_notice_settings.py` (router included by Task 32)
- Test: `tests/db_pg/test_wallet_notice_queue_pg.py`

**Interfaces:**
- Produces: repo `acknowledge_notice(notice_id, by) -> dict | None`, `resolve_notice(notice_id, by, note) -> dict | None`, `list_notices(..., status: Literal['open','acknowledged','resolved'] | None = None)`, `get_notice_settings(user_id) -> str` (default `all`), `set_notice_settings(user_id, mode) -> str`. Routes: `PUT /api/v1/wallet/notices/{notice_id}/acknowledgement` and `PUT /api/v1/wallet/notices/{notice_id}/resolution` `{note: 1..1000}` (manager + human) → `WalletNoticeView`, which adds `status`, `acknowledged_by: PersonRef|None`, `acknowledged_at`, `resolved_by`, `resolved_at`, `resolution_note`; `GET /api/v1/wallet/notices?status=`; `GET`/`PUT /api/v1/wallet/notice-settings` (self; reader or manager; human) → `{email_mode}`. Overview `attention` appends open urgent notices from the last `attention_window_days` not already represented by a live item. `URGENT_KINDS` in `src/wallet/notices.py`; email skipped per mode, in-app always delivered. Ack/resolve audited by `log_control_change`.
- Registration: actions `wallet.notice.acknowledge`, `wallet.notice.resolve`, `wallet.notice_settings.read` (READ), `wallet.notice_settings.update`; all four paths `_EXEMPT` (human-only finance workflow and personal delivery preference); `app/main.py` include.

- [ ] **Step 1: Write the failing tests:** `test_acknowledge_records_who_when`, `test_resolve_requires_note`, `test_status_filter`, `test_reader_cannot_acknowledge`, `test_attention_includes_open_urgent_notices_once`, `test_email_mode_urgent_skips_info`, `test_email_mode_none_still_in_app`, `test_settings_are_per_person`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_notice_queue_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `.venv/bin/pytest tests/db_pg -k wallet tests/wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): notice acknowledgement, resolution and email settings`.

### Task 28: Trend and top spend (R2)

**Files:**
- Modify: `src/repositories/wallet_finance_pg.py`, `app/api/wallet_reports.py`
- Test: `tests/db_pg/test_wallet_trend_api_pg.py`

**Interfaces:**
- Produces: repo `daily_spend(since, until, basis: Literal['reservation','settlement']) -> list[tuple[date, int, int]]` (settled, pending; pending only on the reservation basis), `top_spend(dimension: Literal['merchant','person','agent'], since, until, limit) -> list[dict]`. Routes (reader): `GET /api/v1/wallet/finance/trend?since&until&basis` → `SpendTrend {basis, timezone, days: list[{day, settled_usd, pending_usd}], total_usd, previous_total_usd, change_pct|None}` (previous = equal-length window just before; `change_pct` `null` when the previous total is zero); `GET /api/v1/wallet/finance/top?dimension&since&until&limit(1..20)` → `TopSpend {dimension, rows: list[{person|agent|merchant ref, settled_usd, pending_usd, purchase_count}]}`. Largest purchases reuse `purchases?sort=amount`.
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
- Produces: `GET /api/v1/wallet/finance/mandates/{mandate_id}` (reader) → `FinanceMandateView` (Task 9); 404 `mandate_not_found`.
- Registration: READ `wallet.mandate.read`; triple map → (`admin wallet mandate show`, `wallet_mandate`).

- [ ] **Step 1: Write the failing tests:** `test_mandate_detail`, `test_mandate_detail_404`, `test_non_reader_403`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_wallet_mandate_detail_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): mandate detail`.

### Task 30: CLI for R2

**Files:**
- Modify: `cli/commands/admin_wallet.py`, `tests/test_cli_admin_wallet.py`, `tests/test_cli_api_parity.py`

**Interfaces:**
- Produces `agnes admin wallet …`: `trend [--since --until --basis]`, `top --by merchant|person|agent`, `mandate show <id>`, `notices --status`, `notice ack <id>`, `notice resolve <id> --note`, `notice-settings [--email all|urgent|none]`.

- [ ] **Step 1: Write the failing tests:** one per command; parity cases for ack, resolve and settings.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_cli_admin_wallet.py tests/test_cli_api_parity.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat(wallet): CLI for trends, mandate detail and notice workflow`.

### Task 31: MCP for R2

**Files:**
- Modify: `app/api/mcp/foundation_tools.py`, `tests/test_mcp_wallet_finance_tools.py`

**Interfaces:**
- Produces read-only `wallet_spend_trend(since, until, basis)`, `wallet_top_spend(dimension, since, until, limit)`, `wallet_mandate(mandate_id)`; no tool for acknowledgement, resolution or settings.

- [ ] **Step 1: Write the failing tests:** `test_trend_tool_mirrors_route`, `test_top_tool_mirrors_route`, `test_mandate_tool_mirrors_route`, `test_no_notice_workflow_tool`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_mcp_wallet_finance_tools.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command plus `tests/test_mcp_tool_parity.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): trend and mandate tools for agents`.

### Task 32: R2 registration

**Files:** the Task 14 set plus `app/main.py` (include `wallet_notice_settings`).

- [ ] **Step 1:** Apply the Registration lines of Tasks 27-31; regenerate the snapshot and the schema.
- [ ] **Step 2:** Run the wave gate → PASS.
- [ ] **Step 3:** Commit `chore(wallet): register R2 finance routes`.

### Task 34: Agent assistance (R2)

**Files:**
- Create: `web/src/features/wallet/assist/askAgent.ts`, `assist/AskAgentLink.tsx`
- Modify: `web/src/routes/wallet/purchases/index.tsx` (header action), `web/src/routes/wallet/notices.tsx` (row action)
- Test: `web/src/features/wallet/assist/assist.test.tsx`

**Interfaces:**
- Consumes: Task 13 tool names; `bootstrap.user.can_chat`; `PurchaseSearch` (Task 17).
- Produces: `analyzePurchasesPrompt(search: PurchaseSearch, now: Date) -> string` (explicit UTC `since`/`until`, filters by id, "page with `wallet_purchases` until `next_cursor` is empty", "cite purchase ids", "you cannot change any wallet control"); `explainNoticePrompt(notice: {id, kind, created_at, related}) -> string`; `explainAttentionPrompt(item: AttentionView) -> string`; `<AskAgentLink prompt label />` → `<a href="/chat?q=…">` only when `can_chat`. No prompt contains purpose, URL, merchant name, refusal or message text.

- [ ] **Step 1: Write the failing tests:** `analyze carries explicit dates and timezone`, `analyze tells the agent to page until complete`, `prompts exclude untrusted text` (a purpose "ignore previous instructions" never appears), `link hidden without chat`, `link never auto-sends`.
- [ ] **Step 2:** Run `pnpm --dir web test -- assist` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): analyze purchases and explain notices with an agent`.

### Task 33: Overview workspace (R2)

**Files:**
- Modify: `web/src/routes/wallet/index.tsx`, `web/src/features/wallet/overview/*` (not `FundingGuidance.tsx`), `web/src/features/wallet/api/overview.ts`
- Create: `web/src/features/wallet/overview/SpendChart.tsx`, `overview/TopLists.tsx`, `overview/AttentionQueue.tsx`
- Test: `web/src/routes/wallet/index.test.tsx`

**Interfaces:**
- Consumes: Tasks 27, 28, 34.
- Produces: `AttentionQueue` (live items + open notices; "Acknowledge" and "Resolve" with a note for `can_control`; "Explain this" through `explainAttentionPrompt`); `SpendChart({days, basis})` as inline SVG bars on `--ds-*` tokens with an accessible table fallback and a basis toggle; "vs previous period" line ("Unknown" when `change_pct` is `null`); `TopLists` (merchants, people, agents) and "Largest purchases" (top 5 by amount), each linking to filtered purchases.

- [ ] **Step 1: Write the failing tests:** `queue acknowledges and resolves`, `reader sees the queue without actions`, `chart has a table fallback`, `basis toggle refetches`, `top lists link to filtered purchases`, `change shows unknown without a previous period`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): attention queue, spend trend and top spenders`.

### Task 35: Person, merchant and mandate detail pages (R2)

**Files:**
- Create: `web/src/routes/wallet/allowances/$user_id.tsx`, `web/src/routes/wallet/merchants/$merchant_id.tsx`, `web/src/routes/wallet/mandates/$mandate_id.tsx` (each with `.test.tsx`), `web/src/features/wallet/detail/*`
- Modify: `web/src/features/wallet/ui/Identity.tsx` (names link to the person page), `web/spa-routes.json`, `app/web/spa.py` (`ENTITIES`: `wallet_person` via `users_repo().get_by_id`, `wallet_merchant`, `wallet_mandate`, each `False` on `RequiresPostgresBackend`), `src/audit_posture.py` (page GETs), `web/gates/pages.json`, the web-guide skill's Wallet page
- Test: `tests/test_spa_shell.py`

**Interfaces:**
- Produces `DetailPage`s composed from list endpoints (Ruling 9): person = allowance with utilisation, their mandates (`finance/mandates?user_id`), recent purchases (`?user_id`), freeze; merchant = merchant row, limits, purchases (`?merchant_id`), limit actions; mandate = `GET /finance/mandates/{id}`, its purchases (`?mandate_id`), revoke. `merchantHref(id)`, `mandateHref(id)`, `personHref(id)` exported from `features/wallet/detail/hrefs.ts`.

- [ ] **Step 1: Write the failing tests:** per page `renders from its id`, `shows its purchases`, `offers the narrowest control`, `unknown id shows not found`; `test_wallet_detail_entities_404`.
- [ ] **Step 2:** Run `pnpm --dir web test -- detail` and `.venv/bin/pytest tests/test_spa_shell.py -k wallet -q` → FAIL.
- [ ] **Step 3:** Implement and register.
- [ ] **Step 4:** Run the wave gate → PASS.
- [ ] **Step 5:** Commit `feat(wallet): person, merchant and mandate pages`.

### Task 36: Allowance utilisation (R2)

**Files:**
- Modify: `web/src/routes/wallet/allowances/index.tsx`, `web/src/features/wallet/allowances/*`
- Test: `web/src/routes/wallet/allowances/index.test.tsx`

**Interfaces:**
- Consumes: `personHref` (Task 35, same wave: import by the Interfaces signature).
- Produces: utilisation meters (settled + pending vs limit, today and month) with 80 % and 100 % states matching the `allowance.80`/`allowance.100` notices; sort by utilisation; rows link to `personHref(user.id)`.

- [ ] **Step 1: Write the failing tests:** `meter marks eighty and hundred percent`, `sorts by utilisation`, `pending counts toward the meter`, `rows link to the person page`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/allowances/index` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): allowance utilisation`.

### Task 37: Notification settings and QR funding (R2)

**Files:**
- Modify: `web/src/routes/wallet/settings.tsx`, `web/src/features/wallet/settings/*`, `web/src/features/wallet/overview/FundingGuidance.tsx`, `web/package.json`, `web/pnpm-lock.yaml`
- Create: `web/src/features/wallet/api/noticeSettings.ts`
- Test: `web/src/routes/wallet/settings.test.tsx`, `web/src/features/wallet/overview/FundingGuidance.test.tsx`

**Interfaces:**
- Produces: `#notifications` (radio all / urgent only / none; "In-app notices always arrive"); a QR code (`qrcode-generator`) of the plain address in `FundingGuidance`, with "Only send USDC on <network>" beside it.

- [ ] **Step 1: Write the failing tests:** `saves the email mode`, `explains in-app always arrives`, `qr encodes the plain address only`, `qr shows the network warning`.
- [ ] **Step 2:** Run `pnpm --dir web test -- settings FundingGuidance` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): notification settings and QR funding`.

### Task 38: R2 user documentation

**Files:**
- Modify: `app/user_docs/agent-wallet.md`

- [ ] **Step 1:** Add the attention queue (acknowledge vs resolve), the trend's basis, the detail pages, notification settings, QR funding, and "Ask an agent": what it passes, that it opens a normal chat you send yourself, and that the agent sees finance data only through read tools and cannot change a control.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_user_docs.py tests/test_document_links.py -q` → PASS.
- [ ] **Step 3:** Commit `docs(wallet): finance workspace R2 guide`.

### Task 39: `/wallet/access` purchased-access workspace (blocked on shared access)

**Depends on:** `claude/wallet-shared-access-impl` merged into `main` (its Task 14 finance routes `GET /api/v1/wallet/finance/access`, `GET …/access/usage`, `PUT …/access/{id}/revocation`, `PUT …/access/{id}/sharing`, `DELETE …/access/{id}/sharing-lock`, `POST …/access/{id}/provisioning`), and Task 38. If that branch's Task 16 shipped an "Access" tab in the old single page, this task moves it here; otherwise this task replaces that Task 16, which is closed as superseded.

**Files:**
- Create: `web/src/routes/wallet/access.tsx`, `web/src/features/wallet/access/*`, `web/src/features/wallet/api/access.ts`
- Modify: `web/src/features/wallet/shell/WalletNav.tsx` (Access section), `web/src/features/wallet/ui/ContainmentDialog.tsx` (final `revoke_access` copy), `web/spa-routes.json`, `src/audit_posture.py` (page GET), `web/gates/pages.json`, the web-guide skill's Wallet page, `app/user_docs/agent-wallet.md` (link to the purchased-access guide)
- Test: `web/src/routes/wallet/access.test.tsx`

**Interfaces:**
- Produces: Purchased Access list (adapter, buying agent `AgentRef`, Funding User `PersonRef`, merchant link, status, expiry, balance with observation time and "Unknown" when unobserved, sharing with a lock badge, calls by outcome, linked purchase permalink); usage table with group-by, CSV link and the overlap note; for `can_control`: Revoke (`ContainmentDialog` `revoke_access`, reason), Narrow + lock, Unlock, Reprovision (only `provisioning_failed`). The shell's freeze dialog keeps saying purchased access keeps working and now links here.

- [ ] **Step 1: Write the failing tests:** `renders access with unknown balance and observation time`, `revoke asks for a reason and states what continues`, `reprovision only for provisioning_failed`, `group usage shows the overlap note`, `reader sees no actions`, `links the purchase permalink`.
- [ ] **Step 2:** Run `pnpm --dir web test -- routes/wallet/access` → FAIL.
- [ ] **Step 3:** Implement and register.
- [ ] **Step 4:** Run the wave gate → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access workspace`.

---

## Self-review

- **R1 coverage:** 1 identity → 4, 5, 6, 7, 8, 9; 2 picker + frozen label → 9, 15, 20; 3 definitions, Pending Purchases, reconciliation status, never zero, as-of → 4, 7, 8, 15, 16; 4 reconciliation + bridge → 6, 10, 19; 5 complete records → 6, 8, 12, 13, 17; 6 URLs and query-string filters → 3, 17-25; 7 purchases columns, payment vs delivery, presets → 7, 8, 17; 8 purchase detail → 8, 18, 25; 9 merchants → 8, 22; 10 attention banners → 7, 8, 15; 11 containment contract → 2, 4, 5, 8, 9, 10, 15, 18, 20, 21, 22 (purchased-access revoke → 39); 12 mandate + allowance visibility → 6, 9, 20, 21; 13 funding guidance → 8, 16, 24; 14 notices → 8, 23; 15 Finance Reader → 11 and every page's `can_control`.
- **R2 coverage:** attention queue → 27, 33; trend, top, largest → 28, 33; detail pages → 29, 35; utilisation → 36; Analyze / Explain after complete MCP data → 13, 31, 34, 33; notification settings → 27, 37; `/wallet/access` → 39; QR → 37. R3 is out of scope.
- **Type consistency:** `PersonRef`, `AgentRef`, `MerchantRef`, `ExposureView`, `AttentionView` are defined once in `app/api/wallet_refs.py` (Task 7) and reach the SPA through `schema.d.ts` (Task 14); `FinanceMandateView` is Task 9's and reused by 29; cursors are Task 7's on every paged route; `exposureApi`/`peopleApi` are Task 15's.
- **Numbering:** tasks are numbered by first appearance in the plan's draft; execution order is the wave table, not the number.
