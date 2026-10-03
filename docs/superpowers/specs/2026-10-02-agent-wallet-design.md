# Agent Wallet — design

Status: proposed (experimental, off by default). Reader-facing version (Czech,
with diagrams): Agnes Artifact "Peněženka pro agenty".

## Problem

Agents in Agnes can reason, query data and call tools, but cannot buy a
service they need to finish a task (a scraper run, a paid dataset, a print
job). The x402 protocol lets an HTTP service answer `402 Payment Required`
with machine-readable terms and accept a signed stablecoin payment on retry.
Agnes should let an agent pay such services from company money, within a
budget a person gave it, without anyone approving individual purchases.

## Requirements

1. **Funding.** The company funds one operating wallet per instance (USDC on
   Base). Finance tops it up by sending USDC to its address from a treasury
   Agnes never controls.
2. **Allowances.** Finance sets, per user, a daily and a monthly spending
   allowance. No allowance means the user cannot fund agents.
3. **Spending Mandates.** A user gives an agent (one run, or an agent
   standing over a period) a mandate: amount, task description, expiry,
   optional per-purchase cap. The mandate is the whole authorization:
   inside it the agent picks merchants, tries them and pays, and no human
   approves anything. This must work in headless runs.
4. **Merchants.** Any x402 merchant may be paid. Agnes records every merchant
   agents pay automatically. Finance can block a merchant and can promote a
   proven one to its own daily/monthly budget line.
5. **Hard limits.** Every purchase must pass, atomically: wallet not frozen,
   agent and mandate active, amount within mandate remainder, within the
   grantor's daily and monthly allowance, within the merchant's budget line
   if promoted, within the instance per-purchase ceiling, merchant not
   blocked, pinned network and asset.
6. **No double payment.** Once an authorization is signed, the purchase is
   possibly paid until the chain proves it settled or expired. It keeps its
   reservation and is retried only with the same signed authorization.
7. **Switching off is safe.** Turning the feature off or retiring the key
   stops new spending only; outstanding purchases are still reconciled and
   finance still sees them.
8. **Evidence.** Every purchase records who (grantor user, agent, session,
   turn), what (request, merchant, terms, purpose, expected deliverable),
   how much, the signed authorization, the settlement and the response hash.
9. **Finance surface.** Balance, committed exposure, settled spend by
   user/agent/merchant/mandate, possibly-paid purchases, CSV export, freeze of
   wallet/user/agent/merchant, notifications (low balance, allowance 80% and
   100%, new merchant, purchase unresolved too long, unexplained on-chain
   outflow).
10. **Same everywhere.** Identical behaviour on managed and on-prem instances;
   configuration in `instance.yaml`, secrets in the vault.

## Defaults

Authorization validity 120 s; settlement and release only from `finalized`
blocks; abandoned
`reserved` lease 60 s; at most one `reserved` purchase per mandate;
identical request on the same mandate within 10 minutes refused as a
duplicate; instance per-purchase ceiling 5 USD; intent check on, 15 s
timeout. All are `wallet:` settings except the intent check, which is the
`wallet_intent_check` switch.

## Decisions

- Custody: [ADR-0002](../../adr/0002-agent-wallet-custody.md)
- Mandate as the authorization object: [ADR-0003](../../adr/0003-spending-mandate-autonomy.md)
- Ledger and settlement uncertainty: [ADR-0004](../../adr/0004-wallet-ledger-and-uncertain-settlement.md)
- Explicit brokered purchase tool, not egress interception: [ADR-0005](../../adr/0005-brokered-purchases.md)

## Out of scope for the first release

Prepaid merchant tokens (e.g. Apify's), passing part of a mandate to a
sub-run or a new agent, physical goods and data-disclosure enforcement, a web UI
page. Each is its own follow-up plan. Base mainnet is now supported
(`docs/superpowers/plans/2026-10-03-agent-wallet-mainnet.md`): `wallet.network`
(`base-sepolia` default, or `base`) chooses the network when the key is set,
and every wallet row keeps its own network, so purchases and reconciliation
always use the wallet's network, never the current setting.
