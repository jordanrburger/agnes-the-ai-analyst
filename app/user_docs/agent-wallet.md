---
title: Agent Wallet
summary: Let an agent pay for a paywalled data service from the company wallet, within a budget you set. Experimental.
section: Building with Agnes
order: 40
requires: wallet
---

## What it is

The Agent Wallet lets an agent pay for a service that sits behind a paywall
(an x402 service) while it works for you, without you handing it a card or a
key. The money comes from one company wallet that your finance team funds,
and the agent can spend only what you gave it for one task: a Spending
Mandate.

This feature is **experimental**. It runs on the Base Sepolia test network
(test USDC with no monetary value) by default, or on Base mainnet with real
USDC when an admin chooses it (see [Mainnet](#mainnet)). It needs a Postgres-backed
{{ brand }} instance, and an admin has to switch it on in
[server configuration](/admin/server-config) (the `wallet` switch). Nothing is
spent until a person gives an agent a budget.

Three limits apply to every purchase, and the strictest wins: the Spending
Mandate you gave the agent, your own Spending Allowance (a daily and a monthly
ceiling finance sets for you), and the per-purchase ceiling of the instance.

## For finance and admins

Everything here is a person's decision. Agents, agent tokens and the MCP
surface can never set a key, an allowance or a limit.

1. **Create the operating key.** Run `agnes admin wallet key generate`. It
   makes a fresh key on your machine, prints the address and the key once, and
   uploads the key to the server's vault, creating the wallet on the network
   set in `wallet.network`. Back it up: the server never shows it
   again. `agnes admin wallet key set` stores a key you already have, and
   `agnes admin wallet key delete` retires the wallet.
2. **Set the chain endpoint.** `agnes admin wallet rpc set` stores a JSON-RPC
   URL for the configured network, or for the one `--network` names (it can
   contain an API key, so it is write-only).
   `agnes admin wallet secrets` shows whether the key and each network's
   URL are set, never their values.
3. **Fund the address.** Send USDC to the wallet address on the wallet's
   network: test USDC on Base Sepolia, real USDC on Base mainnet.
   A deposit is noticed and journaled automatically.
4. **Give people an allowance.** `agnes admin wallet allowance set <email>
   --daily 2 --monthly 20` (an email or a user id) sets a user's ceilings in
   USD, as does the Allowances tab of [Wallet](/wallet); `--frozen` stops that
   user's spending. `agnes admin wallet allowance list` shows them. A user with
   no allowance cannot give an agent any budget.
5. **Watch it.** `agnes admin wallet overview` shows the balance, what is
   still outstanding, what has settled and the wallet's state.
   `agnes admin wallet purchases` lists every Wallet Purchase, filterable by
   user, agent, merchant, mandate, state and date, and `--csv` prints the export.
6. **Control merchants.** Agents choose their own merchants and need no
   approval to pay a new one; you see each merchant once it is used. `agnes admin wallet merchants` lists
   them, `merchant block <id> --reason ...` refuses a merchant, `merchant
   promote <id> --daily-usd ... --monthly-usd ...` sets ceilings for it, and
   `merchant unblock <id>` undoes a block.
7. **Freeze.** `agnes admin wallet freeze` stops all new spending at once,
   and signed payments are no longer re-sent to the merchant, neither when an
   agent retries nor by a purchase that is still retrying its own delivery
   (the attempt already on its way finishes); `unfreeze` resumes both. Turning the `wallet` switch off does the
   same. A payment the merchant already received can still settle on the
   chain, and one that never settles is released when it expires.

The same actions are available over the API (see the
[API reference](/documentation/api)) for admins and holders of the Agent
Wallet grant.

Notices: admins and Agent Wallet grant holders are told, in the app and by
email, about a low balance, a signed purchase that stays unresolved, a deposit,
and an outflow that no purchase explains. A mismatch between the chain and the
ledger halts the wallet: reconciliation stops and every new purchase is refused
(`wallet_halted`). Check the wallet on a block explorer, then run
`agnes admin wallet resume-scan`; the next run checks the chain again and halts
again if it still disagrees. An RPC URL that points at the wrong chain does not
halt anything: that network's wallets are not reconciled and purchases are
refused (`chain_unavailable`) until the URL is fixed, and you get a notice
naming the network.

Optional settings under `wallet:` in [server configuration](/admin/server-config)
include the per-purchase ceiling (`max_purchase_usd`), the low-balance
threshold and the intent check. The intent check has a model compare each
purchase with the task before it is signed and refuse a mismatch; it needs a
working model provider.

**What a key leak means.** The operating key can move everything in the wallet
directly on the chain, around {{ brand }}. Allowances, mandates and freezes
limit what agents can do through {{ brand }}; they do not protect against
someone who holds the key. Keep only what you are willing to lose in the
wallet. If a key leaks, run `agnes admin
wallet key delete`, move any funds out, and generate a new key.

## The Wallet page

Finance works in the browser on [Wallet](/wallet), the "Wallet" item in the
side rail. It is shown to admins and to members of a group that holds the
Agent Wallet grant, while the `wallet` switch is on or once a wallet has ever
been set up on this instance, so finance can still follow and freeze an old
wallet after the switch goes off. Anyone else does not see the item and the
page answers 403. It has six tabs:

- **Overview**: the balance, what is outstanding and settled, and the wallet's
  state.
- **Purchases**: every Wallet Purchase, with filters and a date range, and a
  CSV export of what the filters show. The table shows the newest 500 matches
  and the CSV at most 1000; narrow the date range to reach older ones.
- **Merchants**: each merchant an agent has paid, its spend today and this
  month, and the controls to block, unblock or set ceilings.
- **Allowances**: each person's daily and monthly ceilings and their freeze,
  set by their email.
- **Notices**: every wallet notice, delivered or not, newest first. This is the
  only place notices persist: the in-app pop-up reaches only people who are
  online at that moment, and email goes out only where the instance has SMTP
  configured.
- **Security**: freezing the wallet, and resuming reconciliation after a halt.

## Set up a Finance group

1. On [Access](/admin/access), create a group, for example "Finance", and add
   the people to it.
2. Grant that group the **Agent Wallet** resource.

Or from the CLI: `agnes admin group create Finance`, `agnes admin group
add-member Finance <email>`, then `agnes admin grant create Finance wallet
default`. Members can then use the [Wallet](/wallet) page and the
`agnes admin wallet` commands without being admins.

## A finance agent

An agent run by a finance member can read `wallet_overview` and
`wallet_purchases` over MCP, summarise the wallet every day, and propose that
a merchant be blocked or the wallet frozen. It cannot do either: every write
stays with a person on [Wallet](/wallet).

## Mainnet

On Base mainnet the wallet holds **real money**: every purchase moves real
USDC and cannot be reversed. Start small, with a balance you can afford to
lose and tight allowances, and raise them only once you trust what the agents
buy.

Do these in this order:

1. Store a Base mainnet JSON-RPC URL with
   `agnes admin wallet rpc set --network base`. Each network keeps its own URL,
   so the Base Sepolia one stays in place for the wallet you are leaving.
2. In [server configuration](/admin/server-config), set `wallet.network` to
   `base`. This does not touch the live wallet; it decides the network of the
   next one.
3. Run `agnes admin wallet key generate` (or `key set`). The previous wallet is
   retired and a new one is created on Base mainnet. Its history stays in the
   ledger.
4. Send real USDC on Base (not Ethereum, not another chain) to the new
   address. You can follow the wallet and every settlement on
   [basescan.org](https://basescan.org).

Do not switch networks while purchases are in flight. Setting a key on a new
network is refused (`purchases_in_flight`) while the live wallet still has
reserved or signed purchases; wait until `agnes admin wallet overview` shows
nothing outstanding. A retired wallet keeps being reconciled on its own
network's RPC until its last signed purchase settles or expires, so keep that
URL set.

`agnes admin wallet overview` shows which network the wallet is on. Switching
back to Base Sepolia works the same way: set its RPC URL if it is missing,
change the setting, then set a key.

## For users: give an agent a budget

You pay for what your agents buy, within the allowance finance gave you. A
budget belongs to one agent and one task.

- **In the agent builder.** Open [Agents](/agents), pick the agent and use its
  Spending section to set an amount, the task the money is for, an optional
  per-purchase ceiling and an expiry.
- **From the CLI.** `agnes wallet mandate create --agent <agent-id> --amount 5
  --task "buy the report the analysis needs" --expires-in-days 7`. Add `--cap`
  for a per-purchase ceiling, `--period monthly` for a budget that renews, and
  `--session` to tie it to one chat. `agnes wallet mandate list` shows yours and
  `agnes wallet mandate revoke <id>` stops future spending at once.
- **For one run only.** A call to `POST /api/v1/agents/{slug}/responses` can
  carry `mandate: {amount_usd, task, per_purchase_cap_usd}`; the budget exists
  for that run alone.

Only an agent working for you spends your budget. A purchase from a shared
chat you joined as a participant, or from a delegated session that works for
someone other than the person calling, is refused with
`wallet_requires_agent`.

Revoking stops new purchases. A payment already signed still completes, and
counts against your limits. There is at most one standing budget per agent and
user, and an agent can never raise its own.

## For agents: quote first, then buy

Inside a run, an agent has three tools. On the default `kai-agent` engine
they are `wallet_paid_fetch`, `wallet_status` and `wallet_discover`; on the
native runner the purchase tool is called `paid_fetch`. Both behave the same,
and neither asks for approval: the Spending Mandate is the approval. The steps
below say `paid_fetch` for either name.

1. Check `wallet_status`: the task, what remains and what is outstanding.
   If you do not know a service yet, search with `wallet_discover` (see
   [Find services](#find-services)).
2. Ask for a quote with `paid_fetch` and `quote_only`. The merchant's price,
   payee and network come back and nothing is paid. If the merchant offers a free
   preview, try it first.
3. Buy: call `paid_fetch` again without `quote_only`, with `max_amount_usd` set
   to the most the answer is worth, a purpose and what you expect to receive.
   A higher price is refused, not paid. Any call without `quote_only` can pay,
   whatever the URL looks like.

Every purchase carries an idempotency key. If a call fails or its answer is
lost, retry with the **same** key: the stored result comes back and nothing is
paid twice. A new key is a new purchase. While the wallet is frozen, halted or
switched off, or your allowance is frozen, a retry of a signed purchase is not
sent to the merchant again: it comes back as `signed` with
`response_available: false` (or the stored response, if there is one) and
`refusal` names why (`wallet_frozen`, `wallet_halted`, `wallet_disabled`,
`user_frozen`).

A purchase moves through these states: **reserved** (the amount is held against
every limit), **signed** (the payment authorization was created and sent),
**settled** (the chain confirmed the transfer; the money is spent) and
**released** (it did not happen; the hold is freed). A signed purchase is
resolved only from what the chain finalizes, so it can stay signed for a short
while.

A refusal names its reason and nothing was paid; do not repeat the same call.

| Code | Meaning |
|---|---|
| `wallet_disabled`, `wallet_not_configured`, `wallet_frozen` | The wallet is off, has no key or RPC yet, or is frozen. |
| `wallet_halted` | Reconciliation stopped on a chain mismatch; an admin must check the chain and resume it. |
| `chain_unavailable` | The chain endpoint points at another network. The hold was released and nothing was paid. |
| `wallet_requires_agent` | The call does not come from an agent working for the calling person: no agent, a shared chat joined as a participant, or a session working for someone else. |
| `no_active_mandate`, `mandate_exhausted` | No budget for this agent, or it is used up. |
| `allowance_missing`, `allowance_daily_exhausted`, `allowance_monthly_exhausted`, `user_frozen` | The person's allowance does not allow it. |
| `merchant_blocked`, `merchant_budget_exhausted` | Finance blocked the merchant, or its ceiling is reached. |
| `over_max_amount`, `over_purchase_cap`, `over_instance_ceiling` | The price is above your `max_amount_usd`, the mandate's per-purchase cap, the merchant's own published maximum (the lower of the two applies) or the instance ceiling. |
| `unsupported_terms`, `payee_mismatch` | The merchant asked for something the wallet does not do, or the payee changed. |
| `purchase_in_flight`, `duplicate_intent` | Another purchase is being reserved, or the same request just ran. |
| `purchase_released` | This idempotency key's purchase was released before anything was paid. Nothing was spent; retry with a new idempotency key. |
| `intent_rejected`, `intent_check_unavailable` | The check found the purchase does not fit the task, or could not run. |
| `request_too_large`, `idempotency_conflict` | The request is over the size limit, or the key was reused with a different request. |
| `discovery_unavailable` | The service catalog has not been copied to this instance yet. Nothing was paid; try again later or use a URL you already know. |
| `use_buy_access` | The URL belongs to a service sold as prepaid access; buy it with `wallet_buy_access`. |

The codes for buying, sharing and calling prepaid access are listed on
[Purchased Access](/documentation/purchased-access#refusals).

## Buying prepaid access

Some services sell a prepaid token instead of charging per call. An agent buys
one with `wallet_buy_access` inside its mandate, shares it with colleagues and
calls the service's tools through {{ brand }}; the token is never shown to
anyone. How buying, sharing, expiry, renewal and revocation work, and what
finance can do, is on [Purchased Access](/documentation/purchased-access).

## Find services

`wallet_discover` (in a run) and `agnes wallet discover [QUERY] [--max-usd
0.05] [--limit 20] [--json]` (from a terminal, with your own login or an agent
token) search the public x402 Bazaar catalog for paid services the wallet can
pay: on the wallet's network, in USDC, cheapest first. Every word of the query
must appear in the service's description or address, and a query may have at
most 10 words. Each result shows the
address, HTTP method, price per call and payee.

{{ brand }} keeps its own copy of the whole catalog and refreshes it every hour
while the wallet is switched on, so a search covers every listed service and
answers at once. The answer says when the copy was last refreshed
(`catalog_synced_at`). Right after the wallet is first switched on, the copy
can take up to an hour to arrive; until then a search answers
`discovery_unavailable`.

The catalog lists services others have paid; a listing is not an endorsement.
Quote a service (`quote_only`, or `agnes wallet buy --quote`) before buying it,
and check the price against what the answer is worth. Discovery itself is free
and pays nothing. While the wallet is switched off, searches still answer from
the last copy, which is no longer refreshed. An admin can point the hourly
refresh at another catalog with the `wallet.discovery_url` setting in
[Server config](/admin/server-config); it must be a public https address.

## Desktop coding agents

An agent running on a desktop (Claude Code and similar) buys with its own agent
token, never with your login. To create one, open [Agents](/agents), pick the
agent, and in its Spending section use **Create agent token for desktop use**:
give the token a name, choose when it expires (30 days, 90 days or a year) and
select **Create token**. The token is shown once, with a copy button and the
commands to run next; it cannot be shown again, so copy it before you leave the
page.

The control is there only while the Agent Wallet is switched on, only for the
agent's owner, and only for an agent with its own scope. An agent that can reach
everything you can (such as the default agent) cannot get an agent token. Agent
tokens are created from your signed-in browser session; a token cannot create
another token.

Keep the agent token in its own configuration directory, so it does not replace
your own login, and import it:

`import-token` asks for the token without echoing it, so it never lands in shell history.

```bash
export AGNES_CONFIG_DIR=~/.config/agnes-<agent>
agnes auth import-token --server {{ server_url }} --skip-verify
agnes wallet status
agnes wallet buy https://merchant.example/report --max-usd 0.25 \
  --purpose "needed for the churn analysis" --expect "a CSV of churn by month" --quote
```

Rerun without `--quote` to pay. The command prints `idempotency key: <key>` to
stderr before it sends anything; if the connection drops it exits 3 with the
outcome unknown, and rerunning with `--idempotency-key <key>` returns the stored
result instead of paying again. The
agent spends the standing budget its owner gave it. A person's own login is
refused here on purpose: only an agent buys.

## A payment agent for other agents

To keep spending in one place, give a single "payment" agent a standing budget
and let other agents delegate the purchase to it with an @delegate request. The
delegate runs as the person who started the turn, so it spends that person's
budget and allowance, never its owner's. Other agents then need no budget of
their own.
