---
status: proposed
---

# Wallet ledger: purchases are the reservations, and only the chain decides a payment

Amounts are integers in USDC atomic units (6 decimals). A **Purchase** row is
both the evidence record and the budget reservation: every limit is checked
as `settled + outstanding + this <= limit`, where outstanding means
purchases in `reserved` or `signed`. The check and the insert
run in one short transaction that locks, in fixed order, the wallet row,
the funding user's allowance row, the mandate row and the merchant row.
Every other writer to those rows (freeze, revoke, key retirement,
settlement) takes its locks in the same order. No lock is held across HTTP. Allowance windows are UTC days
and UTC calendar months. Settled money moves through a balanced,
append-only journal (`wallet_journal`, each entry group sums to zero) that
also records top-ups and write-offs.

A Wallet Purchase moves through `reserved → signed → settled | released`,
or ends `refused` before anything is signed. Every transition is a
conditional update on the current state, so a late or duplicate writer
cannot undo it. The signed authorization is stored (`signed`) before it is
ever sent; from then on the purchase means "possibly paid" and only the
chain resolves it. A merchant's settlement header is a claim, not evidence.
A purchase is `settled` when a successful transaction receipt carries both
USDC's `AuthorizationUsed(from, nonce)` event and the matching `Transfer`
in a block the RPC reports as `finalized`. It is `released` when the scan
has covered, without a gap, a finalized block timestamped after
`validBefore` and the nonce is unused; an
`AuthorizationCanceled` for our nonce is an alert, since Agnes never
cancels. A `reserved` row whose process died before signing is released
after a short lease; the conditional update fences the old process, which
then cannot store a signature or send.

Retrying a send re-uses the stored authorization (the EIP-3009 nonce makes
a second transfer impossible), never a fresh one. A purchase counts against
the allowance window in which it was reserved. Chain events are identified
by `(chain, transaction hash, log index)`, and the scan cursor advances in
the same transaction as the rows and journal entries it produced, only to
finalized blocks. A chain id or cursor-hash mismatch halts the scan for that
wallet and alerts; nothing is released while it is halted.
A wallet's first scan starts at a finalized block from shortly before the
wallet's creation (at least five minutes earlier, to absorb clock skew
between the database and the chain); the reconciler never back-scans
history from before the key was set. One run scans at most 2000 blocks per
round and continues on the next run.
Wallet rows that share a chain and address (a key retired and installed
again) are one account on chain: a transfer is explained by, and settles, a
purchase of any of them, and an on-chain event is journaled only by the
first of those rows to ingest it.

Signing re-checks, under the same locks, that the wallet, mandate,
allowance and merchant still allow the purchase; a revoke, freeze, block or
key retirement that wins the race leaves nothing signed. A retry carries
the purchase's idempotency key, is bound to the original request
fingerprint, and re-sends the stored request; a finished purchase returns
its stored response or says it is unavailable, and is never re-executed.
A signed authorization is re-sent only while the wallet is active, the
`wallet` switch is on and the funding user is not frozen. A freeze, a key
retirement or the switch turned off stops every re-send: a retry returns
the stored response if there is one, or `signed` with no response, and
names why (`wallet_frozen`, `wallet_disabled`, `user_frozen`). The
reconciler still settles or releases such a purchase from the chain, so a
freeze can never leave money held for good.

## Considered Options

- **Separate reservations table.** Rejected: a second row per purchase that
  must be kept in step with the first; the purchase state already says
  whether money is committed.
- **Count only settled spend against limits.** Rejected: concurrent and
  uncertain purchases would overshoot every limit.
- **Treat a timeout as failure and re-pay.** Rejected: the merchant can
  still settle the first authorization, which pays twice.
- **Trust the merchant's settlement header.** Rejected: it is the payee's
  own claim, and `authorizationState` alone is also true after a
  cancellation.

## Consequences

- A mandate or allowance can look "full" while purchases are `signed`;
  finance sees committed exposure next to settled spend.
- Purchases and journal rows keep their agent and user ids after the agent
  or user is deleted; financial tables have no cascading foreign keys to them.
- The reconciler needs a Base JSON-RPC endpoint (vault secret
  `wallet/rpc_url/<network>`, one per network, since provider URLs embed keys; a retired wallet keeps being reconciled through its own network's endpoint).
