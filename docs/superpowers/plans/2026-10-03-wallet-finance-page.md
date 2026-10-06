# Wallet finance page — plan

**Goal:** a web page at `/wallet` for admins and holders of the WALLET grant ("finance") showing and operating the Agent Wallet, reached from a rail item.

**Decisions (product owner, 2026-10-03):** path `/wallet`, rail item "Wallet" next to Activity/Artifacts, visible only to admins and WALLET-grant holders and only with the `wallet` switch on; also linked from the admin nav. A finance agent can read via MCP (`wallet_overview`, `wallet_purchases`) but writes stay human-only (ADR-0003).

## Task A — server (Python/Jinja)
- Page gate: a grant-aware guard for SPA routes (`app/web/spa.py`): new route field e.g. `"access": "wallet"` resolving to the `wallet` switch + `require_resource_access(ResourceType.WALLET, "default")` (admins pass); refused users get the normal not-found/forbidden page, not a crash.
- `can_wallet` flag (switch on AND can_access WALLET) in both rail context builders (`app/web/router.py` `_build_context` and `_chrome_ctx`); rail row in `app/web/templates/_app_rail.html` (`{% if can_wallet %}`), icon consistent with the rail; admin nav link in `app/web/admin_nav.py` with `when: 'can_wallet'`.
- `GET /api/v1/wallet/notices?limit=&kind=` (WALLET grant): `{"notices":[{"id","kind","title","message","created_at","delivered_at"}]}` newest first, rendered with the same `render()` the notices module uses; audit READ_POSTURE; triple-surface (CLI `agnes admin wallet notices`); smoke; api-reference; openapi snapshot + `web/src/api/schema.d.ts`.
- `wallet_overview` / `wallet_purchases` MCP tool descriptions: say they are for finance (admin or WALLET grant) and that an agent checks its own budget with `wallet_status`; a 403 there is expected, not a fault.
- `web/spa-routes.json` entry for `/wallet` (`spa: true`, `legacy: false`, `chrome: "app"`, title "Wallet", the new access field).

## Task B — React page (`web/`)
- `web/src/routes/wallet.tsx` + `web/src/features/wallet/{api,types,columns}.ts(x)` using existing `web/src/patterns/` archetypes and `--ds-*` tokens, typed from `schema.d.ts`.
- Tabs: Overview (balance, outstanding, settled today/month, address + network + basescan link, scan status with Resume scan), Purchases (filters user/agent/merchant/state/since, table, CSV download via `/api/v1/wallet/finance/purchases?format=csv`), Merchants (list; Block with reason, Promote with daily/monthly USD, Unblock), Allowances (list, set daily/monthly/frozen per user), Notices (list from `/api/v1/wallet/notices`), Security (Freeze/Unfreeze with confirmation).
- Writes use the existing endpoints (browser session satisfies `require_human_credential`); every refusal shows its code readably; confirmations for freeze/block.
- Tests per `docs/frontend-spa.md` (route tests like `web/src/routes/apps.test.tsx`), `pnpm --dir web check` green.

## Task C — docs
- `app/user_docs/agent-wallet.md`: the `/wallet` page; how an admin makes a "Finance" group (grant the WALLET resource); finance agent pattern.
- Changelog fragment `changelog.d/wallet-finance-page.md`.
