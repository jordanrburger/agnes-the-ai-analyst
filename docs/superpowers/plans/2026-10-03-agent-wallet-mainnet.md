# Agent Wallet: mainnet and service discovery — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Let an instance run the Agent Wallet on Base mainnet (real USDC, real x402 merchants such as Apify and TickTape) and let agents find x402 services through the public x402 Bazaar discovery catalog.

**Architecture:** The network becomes a runtime setting chosen when the wallet key is set; every wallet row carries its own network, so in-flight purchases and reconciliation always use the wallet's network, never the current setting. Discovery is a read-only, cached server-side fetch of the Bazaar catalog filtered to what the active wallet can pay, exposed to agents as a tool and to people as a CLI command.

**Spec:** `docs/superpowers/specs/2026-10-02-agent-wallet-design.md` (amended in Task M1); decisions `docs/adr/0002`–`0005`. Product decision 2026-10-02: legal review done; pilot on the dev instance with small balances.

## Global Constraints
- Same rules as the MVP plan (`docs/superpowers/plans/2026-10-02-agent-wallet-mvp.md` → Global Constraints): PG-only, no comments in code, no new env vars, settings via `get_value` per call, secrets in the vault, int atomic units, human-only authority writes, no Co-Authored-By trailer in commits.
- Base mainnet: `key="base"`, CAIP-2 `eip155:8453`, chain id 8453, USDC `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`, v1 name `base`. Base Sepolia stays supported and stays the default.
- EIP-712 domain name/version still come from the token contract (mainnet USDC reports `USD Coin` / `2`).
- Discovery URL default `https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources` (public, no auth), configurable as `wallet.discovery_url`; SSRF-safe https client without redirects, 20 s timeout and 20 MB cap per page, at most 200 pages of 1000 and 15 minutes per run; the catalog is copied into Postgres by the hourly `wallet-catalog-sync` job and requests read only that copy.

### Task M1: Network selection (mainnet)
**Files:** `src/wallet/networks.py`, `app/api/admin.py` (`_KNOWN_FIELDS["wallet"]` adds `network` string, default `base-sepolia`, allowed `base-sepolia|base`), `app/api/admin_wallet_secrets.py` (key set creates the wallet on the configured network), every place that today hard-codes `BASE_SEPOLIA` (service, signer, chain, reconcile, finance, mandates) switches to the ACTIVE WALLET's network via `network_for(wallet["network"])`; `config/instance.yaml.example`; `app/user_docs/agent-wallet.md` (mainnet section: real money, start small, funding, explorer basescan.org); `docs/superpowers/specs/2026-10-02-agent-wallet-design.md` (out-of-scope list: mainnet now supported); `docs/on-prem-deployment.md` Appendix A (RPC row covers mainnet).
- Changing `wallet.network` does not touch a live wallet; it applies at the next `key set` (which retires the old wallet as today). The overview shows the wallet's network.
- Tests: `network_for("base")` values; purchase on a `base` wallet selects only `eip155:8453` + mainnet USDC and refuses a Sepolia requirement; reconciler checks chain id 8453 for a base wallet; key set with `network: base` creates a base wallet; an unknown network value is refused by the settings validator.

### Task M2: Service discovery (x402 Bazaar)
**Files:** new `src/wallet/discovery.py`; route `GET /api/v1/wallet/discover?query=&max_price_usd=&limit=` in `app/api/wallet_purchases.py` (callable by agent sessions, agent PATs — add the exact (GET, path) pair to the agent-PAT exception — and people; read-only); runner tool `wallet_discover(query, max_price_usd?)` in the `agnes-wallet` server (ungated, read-only); CLI `agnes wallet discover [QUERY] [--max-usd] [--limit] [--json]`; setting `wallet.discovery_url`; audit READ_POSTURE `wallet.discover.read`; triple-surface classification; api-reference; user doc; on-prem Appendix A row (discovery catalog, only when used).
- `discover(query, network, max_price_atomic, limit) -> list[Service]` with `Service(resource, description, method, price_usd, pay_to, network, scheme)`: search the last fully synced copy of the catalog (a run publishes its rows atomically only after reading every page; a failed run leaves the previous copy untouched), keep items with an `exact` accept on the wallet's network and USDC, price ≤ max, case-insensitive substring match of `query` on description/resource (all words must match), sorted by price; duplicate listings keep the cheapest (tie: latest `lastUpdated`); no synced copy → refusal `discovery_unavailable` (add to Refusal + docs), never 500.
- Tool description: discovery lists services others have paid; it is not an endorsement — quote before buying.
- Tests with a fake catalog (shape: `{"items":[{"resource","type","accepts":[{"scheme","network","amount","asset","payTo",...}],"description","extensions":{"bazaar":{"info":{"input":{"method"}}}},"lastUpdated"}],"pagination":{...},"x402Version":2}`).

### Task M3: Docs and scenario
Update the Czech test scenario artifact for mainnet (Apify, TickTape, discovery) — done by the controller outside the repo.
