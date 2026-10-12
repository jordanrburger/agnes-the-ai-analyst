# Agents that can pay

**In Agnes:** Wallet, and the **Spending** section of an agent on Agents

Give an agent a small budget for one task, and it can buy the paid data or service it needs to finish it, while finance sees every purchase and can stop spending at any moment.

> **Status:** Experimental

**Requires:** an admin who has turned the wallet on and set it up, a personal spending allowance from finance, and Postgres app-state

**Experimental, with real money only by choice.** A new wallet starts on a
test network with test money that has no value. Moving to real money is a
deliberate admin step, and whatever sits in the wallet is the most that can
be lost.

## Why it matters {#why}

Sometimes a task stalls on a small purchase: a paid dataset, one scraper run,
a pay-per-request report. Someone finds a card, signs up, stores a key and
later explains the charge to finance.

With the Agent Wallet you give the agent a **bounded task**: what to buy, why,
how much in total, how much per purchase, and until when. Inside those limits
the agent pays by itself, even in unattended runs; outside them it cannot
spend. The money comes from one company wallet that finance funds and
watches.

**Scenario.** An analyst needs hourly weather data for a flood-risk
dashboard, sold per request. She gives her agent a Spending Mandate: "$5 for
7 days, at most $1 per purchase: buy hourly weather data for Prague from
weather.example for the flood-risk dashboard". The agent checks the price,
buys and uses the data. Finance sees who funded it, which agent bought it and
why.

## What you can do {#can-do}

**Give an agent a budget for one task** · Experimental — A **Spending
Mandate** is an amount, the task, an expiry and an optional cap per purchase;
it can renew monthly. Set it in the agent's **Spending** section, from the
terminal or for one run. The mandate is the approval.

**Stay inside your allowance** · Experimental — Finance gives each person a
**Spending Allowance**, a daily and a monthly ceiling. You can fund agents
only within it. Every purchase must fit the mandate, your allowance and the
company's per-purchase ceiling; the strictest one wins.

**Price first, then buy** · Experimental — The agent can ask for a price
without paying. When it buys, it states the most the result is worth, the
purpose and what it expects to receive. Before anything is paid, an AI check
compares the purchase with the mandate's task and refuses a mismatch; it is on
by default.

**Find paid services** · Experimental — Search a public catalog of payable
services, cheapest first; a listing is not an endorsement.

**See what you bought** · Experimental — Ask your chat "what have I bought?"
or open your purchase history. Each purchase shows the payment state and,
separately, what the seller delivered; a paid purchase that delivered nothing
useful is never shown as a success.

**Budgets on shared agents** · Experimental — Someone using an agent shared
with them can create their own budget for it. The owner can also let named
people or groups spend from the owner's standing budget; a person's own
budget is always used first.

**Buy shared prepaid access** · Experimental — **Purchased Access** lets an
agent buy prepaid access to a service (first: Apify, a web scraping platform)
and share it with colleagues for 14 days. The key stays on the server; nobody,
the agent included, sees it. It works only once the wallet runs on real
money; a test-network wallet refuses it.

**A finance workspace** · Experimental — The **Wallet** page shows the
balance, pending and settled purchases and what needs action, with exports,
allowances, mandates and sellers.

**Contain spending in one click** · Experimental — Freeze a person, revoke a
mandate, block a seller, freeze the whole wallet or revoke purchased access.
Each control says what it stops and what is already on its way.

**A read-only finance agent** · Experimental — A finance member's agent can
summarise the wallet and propose a freeze; only a person can apply it.

## How it looks {#looks}

```screenshot
path: /wallet
state: test-network wallet with a balance, one item under Needs action (low balance), recent activity with a new merchant, spend trend chart with two weeks of data
crop: header with network/funds badge plus the Overview body, without the rail
caption: The finance overview: real or test funds, what needs action, and spend over time.
```

```screenshot
path: /agents (builder, Spending section of one agent)
state: an active Spending Mandate of $5 with a task, cap per purchase and expiry; one spender group listed under "Others who may spend from this budget"
crop: Spending section only
caption: A person gives an agent a budget and a task in the agent's Spending section.
```

```screenshot
path: /wallet/purchases/{purchase_id}
state: one settled purchase with funder, agent, mandate task, stated purpose and expected deliverable, timeline
crop: purchase detail body
caption: One purchase, from who funded it to its settlement.
```

```screenshot
path: /wallet/allowances
state: four people with daily and monthly ceilings, one near its monthly ceiling, one frozen
crop: allowances table
caption: Finance sets each person's ceilings and sees who is closest to them.
```

**Walkthrough.** With an allowance from finance, open your agent on
**Agents**, create a mandate under **Spending** and ask for the data. The agent
gets a price, buys and uses the result; finance sees it on **Wallet**.

## Who controls it {#controls}

Every spending decision belongs to a person. An agent, an agent token or a
connected AI tool can never set an allowance, a limit or a mandate, or raise
its own budget.

| Who | What they can do |
|---|---|
| **Admin** | Turns the wallet on, sets it up, chooses test or real money; everything finance can do |
| **Agent Wallet grant** (finance managers) | Allowances, seller blocks, freezes, revoking any mandate, notices |
| **Agent Wallet investigator grant** | Read, export and handle notices; no spending controls |
| **Finance Reader grant** | Read and export only |
| **A person with an allowance** | Creates, edits and revokes their own mandates; shares a standing budget for their own agent |
| **An agent** | Spends inside its mandate, nothing more |

- **Turning it off stops new spending only.** Finance views, reconciliation
  and freezes keep working.
- **Risk to know.** Whoever holds the wallet's key can move everything in it
  outside Agnes; limits and freezes bind only what agents do through Agnes.
  Keep in the wallet only what you are willing to lose.
- **Creating a mandate** needs an interactive sign-in or your own
  full-surface token; the default terminal login and agent tokens are
  refused.

---

*Below: for builders*

## How it works {#how}

```diagram
title: A brokered purchase
kind: sequence
nodes: Agent (sandbox); Agnes wallet service; Merchant (x402 service); Blockchain (Base, USDC)
edges: Agent (sandbox) -> Agnes wallet service: wallet_paid_fetch(url, max_amount_usd, purpose, expect, idempotency key); Agnes wallet service -> Merchant (x402 service): unpaid request; Merchant (x402 service) -> Agnes wallet service: 402 + price, payee, network; Agnes wallet service -> Agnes wallet service: manifest, intent check, reserve against mandate, allowance, merchant and instance limits; Agnes wallet service -> Merchant (x402 service): same request + signed payment authorization; Merchant (x402 service) -> Agent (sandbox): response (via Agnes); Merchant (x402 service) -> Blockchain (Base, USDC): settle transfer; Blockchain (Base, USDC) -> Agnes wallet service: reconciliation marks the purchase settled
caption: The agent never holds a key, a signature or a credential; Agnes makes the request, checks every limit and signs.
```

**The payment protocol.** Merchants speak x402: a web service answers
`402 Payment Required` with a price, payee and network, and accepts a signed
payment authorization in USDC (a dollar-pegged stablecoin) on the repeated
request. Agnes pays on the Base network. A new wallet uses Base Sepolia (test
USDC with no value); Base mainnet (real USDC) is an explicit admin step.

**Brokered, not handed over.** The sandbox cannot reach a merchant: plain
HTTP to a merchant is blocked. The agent calls a wallet tool; the server sends
the request, reads the `402` terms, picks terms it can pay, validates the
payee against the merchant's manifest, runs the intent check, reserves the
amount against every limit in one transaction, signs one authorization and
repeats the request with it. Requests go only to public `https` addresses and
redirects are not followed.

**One wallet, bounded loss.** Each instance has one operating wallet. Its key
is stored encrypted in the server's vault and used only to sign validated USDC
transfers. The treasury stays outside Agnes; finance tops the wallet up by
hand, so the balance caps what can be lost.

**A ledger that tolerates uncertainty.** A purchase moves through *reserved* →
*signed* → *settled* or *released*. A signed payment is resolved only from
what the chain finalizes, and limits count every outstanding reserved or
signed purchase. Reconciliation compares the ledger with the chain; a mismatch
it cannot explain halts purchases until a person checks and resumes, and a
chain balance lower than the ledger accounts for raises a Balance Shortfall
under Needs action. The payment window follows the merchant's timeout up to
an instance ceiling (`wallet.authorization_validity_seconds`, default 900
seconds). Every purchase carries an idempotency key, and an identical request
is refused as `duplicate_intent` while an earlier one is unresolved, so a
retry never pays twice.

**Checked formally.** The purchase protocol is modelled in TLA+ and exercised
by a stateful concurrency test against the real service and database: spend
never exceeds a limit it was checked against, a merchant receives one
authorization per key, and no signed payment is re-sent after a freeze. The
model found a real bug (a re-send after a freeze), which is fixed.

**Purchased Access as a connection.** Prepaid access is bought through a
reviewed adapter per service; the credential goes to the vault and the
service's tools appear as an MCP source, shared up to the reach of the person
who paid.

**Setup notes.**

| Item | Value |
|---|---|
| `wallet` switch | Off by default; admin, Server configuration; gates only new spending |
| `wallet_intent_check` switch | On by default; admin, Server configuration |
| Backend | Postgres app-state only |
| Chain access | A JSON-RPC endpoint for the chosen network |
| Discovery catalog | Refreshed hourly; `wallet.discovery_url` points it elsewhere |

## Build on it {#build}

### Complete example: give an agent $5 for one task and check what it bought

**Prerequisites.** The wallet is on and provisioned, finance has given you a
Spending Allowance of at least $5, and you are signed in interactively or
with your own full-surface token (`agnes auth import-token`). You need the
agent's id.

```bash
agnes wallet mandate create --agent <agent-id> --amount 5 \
  --task "Buy hourly weather data for Prague from weather.example for the flood-risk dashboard" \
  --expires-in-days 7 --cap 1
agnes chat <agent-slug>
#   > Get last week's hourly weather for Prague and chart the rainfall.
agnes wallet purchases --agent <agent-id>
```

**Expected result.** The mandate is listed as active with $5 remaining. In
the chat the agent quotes the price, buys within the $1 cap and uses the
data. `agnes wallet purchases` lists the purchase with its amount, merchant,
payment state (`signed` until the chain confirms it, then `settled`) and
what the merchant delivered. Finance sees the same purchase on **Wallet**.

**Typical refusals.** A refused purchase pays nothing and names the reason:
`intent_rejected` (the purchase does not fit the mandate's task),
`over_purchase_cap` or `mandate_exhausted` (the mandate's limits),
`allowance_missing` or `allowance_daily_exhausted` (your allowance),
`merchant_blocked`, `wallet_frozen`, or `duplicate_intent` (the same request
is already in flight). With no budget of your own the answer reads "No budget
for your runs. Create your own in Spending or ask the agent owner to share."

### Reference

CLI for people:

```bash
agnes wallet mandate list
agnes wallet mandate update <mandate-id> --spender group:<group-id>
agnes wallet funding --agent <agent-id>
agnes wallet purchases --since 2026-10-01 --json
agnes wallet discover "weather" --max-usd 0.05
```

CLI for a desktop agent with its own agent token:

```bash
agnes wallet status
agnes wallet buy https://merchant.example/report --max-usd 0.25 \
  --purpose "needed for the churn analysis" --expect "a CSV of churn by month" --quote
```

Finance and admins: `agnes admin wallet overview`, `purchases --csv`,
`reconciliation`, `allowance set <email> --daily 2 --monthly 20`,
`merchant block <id> --reason ...`, `freeze --reason ...`, `unfreeze`,
`access list`, `access revoke <id> --reason ...`, `catalog status|refresh`.

A one-run budget on the agent API:

```bash
curl -sS -X POST https://<your-agnes>/api/v1/agents/<slug>/responses \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"input": "Get this week'\''s weather report for Prague",
       "mandate": {"amount_usd": "2", "task": "Buy one weekly weather report for Prague from weather.example", "per_purchase_cap_usd": "1"}}'
```

REST (all under `/api/v1/wallet`): `POST /mandates`, `GET /mandates`,
`PATCH` and `DELETE /mandates/{mandate_id}`, `GET /status`, `GET /funding`,
`POST /purchases`, `GET /my/purchases`, `POST /access`; finance:
`GET /overview`, `GET /finance/purchases`, `GET /finance/reconciliation`,
`POST /freeze`, `POST /unfreeze`, `PUT /allowances/{user_id}`,
`PATCH /merchants/{merchant_id}`.

MCP and in-run tools: `wallet_status`, `wallet_paid_fetch` (`paid_fetch` on
the native runner), `wallet_discover`, `wallet_my_purchases`,
`wallet_funding`, `wallet_buy_access`, `wallet_access_share`; read-only
finance tools such as `wallet_overview`, `wallet_purchases`,
`wallet_reconciliation` and `wallet_catalog_status`.

## Extend it {#extend}

- **Become a merchant.** Any HTTP service that answers `402` with x402 terms
  in USDC on Base can be paid. Publish a manifest at `/.well-known/x402` (or
  `/agent.json`) that pins your payee and price ceiling; the merchant guide
  lists exactly what the wallet expects.
- **A payment agent for other agents.** Give one agent a standing budget and
  let other agents `@delegate` purchases to it. The delegate runs as the
  person who started the turn, so it spends that person's budget.
- **A finance agent.** Build an agent for a finance group that reads the
  wallet every day and proposes actions.
- **Discovery source.** An admin can point the hourly catalog refresh at
  another catalog (`wallet.discovery_url`).

## What's next {#next}

Designed or listed as follow-ups, **not available yet**:

- Prepaid access from services beyond Apify (each needs a reviewed adapter),
  top-ups in place and automatic renewal (today a renewal buys the next
  access by hand).
- Passing part of a mandate on to a sub-run or another agent.
- Physical goods.

## Learn more {#more}

- User guides: `/documentation/agent-wallet`, `/documentation/purchased-access`,
  `/documentation/agent-wallet-merchants`
- [Agents that work for you](p05-agents) — mandates live on agents; delegation
- [Governance, privacy and cost](p10-governance) — grants and audit
- [Technical deep dive](t-technical-deep-dive)

<!-- sources: app/user_docs/agent-wallet.md, app/user_docs/agent-wallet-merchants.md, app/user_docs/purchased-access.md, docs/superpowers/specs/2026-10-02-agent-wallet-design.md, docs/superpowers/specs/2026-10-03-wallet-shared-access-design.md, docs/wallet-formal-model.md, docs/adr/0002-agent-wallet-custody.md, docs/adr/0003-spending-mandate-autonomy.md, docs/adr/0004-wallet-ledger-and-uncertain-settlement.md, docs/adr/0005-brokered-purchases.md, docs/adr/0011-purchased-access-as-mcp-source.md, app/switches.py (wallet, wallet_intent_check), app/resource_types.py (_wallet_blocks), app/api/wallet_mandates.py, app/api/wallet_purchases.py, app/api/wallet_history.py, app/api/wallet_access.py, app/api/wallet_finance.py, app/api/agent_runtime.py (MandateSpec), src/wallet/refusals.py, src/wallet/intent.py, src/wallet/mandates.py, app/api/mcp/foundation_tools.py, cli/commands/wallet.py, cli/commands/admin_wallet.py, changelog.d/wallet-allowed-spenders.md, changelog.d/wallet-spending-for-shared-agents.md, changelog.d/wallet-limits-count-outstanding-exposure.md, changelog.d/wallet-balance-shortfall-alarm.md, changelog.d/3567-wallet-payment-window.md, changelog.d/3586-wallet-catalog-status.md, docs/product/product-pages/REVISION-1.md, docs/product/product-pages/research/astra-review-1.md -->
