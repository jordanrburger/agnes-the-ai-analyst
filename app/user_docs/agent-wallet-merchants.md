---
title: Selling to the Agent Wallet
summary: What an x402 service has to do so a {{ brand }} agent can find it, pay it and use the answer. For Merchants. Experimental.
section: Building with {{ brand }}
order: 42
requires: wallet
---

## Who this is for

You run, or are building, a paid HTTP service that charges per request with
x402 (HTTP `402 Payment Required`), and you want {{ brand }} agents to buy from
it through the [Agent Wallet](/documentation/agent-wallet). Once an agent has
paid you, {{ brand }} calls your service a **Merchant**, identified by its
origin, payee address and network.

This page describes what this {{ brand }} build expects from a Merchant. It
is not the x402 specification; it lists where the Agent Wallet is stricter or
narrower than the protocol allows.

## How a purchase reaches you

An agent never calls you directly: its sandbox cannot reach your service, so
every request comes from the {{ brand }} server, through the Agent Wallet, in
this order:

1. **An unpaid request.** The wallet sends the agent's request as it is,
   without any payment. Anything other than `402` goes back to the agent
   unpaid, so free endpoints (a price list, an order status, a preview) work
   without a payment.
2. **Your terms.** On `402` the wallet reads your payment terms and picks one
   it can pay (see [Payment terms](#payment-terms)). A price above the most the
   agent said it would pay is refused.
3. **Your manifest.** The wallet looks up your Merchant record and, when it
   needs one, reads your manifest (see [The Merchant manifest](#the-merchant-manifest)).
   A quote (`quote_only`) stops after the per-purchase caps: it returns your
   price, payee and network, refuses a price above your published maximum or
   the mandate's per-purchase cap exactly as a purchase would, and pays
   nothing.
4. **The intent check.** A language model compares the purchase with the task
   the agent's Spending Mandate was given (see [The intent check](#the-intent-check)).
5. **Limits.** The amount is held against the agent's Spending Mandate, its
   person's Spending Allowance, your published maximum and the instance's
   per-purchase ceiling. The strictest one wins.
6. **The paid request.** The wallet signs one payment authorization and
   repeats the same request with it (see [Delivery](#delivery)).
7. **Settlement.** The purchase becomes settled only when the transfer appears
   on chain. If the authorization expires unused, the hold is released and the
   buyer pays nothing.

Requests go only to public `https` addresses; private and internal addresses
are refused. Redirects are not followed: a `3xx` goes back to the agent as
your answer, so serve the paid resource at the URL you advertise.

## The Merchant manifest

The manifest is a small JSON document at your origin (scheme, host and port
of the URL being bought, without the path) that names your service and pins
your payee and your price ceiling.

### Where it is read

The wallet tries `/.well-known/x402` first, then `/agent.json`, and uses the
first one that answers `200` with a JSON object. Each read:

- is a `GET` with `Accept: application/json`, from a public address, over
  `https`, with no redirects followed;
- gives up after 5 seconds;
- ignores a document larger than 256 KB.

`/.well-known/agent-card.json` and other discovery documents are not read.

### Fields

| Field | Used for |
|---|---|
| `service` | Your name. It is shown to finance and admins as the Merchant's name and given to the intent check. |
| `operator` | Who runs the service. Recorded with the Merchant; no decision depends on it. |
| `payment.payTo` | The only payee the wallet will pay at this origin. `pay_to` is accepted too. |
| `payment.network` | The network `payTo` belongs to: `eip155:8453` or `base` for Base mainnet, `eip155:84532` or `base-sepolia` for Base Sepolia. If it names a network other than the wallet's, `payTo` is not used as a pin. |
| `payment.max_per_call_usd` | Your published maximum for one request, in USD, as a decimal string or number with at most six decimal places. |

Every field is optional. A manifest without `payment.max_per_call_usd` can
instead list `tools`, an object whose entries have a `price_usd`; the highest
of those prices is then your published maximum. Values that are not valid
amounts are ignored.

### Payee pinning

When your manifest names a `payTo` for the wallet's network, every `402` from
that origin must ask to be paid to that same address (compared without regard
to letter case). A `402` with another payee is refused with `payee_mismatch`,
before anything is signed. Changing your payee address therefore means
changing the manifest first, and a new payee address at the same origin counts
as a new Merchant, which finance sees as new.

### Published maximum

Your published maximum is a hard cap on one purchase: a price above it is
refused with `over_purchase_cap`, even when the agent's mandate would allow
more. If the agent's mandate has its own per-purchase cap, the lower of the
two applies. Publish a maximum that covers your most expensive request, not
your typical one.

### When the manifest is read again

The wallet keeps a copy of your manifest with your Merchant record and reads
it again when the copy is more than a day old, at the next quote or purchase
after that. It also reads it again, once, when a `402` asks for more than the
maximum in the copy it holds, before it refuses. So raising
`max_per_call_usd` usually unblocks a higher price within the early-read
interval (a minute by default), not a day
later: if the wallet already read your manifest early within the last
interval, the next attempt is still refused, and one after the interval
passes picks the new value up. Details of that early read:

- It happens at most once per interval per Merchant (a minute by default). The interval is
  `wallet.manifest_refetch_seconds` in [Instance settings](/admin/server-config)
  (default 60; 0 turns the early read off, and then only the daily read
  applies).
- A manifest read this way that names a different payee than the `402` is
  refused with `payee_mismatch`, and nothing from it is stored.
- A manifest that no longer states a maximum does not remove the one the
  wallet already holds; the stored maximum stays.
- If the read fails or is skipped because one just happened, the price is
  checked against the copy already held.

Still plan changes with care:

- Never lower `max_per_call_usd` below a price you will charge.
- Publish the higher maximum before you raise a price, so the early read
  finds it.

If neither path answers on the first purchase from your origin, the wallet
records that you have no manifest and does not look again for a day: no payee
pin and no published maximum apply in the meantime. If a later read fails, the
copy it already has stays in use.

### Minimal manifest

```json
{
  "service": "Example Weather Reports",
  "operator": "Example Ltd.",
  "payment": {
    "payTo": "0x0000000000000000000000000000000000000001",
    "network": "eip155:8453",
    "max_per_call_usd": "0.50"
  }
}
```

## Payment terms

The wallet pays one way only:

| | Accepted |
|---|---|
| x402 version | 2 (terms in the `PAYMENT-REQUIRED` response header, base64-encoded JSON; the wallet answers with `PAYMENT-SIGNATURE`) or 1 (terms as JSON in the `402` body; the wallet answers with `X-PAYMENT`) |
| Scheme | `exact` (an EIP-3009 `transferWithAuthorization`) |
| Asset | USDC on the network, by its contract address |
| Network | The one network this {{ brand }} instance's wallet is on: Base Sepolia (`eip155:84532`, test funds) or Base mainnet (`eip155:8453`, real funds) |
| Amount | `amount` (version 2) or `maxAmountRequired` (version 1): a positive whole number of USDC base units (six decimals, so `"10000"` is 0.01 USD), written as a plain integer string |

Your `accepts` list may offer several options; the wallet takes the first
`exact` USDC option on its own network and ignores the rest. Different
{{ brand }} instances can be on different networks, so offer both networks if
you want to be bought by both test and production instances. If no option
fits, the purchase is refused with `unsupported_terms`, and the refusal names
what you offered next to what the wallet pays.

Keep the terms compact: a `PAYMENT-REQUIRED` header over 16 KB is refused,
and so is a payment header that would grow over 16 KB, because the wallet
copies the option it accepted into it.

### Authorization window

The wallet signs one authorization per purchase, valid from 5 seconds before
signing for `min(maxTimeoutSeconds, ceiling)`:

- your `maxTimeoutSeconds`, or 60 seconds if your option does not set one, up to
- the instance's ceiling, `wallet.authorization_validity_seconds` (900 seconds,
  15 minutes, unless an admin changed it).

Set `maxTimeoutSeconds` to the time your settle-after-work needs; the wallet
honours it up to the ceiling. A ceiling change applies to authorizations signed
after it; earlier ones keep their window. Your facilitator must settle the
transfer inside the window; an authorization settled later is rejected on
chain, the purchase is released and the buyer pays nothing.

The window is not the time you have to answer. The wallet still waits at most
30 seconds for your answer to each request (see [Timeout](#timeout)), so a
longer window helps only a merchant that answers early and settles later (see
[Work that takes longer](#work-that-takes-longer)).

### What the wallet sends

In version 2 the `PAYMENT-SIGNATURE` document carries `x402Version`, your
`resource` as you sent it, `accepted` (the option the wallet chose, copied
from your `accepts` list) and `payload` (the authorization and its
signature). Other top-level members of your `402`, such as `extensions`, are
not copied into it.

### Example accepted 402

A version 2 `402`, decoded from the `PAYMENT-REQUIRED` header, that a wallet
on Base Sepolia pays:

```json
{
  "x402Version": 2,
  "resource": {
    "url": "https://api.example.com/v1/forecast",
    "description": "Seven-day weather forecast for one city, as JSON",
    "mimeType": "application/json"
  },
  "accepts": [
    {
      "scheme": "exact",
      "network": "eip155:84532",
      "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
      "amount": "10000",
      "payTo": "0x0000000000000000000000000000000000000001",
      "maxTimeoutSeconds": 120,
      "extra": {"name": "USDC", "version": "2"}
    }
  ]
}
```

## Request handling

### Headers you will not receive

The wallet drops these headers from the agent's request before it reaches
you, without telling the agent: `Authorization`, `Cookie`, `Host`,
`Content-Length`, `Transfer-Encoding`, `Connection`, `PAYMENT-SIGNATURE`,
`X-PAYMENT`, `PAYMENT-RESPONSE` and `X-PAYMENT-RESPONSE`. The wallet sets its
own payment header. If buyers have to present a token of yours (an order
token, an API key you issued), accept it in a header of your own, such as
`X-Order-Token`, or in the body.

### Request size

A request body over 1 MB is refused with `request_too_large` before anything
is sent.

### Identical requests

Within one Spending Mandate, a second request identical to an earlier one is
refused with `duplicate_intent` while the earlier one:

- is still signed, whatever its age: until the wallet sees it settled on
  chain, or confirms it unused after its window, the authorization you hold
  could still be collected, so a second one could charge the buyer twice;
- or was reserved or settled in the last 10 minutes (an admin can change this
  with `wallet.duplicate_window_seconds`).

Identical means the same method, URL, headers and body. If you expect a buyer
to pay twice for the same thing — a second order, a payment after an expired
one — let the request differ, for example with a client reference in the body;
a different request goes through at once. An identical repeat after an expired
authorization waits until the wallet has confirmed the first one unused: its
window plus the time the chain check takes. A retry of the **same** purchase
by the agent, with its idempotency key, is not a new purchase and is not
refused.

### Timeout

The wallet waits at most 30 seconds for each step of a request (connecting,
sending, waiting for the answer); an admin can change this with
`wallet.request_timeout_seconds`. This limit does not depend on the
authorization window: a longer window never lets you answer later. If you need
longer than 30 seconds to produce the answer, answer early and let the buyer
fetch the result later (see [Work that takes longer](#work-that-takes-longer)). If the unpaid first
request fails this way, the agent gets `merchant_unreachable` and nothing is
paid.

### Response size the agent can read

The wallet keeps up to 10 MB of your answer and flags anything longer as
truncated. The agent's own tool shows it at most the first 200 KB of text,
and coding agents often refuse a single tool result well below that, so an
agent may have to work around a large answer or give up on it. Keep the
answers an agent has to read — price lists, quotes, order confirmations,
status — compact, ideally a few tens of kilobytes of JSON, and offer bulk
content as a separate download the answer links to.

## Delivery

After signing, the wallet sends the paid request and stops at your first
answer that is not a `402`, a `5xx` or a network error. On those three it sends
the **same** request with the **same** authorization again, up to three sends
per attempt and only while the authorization is valid. When the buying agent
retries with the same idempotency key, the wallet starts another attempt with
that same authorization, so you can receive it more than three times before it
expires. Treat a repeated authorization (the same nonce) as the same order,
never as a second one.

- **Any `2xx` is delivery.** `200`, `201` and `202 Accepted` all count as the
  delivered result, and its body is what the agent receives. The wallet does
  not poll a status URL, does not follow up and never signs a second
  authorization for the same purchase.
- **Any other answer** (`3xx`, a `4xx` other than `402`) ends the purchase
  without delivery. If the authorization was not settled, the purchase is
  released when it expires and the buyer pays nothing.
- **Settlement is read from the chain.** A `PAYMENT-RESPONSE` (or
  `X-PAYMENT-RESPONSE`) header you send is recorded, but a purchase becomes
  settled only once the transfer appears on chain.

### Work that takes longer

Synchronous work longer than the request timeout (30 seconds) does not work
with the wallet, whatever the authorization window: the wallet stops waiting
and the agent gets no answer. For anything longer, use **receipt then
retrieval**:

1. Answer the paid request quickly with a `2xx` (`202` is fine), an order id
   and a status URL. That answer is the delivered result.
2. Do the work.
3. Settle within the authorization window, before it ends. Set
   `maxTimeoutSeconds` to cover the work; the wallet honours it up to the
   instance's ceiling (15 minutes by default).
4. Serve the status and the result at the status URL without a `402`. The
   agent fetches it with the same wallet tool and pays nothing for it.

If the work can outlast the window, settle when you accept the order instead,
and decide yourself how you refund or credit an order you then cannot
deliver.

A second payment is a new purchase. If an order needs another payment (for
example after an expired authorization), it is a new Wallet Purchase: checked
against the mandate and the intent check again, and refused as
`duplicate_intent` while an identical first one is still unresolved (see
[Identical requests](#identical-requests)). The agent has to notice it on its
own, so say so plainly in the answer.

## The intent check

Before signing, a language model judges whether the purchase fits the task the
agent's Spending Mandate names. It sees the task, the agent's stated purpose
and expected deliverable, your `service` name, your origin, the URL being
paid for and the price. It does not see your `402` description, the catalog
listing or your answer. Everything except the task is treated as an untrusted
claim, so text in your name or URL that tries to instruct the model does not
help and can make a refusal more likely.

What helps is plain wording: a `service` name and URL paths that say what you
sell ("weather forecasts", `/v1/forecast`) rather than a brand name alone or an
opaque path. A purchase is refused with `intent_rejected` when the model
cannot tell that what is bought is the kind of thing the task authorizes.

The check fails closed: when it cannot run, the purchase is refused with
`intent_check_unavailable` and nothing is paid. An admin can switch the check
off for an instance (`wallet.intent_check_enabled`).

## Being found

Agents search for services with `wallet_discover` (`agnes wallet discover`
from a terminal). It searches only {{ brand }}'s own copy of one public
catalog, the x402 Catalog, and nothing else: not your manifest, not agent
cards, not your website.

### Which catalog

By default the catalog is the Coinbase Developer Platform (CDP) x402 Bazaar
discovery listing. An admin can point an instance at another catalog with
`wallet.discovery_url`. Each instance keeps its own copy and refreshes it
every hour while its wallet is switched on, so a new listing appears on an
instance after its next successful refresh, and an instance whose refresh
fails keeps answering from its previous copy.

### Getting listed

{{ brand }} does not list services itself; a service is in the copy when it
is in the catalog. How the Bazaar adds a service is Coinbase's process and is
documented by Coinbase: services appear there after a payment settled through
the CDP facilitator for a resource that publishes Bazaar discovery metadata.
A payment settled through another facilitator does not list you in the
Bazaar. A facilitator can also refuse amounts below its own minimum, and a
listing can depend on your resource answering a probe with `402`; check the
facilitator's own documentation. Because the wallet does not copy your `402`'s
`extensions` into its payment, do not rely on a purchase made by
{{ brand }} to carry discovery metadata to the facilitator.

### What is kept from a listing

A listing is kept only if its resource URL is `https` and it offers an
`exact` USDC option on Base or Base Sepolia with a positive amount and a
payee. For each network the cheapest such option is kept. The description is
kept up to 4,000 characters; the HTTP method is read from the Bazaar metadata
(`extensions.bazaar.info.input.method`) and defaults to `GET`.

### How searches match and rank

- Only listings on the searching wallet's network are returned.
- Every word of the query must appear, as part of a word and regardless of
  letter case, in the description or in the resource URL. A query has at most
  10 words.
- Results are sorted by price, cheapest first, then by the listing's last
  update, newest first.
- An agent gets 20 results unless it asks for more (at most 100) and can set a
  price ceiling.

So put the words a buyer would search for in your description and URL, and
remember that a cheaper listing that matches the same words comes first.

## Troubleshooting

Codes an agent reports back when a purchase from you fails, and what to check
on your side.

| Code or symptom | What to check |
|---|---|
| `unsupported_terms` | Your `402` carries no readable terms (no `PAYMENT-REQUIRED` header and no JSON body with `accepts`), an `x402Version` that does not match where the terms are, no `exact` USDC option on the wallet's network, an amount that is not a plain positive integer string, or a terms header over 16 KB. The detail names what you offered. |
| `payee_mismatch` | The `payTo` in your `402` differs from `payment.payTo` in your manifest, including a manifest the wallet read again after your price exceeded the maximum it held. Change the manifest before you change the payee. |
| `over_purchase_cap` | Your price is above your published maximum or the mandate's per-purchase cap. Unless it already did so within the early-read interval (`wallet.manifest_refetch_seconds`, a minute by default), the wallet reads your manifest again once before refusing, so check that `max_per_call_usd` (or the highest `tools.*.price_usd`) covers the price and that the manifest is reachable. A quote returns this refusal too. |
| `over_max_amount` | Your price is above the most the agent said it would pay. Check that the price did not rise between the quote and the purchase. |
| `over_instance_ceiling` | Your price is above the instance's limit for one purchase (`wallet.max_purchase_usd`, 5 USD unless an admin changed it). |
| `merchant_blocked`, `merchant_budget_exhausted` | Finance on that instance blocked you, or the ceiling it set for you is reached. Only they can change it. |
| `intent_rejected`, `intent_check_unavailable`, `mandate_task_not_actionable` | The purchase did not fit the agent's task, the check could not run, or the task authorizes nothing. Make your `service` name and URL say what you sell; the rest is on the buyer's side. |
| `duplicate_intent` | The same request is still signed and unresolved, or was paid in the last 10 minutes, under the same mandate. Accept something that makes a deliberate repeat differ. |
| `request_too_large` | The agent's request body is over 1 MB. |
| `merchant_unreachable` | The unpaid first request did not get an answer: DNS, TLS, a private address, a refused connection or the 30-second timeout. |
| Paid but not delivered | Your paid answer was not `2xx`: a `3xx`, a `4xx`, a `402` again, a `5xx` or a timeout on every send. |
| Your facilitator reports the authorization expired | You settled after the window: your `maxTimeoutSeconds` (60 seconds if unset), up to the instance's ceiling (900 seconds by default). See [Work that takes longer](#work-that-takes-longer). |
| Not found by `wallet_discover` | You are not in the catalog yet, the instance's hourly copy has not picked you up, your listing has no `exact` USDC option on that instance's network, or a query word is in neither your description nor your URL. |
| Buyer's token never arrives | It was sent in `Authorization` or `Cookie`, which the wallet drops. Accept it in a header of your own or in the body. |

The buyer's side of these codes is on [Agent Wallet](/documentation/agent-wallet#for-agents-quote-first-then-buy).
