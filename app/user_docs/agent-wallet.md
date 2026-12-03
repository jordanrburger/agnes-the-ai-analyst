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

This feature is **experimental**. A new instance runs it on the Base Sepolia
test network (test USDC with no monetary value); an admin can move it to Base
mainnet, where every purchase spends real USDC (see [Mainnet](#mainnet)). Do
not assume which one your instance uses: `agnes wallet status` and the agent's
`wallet_status` tool print the network and whether it spends real or test
funds, and the [wallet page](/wallet), for those who can open it, shows the
same next to the wallet's status. It needs a Postgres-backed {{ brand }}
instance, and an admin has to switch it on in
[Instance settings](/admin/server-config) (the `wallet` switch). Nothing is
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
   USD, as does the Allowances page of [Wallet](/wallet); `--frozen --reason ...`
   stops that user's spending. `agnes admin wallet allowance list` shows them. A user with
   no allowance cannot give an agent any budget.
5. **Watch it.** `agnes admin wallet overview` shows the balance, what is
   still outstanding, what has settled and the wallet's state.
   `agnes admin wallet purchases` lists every Wallet Purchase, filterable by
   user, agent, merchant, mandate, state and date, and `--csv` prints the export.
6. **Control merchants.** Agents choose their own merchants and need no
   approval to pay a new one; you see each merchant once it is used. `agnes admin wallet merchants` lists
   them, `merchant show <id>` shows one, `merchant block <id> --reason ...` refuses a merchant, `merchant
   promote <id> --daily-usd ... --monthly-usd ...` sets ceilings for it, and
   `merchant unblock <id>` undoes a block.
7. **Freeze.** `agnes admin wallet freeze --reason ...` stops all new spending at once,
   and signed payments are no longer re-sent to the merchant, neither when an
   agent retries nor by a purchase that is still retrying its own delivery
   (the attempt already on its way finishes); `unfreeze` resumes both. Turning the `wallet` switch off does the
   same. A payment the merchant already received can still settle on the
   chain, and one that never settles is released when it expires.

The same actions are available over the API (see the
[API reference](/documentation/api)) for admins and holders of the Agent
Wallet grant.

Notices: admins, Agent Wallet grant holders, Agent Wallet investigators and
Finance Readers are told, in the app and by email, about a low balance, a signed purchase that stays unresolved, a deposit,
and an outflow that no purchase explains. A mismatch between the chain and the
ledger halts the wallet: reconciliation stops and every new purchase is refused
(`wallet_halted`). Check the wallet on a block explorer, then run
`agnes admin wallet resume-scan --reason ...` with what you checked; the next run checks the chain again and halts
again if it still disagrees. An RPC URL that points at the wrong chain does not
halt anything: that network's wallets are not reconciled and purchases are
refused (`chain_unavailable`) until the URL is fixed, and you get a notice
naming the network.

Optional settings under `wallet:` in [Instance settings](/admin/server-config)
include the per-purchase ceiling (`max_purchase_usd`), the low-balance
threshold and the intent check. The intent check has a model compare each
purchase with the task before it is signed and refuse a mismatch; it needs a
working model provider. It accepts a purchase whose deliverable plausibly serves
the task, even when the agent's project name differs from the task's, but the
good actually bought has to fit: a merchant that matches by address alone is not
enough.

`authorization_validity_seconds` is the payment window ceiling: the longest time
a merchant can collect a payment the wallet signs. The wallet uses the
merchant's `maxTimeoutSeconds` (60 seconds if unset), up to this value; the
default is 900 seconds (15 minutes). A change applies to payments signed after
it; earlier ones keep their window. It must be a whole number of seconds above
0: the Instance settings page refuses anything else, and a hand-edited
invalid value stops all signing with `authorization_ceiling_invalid` until it is
fixed, rather than signing with a guessed window.

**What a key leak means.** The operating key can move everything in the wallet
directly on the chain, around {{ brand }}. Allowances, mandates and freezes
limit what agents can do through {{ brand }}; they do not protect against
someone who holds the key. Keep only what you are willing to lose in the
wallet. If a key leaks, run `agnes admin
wallet key delete`, move any funds out, and generate a new key.

## The Wallet page

Finance works in the browser on [Wallet](/wallet), the "Wallet" item in the
side rail. It is shown to admins, to members of a group that holds the Agent
Wallet grant (managers) and to members of a group that holds the Agent Wallet
investigator grant (read, export and notices) and to members of a group that
holds the Finance Reader grant (read-only), while the `wallet` switch is on or once a wallet has
ever been set up on this instance, so finance can still follow and freeze an
old wallet after the switch goes off. If the switch is off and no wallet has
been set up, a direct link explains that the Agent Wallet is off. When the
wallet is available, the same access rules apply to direct links.

A header on every page says whether the wallet holds real or test funds, on
which network, whether it is active or frozen and how recently reconciliation
ran. Banners under it list what needs action.

Each page has its own address, so a filtered view can be bookmarked or shared.
A search on these pages looks through every record, not only the rows already
loaded: every word you type must appear, in any order, ignoring case and
accents. Amounts, dates and states are filters, not search words.

- **Overview** (`/wallet`): what needs action, the figures explained
  below, recent activity, spend over time, the top merchants, people and agents, the largest
  purchases and how to fund the wallet.
- **Purchases** (`/wallet/purchases`): every Wallet Purchase a page at a time,
  searched by merchant, purpose, agent or person, filtered by person, agent,
  merchant, state and date, sorted by date or amount, with a CSV download of
  the same search and filters.
- **Purchase detail** (`/wallet/purchases/<id>`): one purchase with who funded
  it, which agent bought under which Spending Mandate, the purpose and
  expected deliverable as the agent stated them, a timeline, the settlement
  on a block explorer and technical details. Managers can revoke the mandate,
  block the merchant or freeze the person from here.
- **Reconciliation** (`/wallet/reconciliation`): the wallet's cash for a month
  or a date range, and the current position next to it.
- **Allowances** (`/wallet/allowances`): each person's daily and monthly
  ceilings, what they used today and this month as a share of each ceiling,
  and their freeze. Sort by utilisation to see who is closest to a ceiling.
  A current user's name opens their page (`/wallet/allowances/<user id>`).
  References to removed accounts read **Deleted user**.
- **Mandates** (`/wallet/mandates`): every Spending Mandate with its person,
  agent, task, usage window and what is left, searched by task, agent or
  person. A mandate opens its own page (`/wallet/mandates/<id>`).
- **Merchants** (`/wallet/merchants`): each merchant an agent has paid, its
  limits (standard, custom or blocked), its spend and the controls. A
  merchant opens its own page (`/wallet/merchants/<id>`).
- **Notices** (`/wallet/notices`): every wallet notice, delivered or not,
  searched by its title and text. This is the lasting record: the in-app pop-up reaches only people who are online
  at that moment, and email goes out only where the instance has SMTP
  configured.
- **Settings** (`/wallet/settings`): who froze the wallet and why, freezing
  and unfreezing, reconciliation health and resuming it after a halt, how to
  fund, who has access and your notification preferences.
- **Access** (`/wallet/access`): prepaid access the agents bought, searched by
  service, agent or person; see
  [Purchased Access](/documentation/purchased-access).

### Needs action and Recent activity

The Overview separates what needs a person from what only informs.

**Needs action** lists three kinds of item, and the difference matters.

- **A live condition** is something that is true right now: a low balance,
  a halted or delayed reconciliation, an outflow nobody can explain, a
  Balance Shortfall, a signed purchase that stays unresolved past `wallet.unresolved_alert_minutes`
  (overdue settlement). It cannot be dismissed. It leaves the list when the
  condition ends, and it says what to do next.
- **While reconciliation is delayed or halted** there is one item for it, not
  one per consequence: it says how long {{ brand }} has not checked the
  wallet's payments, how many signed purchases (and how much) it cannot
  confirm in the meantime, why the last check failed when it knows (with the
  provider's own answer in plain text under the cause), and that an
  {{ brand }} administrator must restore checking, except when the provider is
  only limiting requests (then {{ brand }} retries by itself) or when the check
  runs and is only catching up with the chain (then the item says nothing needs
  to be done). Not being able to
  confirm a payment says nothing about whether it succeeded or failed. The
  item turns urgent once the delay exceeds
  `wallet.reconciliation_urgent_minutes` (240 by default) or when a purchase
  was already overdue before checking stopped. A separate overdue-settlement
  item ("N purchases not confirmed on chain") appears only while
  reconciliation is current, because only then is a missing payment a real
  payment problem.
- **A Balance Shortfall** appears when the wallet holds less USDC on chain than
  {{ brand }} can account for. {{ brand }} reads the chain balance at one recent
  block and compares it with the ledger balance minus every signed purchase
  (a signed purchase may be paid out at any moment, so it is allowed for
  rather than counted as a deficit). It does not wait for reconciliation: it shows while reconciliation
  is current, delayed or halted, and the reconciliation job checks it first on
  every run. It is a lower bound, not proof of a loss: it detects a deficit
  larger than everything still outstanding, but does not say where the money
  went; the unexplained-outflow item does that once reconciliation has read
  the transaction. A balance that cannot be read, or a block older than what
  reconciliation has already read, gives no verdict and never clears it. It
  clears by itself once the deficit is accounted for in the ledger, and a
  wallet whose address was fully retired is no longer checked.
- **A notice about a condition** is the message {{ brand }} raised when such a
  state began: a low balance, a purchase that stays signed, a halted
  reconciliation, a Balance Shortfall, an RPC that points at the wrong chain, a paid Purchased
  Access that was not delivered, a low Purchased Access balance. {{ brand }}
  resolves it by itself once the state recovers, and records "Resolved
  automatically" with the reason; the notice log shows the resolver as "Agnes
  (automatic)". Only a successful reading counts: a balance that could not be
  read never clears a low-balance notice. If the same problem comes back, a new
  notice is raised.
- **A notice that needs investigation** never resolves itself: an outflow no
  purchase explains, a Purchased Access that could not be provisioned, a
  canceled payment authorization. Someone looks, then resolves it with a note.

Notices of either kind stay in Needs action however old they are. When there
are more than the list shows, it says so and links to
[Notices](/wallet/notices?status=unresolved).

**Recent activity** lists the notices that only inform, from the last
`wallet.attention_window_days` days, resolved or not: a new merchant, a
deposit, a spending allowance nearly used, a Purchased Access that expires
soon or has expired. A long run of activity never pushes an item out of
Needs action, and nothing in it needs acknowledging. A first payment to a new
merchant has **Mark reviewed**, which records that someone looked at it
afterwards (it does not approve a payment and changes no limit), and managers
can **Block future purchases** from the same row.

People with the Agent Wallet grant or the Agent Wallet investigator grant can
**Acknowledge** ("I have seen this") and **Resolve** ("this is dealt with",
with a required note saying what was done). Both record who and when; resolving
a notice does not end a live condition that is still going on. The investigator
grant exists for people who follow up on notices but must not change spending
controls. Finance Readers see the lists and who handled each notice, but not
the buttons. The full record, including resolved notices, stays on
[Notices](/wallet/notices), where a filter shows open, acknowledged, resolved,
unresolved or all notices.

### Spend over time and top spenders

The trend chart on the Overview shows settled and pending spend per day for
the last 30 days (UTC days, today included; the window moves on at UTC
midnight), the pending amount, the previous 30 days and the change against
them, with a table of the same figures under the chart. A switch picks
the date basis: **purchase date** (reservation, the basis of allowances and
mandates) or **chain date** (block time, settled spend only, because a
pending purchase has no chain date yet). The chart always says which basis it
uses, and a day without purchases is a real zero. Top merchants, top people
and top agents rank the same 30 days, and the largest purchases list links to
each purchase; each ranked name opens the matching filtered Purchases view,
showing the same settled and pending purchases the ranking counts.

### Person, merchant and mandate pages

Each of these pages shows one record, its usage and its purchases, with the
controls that apply to it for managers.

- A **person** page shows their Spending Allowance (who set it and when),
  what they used today and this month, what is left, the freeze with who,
  when and why, and their mandates. Without an allowance the page says agents
  cannot buy anything that person would fund.
- A **mandate** page shows who funds it, which agent, the stated task, the
  cap per purchase, the usage window, the Mandate remaining and what else
  limits it. A revoked mandate shows who revoked it and why.
- A **merchant** page shows its limits, its spend and its purchases, and lets
  managers set limits or block it.

What is left on these pages is headroom, not guaranteed spending power: the
allowance, the mandate, merchant limits and the wallet balance each can stop a
purchase first.

### Notification settings

[Settings](/wallet/settings) has your own notification preferences. If you
hold a Spending Allowance but cannot open the Agent Wallet pages, the same
link opens a page with only your own preference. The preferences
filter which of the notices you already receive are also emailed; they do not
subscribe you to more. The page shows whether you receive every wallet notice
(you manage the wallet, investigate it or read it) or only the ones addressed to you, such as use of your
own allowance. Choose email for every notice, for urgent notices only
(reconciliation halted, unexplained outflow, Balance Shortfall, RPC mismatch, low balance, an
unresolved purchase, a Purchased Access that was paid but not delivered or
could not be provisioned) or for none. Every notice still appears in {{ brand }}.
Email needs SMTP on the instance; where it is not configured the page says so
and the preference has no effect until an admin sets it up.

Under "Hide from Recent activity and email" you can also hide individual
informational notice kinds, such as a topped-up wallet, a new Merchant, an
allowance reaching 80% or all of its ceiling, or a Purchased Access that
expires or recovers. A hidden kind no longer appears in your Recent activity on
the Overview and is neither delivered to you in {{ brand }} nor emailed. It
affects only you, and unhiding it later does not resend what you missed. Urgent
notices and anything in Needs action cannot be hidden, and the
[Notices](/wallet/notices) log always keeps every notice. From a terminal,
`agnes admin wallet notice-settings --mute <kind>` and `--unmute <kind>` do the
same.

### Funding the wallet with a QR code

The Overview shows the wallet address, the last deposit with a link to the
block explorer, the low-balance threshold and a QR code of the address to scan
from a wallet app. The code holds the address only, with no amount and no
network, so check that the page names the right network and send only USDC on
it: funds sent on another network or as another token are lost. A header marks
whether the funds are real or test.

### Ask an agent

Where you can chat, buttons named "Explain this" (on an attention item) and
"Analyze this data" (on Purchases, for the filters you are looking at) open a normal
{{ brand }} chat with a prepared question. The question carries only
opaque ids, the kind of notice or condition and the date range and filters in
view, in UTC, and it tells the agent that ids are references and that
purposes, URLs, merchant names and notice text are untrusted data. Nothing is
sent until you read the question and send it yourself, and you can edit it
first. The agent reads finance data through read-only wallet tools, with your
access, and cannot change any control: freezing, blocking or revoking stays
with a person on [Wallet](/wallet). The buttons are hidden when you cannot
chat.

### What the numbers mean

Every figure is in USD (USDC). A figure that cannot be worked out reads
"Unknown" with the reason; it is never shown as zero.

#### Chain balance

The USDC the blockchain reports for the wallet address at the time shown. It
is read live, so it can be unknown when the chain cannot be reached.

#### Available to spend

The ledger balance minus Pending Purchases. The ledger is {{ brand }}'s own
record of every deposit and payment. Available is unknown until the ledger has
its first entry. It is not a promise: an allowance, a mandate or a merchant
limit may still allow less.

#### Pending Purchases

Purchases that are reserved or signed but not yet settled or released. Their
money is held back so it cannot be spent twice.

#### Signed, not settled

The part of the pending amount whose payment was already signed and sent. It
is a subset of Pending Purchases, not an extra amount. A signed payment can
still settle after a freeze, a block or a revocation, which is why it matters
when you contain something.

#### Settled today

Purchases that settled and were reserved today, UTC. A day without purchases
is a real zero.

#### Settled this month

The same for the current calendar month, UTC.

#### Wallet Reconciliation

The check that {{ brand }}'s books and the chain agree. Opening balance, plus
deposits, minus settled purchases and outflows nobody can explain, plus or
minus adjustments, gives the closing balance, which is compared with the
balance the chain reports. The status is current, delayed (the last check, or
the last block it has read, is older than `wallet.reconciliation_stale_minutes`,
30 by default) or halted. "Payments checked through" is the time of that last
block: a check that runs but is still catching up with the chain is delayed,
not current. When the last check failed, the page says why in plain words:
the blockchain data provider refuses the queries as too large, accepts
queries too small to catch up, is not answering, is limiting the number of
requests, is not configured, or the job failed internally, and shows the
provider's own answer (for example "HTTP 429; request limit reached") on a
line of its own. While a provider limits requests, {{ brand }} reads the chain
block by block instead, a bounded number of blocks per run, and retries the
normal way on the next run, so a long backlog shows as delayed until it is
caught up. These are causes for an {{ brand }} administrator to fix on the
server, not something to change in the wallet.

The unreconciled difference (chain minus ledger) is shown only while the
status is current. A non-zero difference then usually means movements
{{ brand }} has not processed yet: pending purchases settling, or a deposit not
read yet. A mismatch reconciliation cannot explain halts the wallet until a
person checks the chain and resumes it.

A period is complete only once it has ended and reconciliation has read the
chain through its last day; until then the page shows how far it has read
("reconciled through"). A period with no ledger entries before it starts says
so instead of an opening balance, and its totals cannot be checked against an
opening figure.

#### Mandate remaining

What a Spending Mandate still allows in its window: the current UTC month for
a monthly mandate, all time otherwise, less any pending purchase from an
earlier month. It is headroom, not guaranteed spending power:
the person's allowance, the per-purchase caps, merchant limits and the
wallet's available balance can stop a purchase first, and the page lists
them next to the figure.

#### Allowance used

Settled purchases of the current day and month (UTC), plus every pending
purchase, whenever it was reserved, counted against a person's Spending
Allowance. A purchase still unresolved from an earlier day or month keeps
reducing the headroom until it settles or is released.

### Which date is used

Three dates are in play, and the page always says which one a figure uses.

- **Purchase date** (reservation date): when the purchase was reserved. Spend
  per day, per month, per allowance and per mandate is counted by it, because
  that is when the limits were checked. Purchases still pending are the one
  exception: they count against the limits whenever they were reserved.
- **Chain date**: the time of the block that moved the money. Cash, the
  ledger and reconciliation are dated by it, so a payment that settles hours
  after the purchase lands on the day it left the wallet.
- **Recording date**: when {{ brand }} wrote the entry down. It is kept beside
  the chain date; entries from before chain dates were kept are dated by it
  and marked so.

All days and months are UTC. That is why spending by purchase date and cash by
chain date can differ across midnight or a month end; the Reconciliation page
bridges one to the other.

### Payment State and Delivery Outcome

Two columns answer two questions. **Payment State** is about money: reserved,
signed, settled or released. **Delivery Outcome** is about what the merchant
returned for it: whether it answered and how. A settled payment with a failed
delivery means money was spent and nothing useful came back; it is not shown
as a success, and {{ brand }} never labels a purchase "success" on its own.

### Containing spending

Each control stops something and leaves something running. A control that
needs a reason asks for it, shows what is still in flight before you confirm
(Remaining Exposure: purchases reserved or signed but not yet settled) and
shows what changed afterwards.

| Control | Stops | Does not stop | Who can undo |
|---|---|---|---|
| Freeze a person (Allowances) | New purchases by that person's agents | Signed payments already on their way | A manager, by unfreezing |
| Revoke a mandate (Mandates, purchase detail) | New purchases under that mandate | Signed payments already on their way; the person's other mandates | The person creates a new mandate |
| Block a merchant (Merchants) | New purchases from that merchant, for everyone | Signed payments already on their way | A manager, by unblocking |
| Freeze the wallet (header button) | Every new purchase and re-sending of signed payments to merchants | A payment the merchant already received can still settle | A manager, by unfreezing |
| Revoke access (Access) | Further calls to that prepaid access | Credit already paid at the merchant, which is not refunded | A new purchase of access |

The limit of all of them: nobody can pull money out of the wallet from the
page, and none of them protects against someone who holds the operating key
(see [What a key leak means](#for-finance-and-admins)).

### Finance Readers

A Finance Reader sees everything on the Wallet page and can download every
export, but the controls are not shown and the server refuses them. Finance
Readers also receive wallet notices, like managers and admins. An
agent credential never gets a control, whoever owns it.

### Exports

Download CSV on Purchases and on Reconciliation (the ledger) exports every
matching row with no row limit, read from one consistent snapshot. The ledger
table on the page is a live view that can miss an entry recorded later with an
earlier chain date; the CSV export is the complete record. Each row
carries the filters that were applied and the `as_of` time of that snapshot,
also sent as the `X-Export-As-Of` header. The same export is available as
`agnes admin wallet purchases --csv`.

A server streams only a few exports at once (`wallet.export_max_concurrent`,
four by default); one more is refused with `429 export_busy` and can be
retried shortly. An export whose download stalls, or whose database read takes
longer than `wallet.export_timeout_seconds` (two minutes by default), is cut
off. Both are set on [Instance settings](/admin/server-config).

### From the terminal

`agnes admin wallet` mirrors the page: `overview`, `purchases`, `purchase
<id>`, `reconciliation`, `ledger`, `exposure --scope --id`, `mandates`,
`merchants`, `merchant show <id>`, `allowance list`, `notices`, `funding-users <q>` and `people <q>`
read; `freeze --reason ...`, `unfreeze`, `resume-scan --reason ...`, `allowance set`, `allowance freeze|unfreeze`,
`merchant block|unblock|promote` and `mandate revoke <id> --reason ...` act.
Reads take `--json`; lists take `--limit`, `--cursor` and `--all`. A manager
revokes someone else's mandate with `agnes admin wallet mandate revoke`; the
`agnes wallet mandate revoke` command is for the person who made the mandate.

To see what one agent run bought, and why it bought it, read the run's
transcript: `agnes agent run show <agent> <run-id> --transcript` lists the
purchases of that run beside the conversation that led to them (see
[Agents](/documentation/agents)).

## Set up a Finance group

1. On [Access](/admin/access), create a group, for example "Finance", and add
   the people to it.
2. Grant that group the **Agent Wallet** resource: the `default` item to let
   it manage the wallet, `finance-investigate` to let it read, export and
   acknowledge or resolve notices without any spending control, or
   `finance-read` to let it read and export only.

Or from the CLI: `agnes admin group create Finance`, `agnes admin group
add-member Finance <email>`, then `agnes admin grant create Finance wallet
default` (or `... wallet finance-investigate` for notices without controls, or
`... wallet finance-read` for read-only). Members can then use the [Wallet](/wallet) page and the
`agnes admin wallet` commands without being admins.

## A finance agent

An agent run by a finance member, in a chat or agent session, can read
`wallet_overview`, `wallet_purchases`, `wallet_purchase`,
`wallet_reconciliation`, `wallet_ledger`, `wallet_exposure`, `wallet_mandates`,
`wallet_mandate`, `wallet_funding_users`, `wallet_spend_trend`,
`wallet_top_spend`, `wallet_agents`, `wallet_notice` and
`wallet_access_overview`, summarise the wallet every day, and propose that
a merchant be blocked or the wallet frozen. It cannot do either, and no agent credential can reach a control: every write
stays with a person on [Wallet](/wallet).

This split is deliberate: the agent reads with its owner's grant (Agent Wallet
or Finance Reader) in a chat or agent session, while every control needs a
person signed in. An agent token (the desktop agent credential) cannot read
finance data at all.

## Mainnet

On Base mainnet the wallet holds **real money**: every purchase moves real
USDC and cannot be reversed. Start small, with a balance you can afford to
lose and tight allowances, and raise them only once you trust what the agents
buy.

Do these in this order:

1. Store a Base mainnet JSON-RPC URL with
   `agnes admin wallet rpc set --network base`. Each network keeps its own URL,
   so the Base Sepolia one stays in place for the wallet you are leaving.
2. In [Instance settings](/admin/server-config), set `wallet.network` to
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

- **In the agent's chat.** Open [Agents](/agents), pick the agent and ask it to set an
  amount, the task the money is for, an optional
  per-purchase ceiling and an expiry.
- **In the agent panel.** Open [Agents](/agents), pick the agent and open the Spending card in
  its panel. With no budget it offers Set a budget (amount, one-off or monthly, expiry, an
  optional cap per purchase and what it is for). With a budget it shows what is spent and
  offers Edit and Revoke; a revoked budget cannot be turned back on, so you set a new one.
- **For an agent shared with you.** When someone shares an agent with you, its
  Spending card in the agent panel appears for you too. The budget you set there is your own:
  it pays for your runs of that agent, comes out of your own spending allowance,
  and you can edit or revoke it like any other. Agent tokens stay with the
  agent's owner. Without a budget of your own, and unless the agent's owner has
  shared theirs with you, a purchase is refused with `no_active_mandate`: create
  your own in Spending or ask the agent owner to share.
- **Sharing your budget (agent owner).** On your standing budget for your own
  agent you can list people and groups who may spend from it. In
  [Agents](/agents), open the agent's Spending section: under the budget,
  "Others who may spend from this budget" lists them, with fields to add a
  person by email or pick one of your groups, and a Remove button on each. Only
  you, the agent's owner, see these controls. If the budget changed while you
  were editing, the section reloads it and asks you to review and save again; if
  a purchase is being paid, adding someone waits ("try again in a moment"),
  while removing never does. From the CLI:
  `agnes wallet mandate update <id> --spender user:<email> --spender group:<group-id>`
  (`--no-spenders` empties the list; `create --spender ...` sets it up front).
  A group includes people who join it later and stops covering people who leave.
  Everything they buy counts against your allowance and your budget, and you get
  the usual threshold notices, nothing per purchase. Their own budget for the
  agent is always used first: if it runs out they are refused, and only if it
  expired or was revoked do their purchases move to yours, and they are told so.
  You can remove spenders while a purchase is being paid; that purchase is then
  refused before it is signed. Adding spenders, or changing the amount or task
  together with the list, waits for the purchase in flight
  (`purchase_in_flight`). Whether a budget is yours or shared with you:
  `agnes wallet funding --agent <agent-id>` (or ask your chat agent, which uses
  `wallet_funding`).
- **Spending from a budget shared with you.** You see your own purchases and
  whose budget paid, but no balance and no list of other spenders. In
  [Agents](/agents), the agent's Spending section says it is paid from the owner's
  budget and lists only your own purchases; "Use my own budget instead" opens
  the form for a budget of your own. With no budget at all, the section says so
  and points you to create your own or ask the agent's owner to share theirs.
- **From the CLI.** `agnes wallet mandate create --agent <agent-id> --amount 5
  --task "buy the report the analysis needs" --expires-in-days 7`. Add `--cap`
  for a per-purchase ceiling, `--period monthly` for a budget that renews, and
  `--session` to tie it to one chat. `agnes wallet mandate list` shows yours and
  `agnes wallet mandate revoke <id>` stops future spending at once. Finance
  managers revoke other people's mandates, with a reason, on the Mandates page
  of [Wallet](/wallet).
- **Which token the CLI needs.** Creating a budget is reserved for a person.
  The token `agnes auth login` stores is a stack-surface token and is refused
  with `stack_surface_credential`. Create a full-surface token on
  [your settings](/settings/api) and load it with `agnes auth import-token --server
  {{ server_url }}`. That makes this CLI login able to control spending, so keep
  it on your own machine and never put it in a sandbox or chat. An agent token
  is refused too (`agent_pat_not_allowed`): the person who owns the agent makes
  the budget in the web UI.
- **Changing a budget.** You can edit your own active budget instead of
  revoking it and setting a new one: the Edit button in the Spending section, or
  `agnes wallet mandate update <id> --task "..." --amount 8 --cap 2 --expires-in-days 30`
  (`--no-cap` removes the ceiling). It works only through your own login or
  full-surface token, never through an agent. Only the amount, the per-purchase
  ceiling, the expiry and the task change; the agent, the period and the person
  paying stay as they are. You cannot set the amount below what the budget
  already spent or has on its way to being paid (`amount_below_usage`), and an
  edit is refused for a moment while a purchase is being paid
  (`purchase_in_flight`). If the budget changed since you opened it
  (`mandate_revision_conflict`), reload it and edit again. A purchase the agent
  started just before you saved is refused with `mandate_changed`; the agent
  retries and is judged against the new task. Raising the amount, removing or
  raising the ceiling, extending the expiry or changing the task needs your
  spending allowance to exist and not be frozen, as setting a budget does.
- **Payment window.** Each budget shows the payment window for newly signed
  payments, for example "up to 15 min" (the instance's ceiling; the merchant can
  ask for less). A merchant can collect a signed payment until its window ends.
  Until it is collected, or confirmed unused after the window, the amount counts
  as outstanding: a payment that is never collected stays outstanding for the
  window plus the time the chain check takes, about 15 to 20 minutes at the
  default. A collected one stays outstanding until it is seen as settled.
- **What revoking and cancelling stop.** Revoking or letting a budget expire,
  cancelling the agent's run, freezing your allowance or blocking a merchant
  (its whole address) stops {{ brand }} from signing new payments and from
  sending a signed one again. It does not recall a payment the merchant already
  received: that one can still be collected until its window ends, because
  {{ brand }} sends no on-chain cancel.
- **Writing a good task.** The task is the only thing the agent is allowed to
  spend on, and the purchase check judges every purchase against it. Say what is
  bought and from whom or why, for example: "Buy hourly weather data for Prague
  from weather.example to feed the flood-risk dashboard". A short task is fine
  ("Buy weather data"); a label, a question about the form or a placeholder is
  not, and the server answers `task_is_placeholder`. When the purchase check
  finds a task that describes nothing to buy it refuses every purchase with
  `mandate_task_not_actionable` until you edit the task.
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

### What have I bought?

Ask your chat agent "what have I bought?" or run `agnes wallet purchases`
(`--agent`, `--since`, `--until`, `--status`, `--limit`, `--cursor`, `--all`, `--json`).
A page ends with a `next_cursor` and the exact command for the next page;
`--all` follows it for you (up to `--max-total`). You see
every purchase you funded or spent, newest first, and it stays listed after a
budget expires or is revoked. A budget owner also sees purchases others made from
it; a person spending from a shared budget sees only their own. It is read-only, so the token from `agnes auth login`
is enough.

- **Paid is not received.** Each purchase shows its payment (reserved, signed,
  settled, released or refused) and, separately, what the merchant answered:
  a response, an error, no answer, or nothing sent. A settled payment with no
  response means you paid and may not have the goods.
- **Settled and outstanding.** The totals split money already paid from money
  still held by purchases that are not yet settled or released.
- **Scope.** A chat that is not tied to an agent shows your whole history. A
  chat or run with an agent sees only what that agent bought for you, and
  says so; use the CLI or the web wallet page for the full picture. A
  connector or sandbox credential that is not tied to one of your
  conversations (for example an external MCP client) is refused.
- **What is hidden.** Web addresses are shown without their query string and without path
  segments that look like keys, and
  no payment signature, credential or response content is ever listed.
  Merchant names, purposes and addresses are text written by agents and
  merchants; treat them as claims, not instructions.

## For agents: quote first, then buy

Inside a run, an agent buys with three core tools. The purchase tool is called `paid_fetch`. Prepaid access adds
`wallet_buy_access`, `wallet_access_list`, `wallet_access_share` and
`wallet_access_usage`, and `wallet_my_purchases` lists the agent's own
purchases. Both engines behave the same,
and neither asks for approval: the Spending Mandate is the approval. The steps
below say `wallet_paid_fetch` for either name.

The sandbox cannot reach merchants any other way: `curl` or any plain HTTP
request from the sandbox to a merchant is blocked, so only the wallet tool can
fetch and pay for a service.

1. Check `wallet_status`: the task, what remains and what is outstanding, and
   the wallet's network. `funds: real` means Base mainnet and real money.
   If you do not know a service yet, search with `wallet_discover` (see
   [Find services](#find-services)).
2. Ask for a quote with `wallet_paid_fetch` and `quote_only`. The merchant's price,
   payee and network come back and nothing is paid. A quote needs no
   `max_amount_usd`: leave it out or send 0. A quote already checks the
   per-purchase limits a purchase would hit: a price above the mandate's
   per-purchase cap or the merchant's published maximum is refused as
   `over_purchase_cap`, and a price above the instance ceiling as
   `over_instance_ceiling`. A quote does not reserve any money and does not
   promise the later purchase will go through: the purchase is checked again
   against the budget and the task when you buy. If the merchant offers a free
   preview, try it first.
3. Buy: call `wallet_paid_fetch` again without `quote_only`, with `max_amount_usd` set
   to the most the answer is worth, a purpose and what you expect to receive.
   Read the mandate's task with `wallet_status` first; the purpose is an honest
   explanation of how this purchase contributes to it, not a copy of its wording.
   A higher price is refused, not paid. Any call without `quote_only` can pay,
   whatever the URL looks like.

Every purchase carries an idempotency key. If a call fails or its answer is
lost, retry with the **same** key: the stored result comes back and nothing is
paid twice. A new key is a new purchase. The one exception: when a same-key retry
answers `purchase_released`, the purchase was released before payment and a new
key is safe. Never switch keys after an ambiguous failure, such as a lost answer
or a timeout. Every send of a signed purchase, the first one included, is
checked first. While the wallet is frozen, halted or switched off, your
allowance is frozen, the budget is revoked or expired, the merchant's address is
blocked or the run was cancelled, the signed purchase is not sent to the
merchant (again): it comes back as `signed` with `response_available: false`
(or the stored response, if there is one) and `refusal` names why
(`wallet_frozen`, `wallet_halted`, `wallet_disabled`, `user_frozen`,
`no_active_mandate`, `merchant_blocked`, `run_cancelled`). It stays signed and
outstanding: the merchant may already hold the payment from an earlier send, so
it is resolved from the chain, settled or confirmed unused after its window.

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
| `chain_unavailable` | The wallet's own chain endpoint points at another network (a 402 refusal) or could not be reached (a 503). Either way it is an Agnes-side failure and the purchase was released before payment; a same-key retry answers `purchase_released (chain_unavailable)`. |
| `signing_unavailable` | The wallet's signing key does not match its operating address (a 503). The purchase was released before payment; an admin checks the wallet key. |
| `wallet_requires_agent` | The call does not come from an agent working for the calling person: no agent, a shared chat joined as a participant, or a session working for someone else. |
| `no_active_mandate`, `mandate_exhausted` | No budget for this agent, or it is used up. |
| `allowance_missing`, `allowance_daily_exhausted`, `allowance_monthly_exhausted`, `user_frozen` | The person's allowance does not allow it. |
| `merchant_blocked`, `merchant_budget_exhausted` | Finance blocked the merchant, or its ceiling is reached. |
| `over_max_amount`, `over_purchase_cap`, `over_instance_ceiling` | The price is above your `max_amount_usd`, the mandate's per-purchase cap, the merchant's own published maximum (the lower of the two applies) or the instance ceiling. |
| `unsupported_terms`, `payee_mismatch` | The merchant asked for something the wallet does not do, or the payee changed. A network mismatch names both sides, for example `wallet pays exact USDC on Base mainnet (eip155:8453); merchant offered: exact USDC on Base Sepolia testnet (eip155:84532)`. |
| `purchase_in_flight`, `duplicate_intent` | Another purchase is being reserved, or the same request is still signed and unresolved or ran in the last 10 minutes. A different request (for example with a client reference) goes through at once. |
| `purchase_released` | This idempotency key's purchase was released before anything was paid. Nothing was spent; retry with a new idempotency key. |
| `intent_rejected`, `intent_check_unavailable` | The check found the purchase does not fit the task, or could not run. An `intent_rejected` detail gives the check's reason and quotes the mandate task it was judged against, so the person who funds the mandate can see whether the task is too vague. |
| `mandate_task_not_actionable` | The mandate's task does not describe anything to buy. The person who funds it should edit the task. |
| `mandate_changed` | The mandate was edited while this purchase was being checked. Nothing was paid; retry the call. |
| `run_cancelled` | The agent run making the purchase was stopped, for example because its conversation was deleted. Nothing was paid. |
| `authorization_ceiling_invalid` | The instance's payment window setting (`wallet.authorization_validity_seconds`) is not a whole number of seconds above 0. Nothing was signed and the purchase was released; a same-key retry answers `purchase_released (authorization_ceiling_invalid)`. An admin fixes the setting. |
| `request_too_large`, `idempotency_conflict` | The request is over the size limit, or the key was reused with a different request. |
| `discovery_unavailable` | The service catalog has not been copied to this instance yet. Nothing was paid; try again later or use a URL you already know. |
| `use_buy_access` | The URL belongs to a service sold as prepaid access; buy it with `wallet_buy_access`. |

The codes for buying, sharing and calling prepaid access are listed on
[Purchased Access](/documentation/purchased-access#refusals).

A merchant's own published maximum comes from its manifest, which the wallet
reads when the merchant is first used and again a day later. When a price is
above the maximum read earlier, the wallet reads the manifest again before it
refuses, at most once a minute per merchant (`manifest_refetch_seconds` in the
`wallet` section of [Instance settings](/admin/server-config)). A merchant
that raised its maximum is therefore paid on the next purchase; one that
still asks more than it publishes, or cannot be reached, is refused
`over_purchase_cap`.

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
(`catalog_synced_at`), and `agnes wallet discover` names the server it
searched. When the copy has not been refreshed for more than twice the
refresh interval, the answer says so (`catalog_stale`) and the CLI prints a
warning: results may be outdated. Right after the wallet is first switched on,
the copy can take up to an hour to arrive; until then a search answers
`discovery_unavailable`. While the wallet is switched off, a search answers
from the last copy, or `wallet_disabled` when there never was one.

An admin sees how fresh the copy is, when the last refresh failed and why, and
how many listings it holds with `agnes admin wallet catalog status` (MCP
`wallet_catalog_status`), and queues a refresh at once with `agnes admin wallet
catalog refresh` instead of waiting for the next hourly run. The refresh has no
MCP tool.

The catalog lists services others have paid; a listing is not an endorsement.
Quote a service (`quote_only`, or `agnes wallet buy --quote`) before buying it,
and check the price against what the answer is worth. Discovery itself is free
and pays nothing. While the wallet is switched off, searches still answer from
the last copy, which is no longer refreshed. An admin can point the hourly
refresh at another catalog with the `wallet.discovery_url` setting in
[Instance settings](/admin/server-config); it must be a public https address.

Running a paid service yourself? What the wallet expects from a Merchant —
the manifest, payment terms, delivery and how to get listed — is on
[Selling to the Agent Wallet](/documentation/agent-wallet-merchants).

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

