# Agent Wallet: formal model and concurrency test

The Agent Wallet purchase protocol is checked two ways:

- `formal/wallet/WalletPurchase.tla` — a TLA+ model that TLC explores
  exhaustively for a small instance (every interleaving of three purchase
  requests, the reconciler, the merchant, the chain and the admin writers).
- `tests/db_pg/test_wallet_concurrency_stateful.py` — a Hypothesis
  `RuleBasedStateMachine` that drives the real `WalletService`, the real
  Postgres repository and the real `reconcile_once` with a fake merchant and a
  fake chain, and checks the same invariants against the database after every
  step.

The design these check is in `docs/adr/0002`–`0005` and
`docs/superpowers/specs/2026-10-02-agent-wallet-design.md`.

## What the model covers

The header of `WalletPurchase.tla` maps every action to the function it
models. In short:

- **Requests.** Three purchase requests; requests 1 and 2 retry the same
  idempotency key (scoped to the spender, the person whose run asked), request 3
  uses a second key on a second mandate. Each
  request follows `WalletService.purchase` step by step: the unlocked reads
  first (`get_purchase_by_key`, `get_active_wallet`, `find_active_mandate`,
  `_existing_for_key`), then `reserve_purchase` taking the row locks one at a
  time in the code's order (wallet → allowance → mandate → merchants), the
  re-read and every check under the locks, the insert, signing (which may
  fail and release), `mark_signed` (unlocked read, the same lock chain, the
  authority and signer-address re-check, the conditional transition), and the
  delivery loop with its retry decision. A retry with a signed but
  undelivered authorization re-sends the stored one (`_replay`).
- **Limits.** Mandate total, allowance daily and monthly, merchant budget
  (the merchant is promoted), per-purchase cap and instance ceiling, all
  computed over `reserved + signed + settled` as `_limit_checks` does. One
  funding user and one UTC window, so daily and monthly differ only by limit.
- **Merchant and chain.** The merchant may submit any authorization it
  received, at any time before it expires. The chain is a set of used nonces
  that become visible to the reconciler only once finalized; validity expiry
  and the finalization of a block after it are separate steps.
- **Reconciler.** Releases stale reservations at any time (the lease is
  modelled as "may expire whenever"), scans finalized evidence under the
  wallet row lock, settles a signed purchase whose nonce it has seen used
  (under the wallet lock), and releases one whose expiry is covered by the
  scan and whose nonce is unused.
- **Admin.** Wallet freeze/unfreeze, the `wallet` switch turning off and on
  (`walletOn`: new purchases are refused and a re-send or replay is halted,
  as `_spending_enabled` and `_resend_halted` do), user (allowance) freeze, mandate
  revocation, merchant block (`update_merchant`: wallet lock, then merchant),
  key rotation on the same network and the network switch with its
  `purchases_in_flight` guard (`create_wallet`). Which of these run is chosen
  per config (`AdminOps`) to keep each run to a few minutes.
- **Allowed spenders.** `SharedReqs` is the set of requests whose spender is
  not the payer. `RemoveSpender(m)` models the pure-removal branch of
  `wallet_pg.update_mandate`: one atomic step under the same free-lock guards
  as `Edit` (wallet, allowance, mandate), without the in-flight guard, so
  reserve, remove and sign is reachable. It moves `mandRev` (a reservation made
  from an older intent is refused) and not `termsRev`. `MsBody` models the
  spender check of `mark_signed`: it releases when the spender is no longer
  listed and records `listedAtSign` on a signed row (`SignedSpenderListed`).
  The per-key ghost `removedWhileReserved` is set only when a removal finds a
  shared, reserved row, and `refusedAfterRemoval` only when `MsBody` releases
  that same row for the missing listing, so the witness cannot be satisfied by
  a removal before the reservation. Out of the model, and stated as
  assumptions: the `can_run_agent` re-check (agent grant and CHAT grant) is a
  check-time read taken after all RPC work and immediately before
  `mark_signed`, not atomic with grant revocation; group membership, user
  activity and agent ownership are collapsed into the one `listed` bit because
  they are read `FOR SHARE` in the same transaction.
- **Mandate edit.** `Edit(m)` models `update_mandate`
  (`src/repositories/wallet_pg.py`): it takes the wallet, allowance and mandate
  locks in the reservation order, is refused while a purchase on the mandate is
  `reserved`, never sets the limit below the mandate's counted use, and raises
  the mandate's `revision`. A request reads the revision with the mandate
  before its intent check (`seenRev`), and the reservation refuses when the
  revision moved (`mandate_changed`) because `reserve_purchase` is given the
  revision the intent check used. The mandate limit is now a variable
  (`mandLimit`), so `WithinLimits` holds across edits.

## Invariants

| Name | Property |
|---|---|
| `WithinLimits` | (a) reserved + signed + settled never exceeds any limit it was checked against |
| `OneAuthorizationPerKey` | (b) the merchant only ever receives one authorization (nonce) per idempotency key |
| `SettledOnce`, `SettledMeansUsed` | (c) a purchase settles at most once, and only after its nonce is used on chain |
| `NoUnaccountedSpend` | (d) every used nonce belongs to a purchase row, and no released purchase's nonce is used on chain |
| `NoResendAfterFreeze` | (e) no re-send of a signed authorization is decided after a freeze, user freeze or switch-off |
| `NoSwitchInFlight`, `SignedByLiveKey` | (f) no network switch while the live wallet has reserved or signed purchases; nothing is signed against a retired or rotated key |
| `NoStaleIntent`, `NoEditWhileReserved` | (h) every reservation was made at the mandate revision its intent check read, and no mandate's terms (`termsRev`) change while one of its purchases is reserved; a spender removal moves `mandRev` but not `termsRev` |
| `SignedSpenderListed` | (i) a signed or settled purchase whose spender is not the payer had the spender listed at its `mark_signed` step |
| `NoRefusedAfterRemoval` | witness only (`shared_reach.cfg`, must be violated): a purchase reserved while a spender was listed, whose spender was removed during the reservation, is refused at sign |
| `NoLockCycle` | the wait-for graph over the row locks never has a cycle (deadlock freedom of the lock order) |
| `SignedResolves` | (g) under fairness, every signed purchase eventually becomes settled or released |

Key rotation on the same network is deliberately **not** refused while
purchases are in flight (ADR 0002: retiring a key stops new signing only; the
retired wallet keeps being reconciled), so (f) is checked as the code and the
ADR state it: the switch guard covers the live wallet, and `mark_signed`'s
signer-address re-check fences a reservation made under the old key.

## Configs

| Config | Checks | Result (local, Apple M-series) |
|---|---|---|
| `WalletPurchase.cfg` | all safety invariants, freeze/unfreeze, switch off/on | clean, 2.3 M distinct states, ~30 s |
| `WalletPurchase__authority__slow.cfg` (weekly) | same, with user freeze, revoke, merchant block, switch off/on | clean, 9.1 M states, ~1.5 min |
| `WalletPurchase__authority_once.cfg` | same as the weekly authority config with one admin step (`MaxAdmin = 1`): each of user freeze, revoke, merchant block and flag against every purchase interleaving, on every PR | clean, 2.9 M distinct states |
| `WalletPurchase__rotation.cfg` | same, with one key rotation or network switch | clean, 1.7 M states, ~40 s |
| `WalletPurchase__liveness.cfg` | `SignedResolves` under fairness, no admin writers | clean, 109 k states, ~45 s |
| `WalletPurchase__mandate_edit.cfg` | same, with one mandate edit | clean, 4.9 M states, ~40 s |
| `WalletPurchase__edit_unfenced.cfg` | `EXPECT: violation NoStaleIntent` — an edit between the intent check and the reservation when the revision fence is off (`FencedEdit = FALSE`) | violation, as expected |
| `WalletPurchase__pre_fix.cfg` | `EXPECT: violation NoResendAfterFreeze` — the loop before the fix | violation, as expected |
| `WalletPurchase__resend_toctou.cfg` | `EXPECT: violation NoResendAfterFreezeStrict` — accepted limit | violation, as expected |
| `WalletPurchase__shared__slow.cfg` (weekly) | all safety invariants plus `SignedSpenderListed`, with one mandate edit or one spender removal (`SharedReqs = {1}`, `AdminOps = {"edit", "remove"}`, `MaxAdmin = 1`) | clean, 7.0 M distinct states, ~1 min |
| `WalletPurchase__shared_reach.cfg` | `EXPECT: violation NoRefusedAfterRemoval` — proves the reserve, remove, refused-sign order is explored (`AdminOps = {"remove"}`) | violation, as expected |
| `WalletPurchase__shared_unchecked.cfg` | `EXPECT: violation SignedSpenderListed` — negative control, sign-time listing check off (`SignChecksListing = FALSE`) | violation, as expected |
| `WalletPurchase__edit_inflight.cfg` | `EXPECT: violation NoEditWhileReserved` — negative control, a terms edit allowed during a reservation (`EditGuardsInFlight = FALSE`) | violation, as expected |

`NoResendAfterFreezeStrict` asks for more than the code can promise: the halt
check is an unlocked read followed by an HTTP send, so a freeze that commits
between the two lets that one attempt through. Holding the wallet row lock
across a merchant round trip would stall every purchase and every freeze, and
the chain still decides whether a delivered authorization settles.

## The bug the model found

`WalletPurchase__pre_fix.cfg` reproduces it in 19 steps: a purchase signs,
its first delivery attempt times out, finance freezes the wallet, and
`_deliver` sends the same authorization again — the loop re-checked nothing
between attempts, although ADR 0004 promises that a freeze stops every
re-send. `_deliver` now calls `_resend_halted` before every attempt after the
first and returns the refusal (`wallet_frozen`, `user_frozen`,
`wallet_disabled`) on the outcome. Pinned by
`tests/db_pg/test_wallet_service_pg.py::test_halt_during_the_first_send_stops_the_remaining_attempts`
and found independently by the stateful test (`race(admin='freeze',
on_first_paid=True, script=['timeout', 'timeout'])`) when the fix is
reverted.

## What is not modelled

- Time windows: one UTC day and month; a reservation straddling midnight, and
  the clock read before the locks, are not modelled.
- The `duplicate_intent` window, idempotency fingerprint conflicts, quote-only
  calls, intent checks and manifest/payee checks: they refuse before or
  outside the protocol's concurrent part.
- Wallets sharing an address (a re-used retired key) and the per-sibling
  journaling of chain events; scan halts, chain-id mismatch, reorgs and
  `AuthorizationCanceled`.
- The user and group-membership row locks of `reserve_purchase` and `mark_signed`
  for a shared purchase: the model has the single `listed` bit and no lock for them,
  so `NoLockCycle` does not cover them. Their order (memberships, then users, then
  the agent row, after the wallet, allowance and mandate locks) follows the actual
  writer `users_pg.delete` (memberships, then the user) and is pinned by a PG test
  that runs the real deletion writer against a sign, not by TLC. A failure of
  `mark_signed` (a deadlock abort included) releases the reservation with
  `sign_failed`.
- Several funding users, several merchants and same-origin merchant rows (the
  merchant lock is one lock).
- Purchase-row locks: every write to `wallet_purchases` is a single
  conditional statement taken last (or alone), so it is modelled as atomic.
- Multi-row admin locks are taken atomically in order (`create_wallet`
  locking the live wallet and its mandates).

## Running it

TLC needs Java 17+ and the pinned `tla2tools.jar` (v1.7.4, the checksum is in
`.github/workflows/formal-models.yml`):

    mkdir -p ~/.local/share/tla
    curl -sSfL -o ~/.local/share/tla/tla2tools.jar \
      https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar
    formal/run_tlc.sh formal/wallet
    VERBOSE=1 formal/run_tlc.sh formal/wallet/WalletPurchase__pre_fix.cfg

CI runs the same script in the advisory `formal-models` workflow on pull
requests that touch `formal/**`, `src/wallet/**` or the wallet repository and
API files.

The stateful test runs in the normal Postgres test lane; raise
`AGNES_STATEFUL_EXAMPLES` / `AGNES_STATEFUL_STEPS` for a longer search:

    AGNES_STATEFUL_EXAMPLES=200 .venv/bin/pytest \
      tests/db_pg/test_wallet_concurrency_stateful.py --timeout 0 -q

When you change `src/wallet/service.py`, `src/wallet/reconcile.py` or
`src/repositories/wallet_pg.py`, re-read the model header and update the
model in the same PR.

## Action-to-code mapping and model notes

`WalletPurchase.tla` carries no comments; this section is the map from each
action to the code it models. Re-read it when one of those files changes.

```
Agent Wallet purchase protocol under concurrency: concurrent purchase
requests (two of them retrying one idempotency key), the reconciler,
the merchant and the chain, and finance/admin writers.

Shape: requests 1 and 2 carry key 1 (mandate 1), request 3 carries key
2 (mandate 2). One funding user, one merchant (promoted, with a
budget). The nonce of an authorization is the id of the request that
signed it; only the request that created a row ever signs it.
Wallet w has address w; wallet 1 starts live on network 1.

Code this models:
  src/wallet/service.py WalletService.purchase
    get_purchase_by_key, get_active_wallet, find_active_mandate
      (all unlocked reads)                          -> Start(r)
  src/repositories/wallet_pg.py reserve_purchase
    _existing_for_key before locking                -> ResPre(r)
    _lock_chain: wallets, allowances, mandates, merchants
                                                    -> Lock(r, ...)
    _existing_for_key, _authority_refusal, in-flight check,
      _limit_checks, _insert_reserved               -> ResBody(r)
  service.py _sign (signature by the vault key; chain/RPC failure
    -> mark_released)                               -> Sign(r)
  wallet_pg.py mark_signed
    unlocked purchase read                          -> MsRead(r)
    _lock_chain                                     -> Lock(r, ...)
    _authority_refusal + signer address, _transition -> MsBody(r)
  service.py purchase: get_purchase after a failed mark_signed
                                                    -> MsFail(r)
  service.py _deliver: _send + record_send          -> SendHttp(r)
    loop condition (attempts, valid_before)         -> SendNext(r)
    _resend_halted before a further attempt         -> SendCheck(r)
  service.py _replay (snapshot of the row read by key) -> Replay(r)
    _resend_halted                                  -> RpCheck(r)
  src/wallet/reconcile.py
    release_stale_reserved (lease expired)          -> RcStale(k)
    _scan / ingest_scan (wallet row lock, finalized blocks only)
                                                    -> RcScan(w)
    _resolve_signed: mark_settled (wallet lock)     -> RcSettle(k)
    _resolve_signed: expired_unused mark_released   -> RcExpire(k)
  merchant submits a received authorization          -> Submit(n)
  chain: finality, validBefore passing               -> Finalize(n),
                                         Expire(n), FinalizePast(n)
  app/api/wallet_finance.py freeze / unfreeze (transition_live_wallet)
                                                    -> Freeze, Unfreeze
  upsert_allowance(frozen)                          -> UserFreeze
  revoke_mandate                                    -> Revoke(m)
  update_merchant (live wallet lock, then merchant) -> Block1, Block2
  app/api/admin_wallet_secrets.py set_wallet_key -> create_wallet
    same network (key rotation)                     -> Rotate
    other network, purchases_in_flight guard        -> Switch

FixedResend = TRUE models the loop as it is after the fix: _deliver
re-checks _resend_halted before every further attempt. FALSE models
the loop before the fix.
```

Shape: requests 1 and 2 carry key 1 (mandate 1), request 3 carries key 2
(mandate 2). The model has one funding user and one merchant (promoted, with a
budget). The nonce of an authorization is the id of the request that signed
it, and only the request that created a row ever signs it. Wallet `w` has
address `w`; wallet 1 starts live on network 1.

`WalletPurchase__pre_fix.cfg` pins the loop before the fix: `_deliver`
re-sent a signed authorization without re-checking `_resend_halted`, so a
freeze that committed during the first attempt did not stop the re-send.
`WalletPurchase__resend_toctou.cfg` records the accepted limit: the halt check
is an unlocked read followed by an HTTP send, so a freeze committing between
them does not stop that one in-flight attempt. Holding the wallet row lock
across a merchant round trip would stall every purchase and freeze; the window
is one attempt, and only the chain decides whether a delivered authorization
settles.

The first line of a config of the form `\* EXPECT: violation <Invariant>` is
read by `formal/run_tlc.sh`; the config passes iff TLC reports exactly that
invariant violated. Configs hold no other comments.
