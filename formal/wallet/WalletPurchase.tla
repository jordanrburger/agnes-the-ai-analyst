--------------------------- MODULE WalletPurchase ----------------------------
(***************************************************************************)
(* Agent Wallet purchase protocol under concurrency: concurrent purchase   *)
(* requests (two of them retrying one idempotency key), the reconciler,    *)
(* the merchant and the chain, and finance/admin writers.                  *)
(*                                                                         *)
(* Shape: requests 1 and 2 carry key 1 (mandate 1), request 3 carries key  *)
(* 2 (mandate 2). One funding user, one merchant (promoted, with a        *)
(* budget). The nonce of an authorization is the id of the request that   *)
(* signed it; only the request that created a row ever signs it.          *)
(* Wallet w has address w; wallet 1 starts live on network 1.             *)
(*                                                                         *)
(* Code this models:                                                        *)
(*   src/wallet/service.py WalletService.purchase                           *)
(*     get_purchase_by_key, get_active_wallet, find_active_mandate          *)
(*       (all unlocked reads)                          -> Start(r)          *)
(*   src/repositories/wallet_pg.py reserve_purchase                         *)
(*     _existing_for_key before locking                -> ResPre(r)         *)
(*     _lock_chain: wallets, allowances, mandates, merchants                *)
(*                                                     -> Lock(r, ...)      *)
(*     _existing_for_key, _authority_refusal, in-flight check,              *)
(*       _limit_checks, _insert_reserved               -> ResBody(r)        *)
(*   service.py _sign (signature by the vault key; chain/RPC failure        *)
(*     -> mark_released)                               -> Sign(r)           *)
(*   wallet_pg.py mark_signed                                               *)
(*     unlocked purchase read                          -> MsRead(r)         *)
(*     _lock_chain                                     -> Lock(r, ...)      *)
(*     _authority_refusal + signer address, _transition -> MsBody(r)        *)
(*   service.py purchase: get_purchase after a failed mark_signed           *)
(*                                                     -> MsFail(r)         *)
(*   service.py _deliver: _send + record_send          -> SendHttp(r)       *)
(*     loop condition (attempts, valid_before)         -> SendNext(r)       *)
(*     _resend_halted before a further attempt         -> SendCheck(r)      *)
(*   service.py _replay (snapshot of the row read by key) -> Replay(r)      *)
(*     _resend_halted                                  -> RpCheck(r)        *)
(*   src/wallet/reconcile.py                                                *)
(*     release_stale_reserved (lease expired)          -> RcStale(k)        *)
(*     _scan / ingest_scan (wallet row lock, finalized blocks only)         *)
(*                                                     -> RcScan(w)         *)
(*     _resolve_signed: mark_settled (wallet lock)     -> RcSettle(k)       *)
(*     _resolve_signed: expired_unused mark_released   -> RcExpire(k)       *)
(*   merchant submits a received authorization          -> Submit(n)        *)
(*   chain: finality, validBefore passing               -> Finalize(n),     *)
(*                                          Expire(n), FinalizePast(n)      *)
(*   app/api/wallet_finance.py freeze / unfreeze (transition_live_wallet)   *)
(*                                                     -> Freeze, Unfreeze  *)
(*   upsert_allowance(frozen)                          -> UserFreeze        *)
(*   revoke_mandate                                    -> Revoke(m)         *)
(*   update_merchant (live wallet lock, then merchant) -> Block1, Block2    *)
(*   app/api/admin_wallet_secrets.py set_wallet_key -> create_wallet        *)
(*     same network (key rotation)                     -> Rotate            *)
(*     other network, purchases_in_flight guard        -> Switch            *)
(*                                                                         *)
(* FixedResend = TRUE models the loop as it is after the fix: _deliver     *)
(* re-checks _resend_halted before every further attempt. FALSE models    *)
(* the loop before the fix.                                                *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS MandateLimit1, MandateLimit2, AllowanceDaily, AllowanceMonthly,
          MerchantBudget, PurchaseCap, InstanceCeiling, Amount1, Amount2,
          MaxSend, MaxWallets, MaxAdmin, AdminOps, FixedResend

Reqs == {1, 2, 3}
Keys == {1, 2}
Mandates == {1, 2}
Wallets == 1..MaxWallets
KeyOf(r) == IF r = 3 THEN 2 ELSE 1
MandateOf(k) == k
Amount(k) == IF k = 1 THEN Amount1 ELSE Amount2
MandateLimit(m) == IF m = 1 THEN MandateLimit1 ELSE MandateLimit2

None == 0
LW(w) == <<"W", w>>
LA == <<"A", 0>>
LM(m) == <<"M", m>>
LMER == <<"Mer", 0>>
LockIds == {LW(w) : w \in Wallets} \cup {LA} \cup {LM(m) : m \in Mandates} \cup {LMER}
ADM == 9
Procs == Reqs \cup {ADM}

NoRow == [state |-> "none", owner |-> 0, w |-> 0, mand |-> 0, amt |-> 0,
          nonce |-> 0, delivered |-> FALSE, sig |-> 0]
Counted == {"reserved", "signed", "settled"}
InFlightStates == {"reserved", "signed"}

VARIABLES wallet, live, vaultAddr, userFrozen, mandState, merchBlocked,
          lock, row, pc, seenW, sigAddr, attempts, replaying, snap,
          decidedHalted, merchantHas, chainPending, chainFinal, expired,
          pastExpiry, scannedUses, scannedPast, settleCount, sentByKey,
          badResend, badResendStrict, badSwitch, signedOnRetired,
          adminSteps, admPc

vars == <<wallet, live, vaultAddr, userFrozen, mandState, merchBlocked,
          lock, row, pc, seenW, sigAddr, attempts, replaying, snap,
          decidedHalted, merchantHas, chainPending, chainFinal, expired,
          pastExpiry, scannedUses, scannedPast, settleCount, sentByKey,
          badResend, badResendStrict, badSwitch, signedOnRetired,
          adminSteps, admPc>>

chainVars == <<merchantHas, chainPending, chainFinal, expired, pastExpiry,
               scannedUses, scannedPast>>
authVars == <<wallet, live, vaultAddr, userFrozen, mandState, merchBlocked>>
localVars == <<seenW, sigAddr, attempts, replaying, snap, decidedHalted>>
ghostVars == <<settleCount, sentByKey, badResend, badResendStrict, badSwitch,
               signedOnRetired>>

RECURSIVE SumKeys(_)
SumKeys(S) == IF S = {} THEN 0
              ELSE LET k == CHOOSE x \in S : TRUE
                   IN row[k].amt + SumKeys(S \ {k})

MandUse(m) == SumKeys({k \in Keys : row[k].state \in Counted /\ row[k].mand = m})
UserUse == SumKeys({k \in Keys : row[k].state \in Counted})
MerchUse == UserUse

Free(l) == lock[l] = None
ReleaseAll(p) == lock' = [l \in LockIds |-> IF lock[l] = p THEN None ELSE lock[l]]
Halted(w) == wallet[w].status # "active" \/ userFrozen
Authorized(w, m) ==
  /\ wallet[w].status = "active"
  /\ ~userFrozen
  /\ mandState[m] = "active"
  /\ ~merchBlocked
LimitsOk(k) ==
  LET a == Amount(k)
      m == MandateOf(k)
  IN /\ MandUse(m) + a <= MandateLimit(m)
     /\ UserUse + a <= AllowanceDaily
     /\ UserUse + a <= AllowanceMonthly
     /\ MerchUse + a <= MerchantBudget
     /\ a <= PurchaseCap
     /\ a <= InstanceCeiling
InFlight(m) == \E k \in Keys : row[k].mand = m /\ row[k].state = "reserved"
SignedNonces == {row[k].nonce : k \in Keys} \ {0}
OnChain == chainPending \cup chainFinal
SetState(k, s) == row' = [row EXCEPT ![k].state = s]
Goto(r, l) == pc' = [pc EXCEPT ![r] = l]

LockPcs == [res_lw |-> "res_la", res_la |-> "res_lm", res_lm |-> "res_lme",
            res_lme |-> "res_body", ms_lw |-> "ms_la", ms_la |-> "ms_lm",
            ms_lm |-> "ms_lme", ms_lme |-> "ms_body"]
Wanted(r) ==
  LET l == pc[r] IN
  CASE l \in {"res_lw", "ms_lw"} -> LW(seenW[r])
    [] l \in {"res_la", "ms_la"} -> LA
    [] l \in {"res_lm", "ms_lm"} -> LM(MandateOf(KeyOf(r)))
    [] l \in {"res_lme", "ms_lme"} -> LMER
    [] OTHER -> <<"none", 0>>

Init ==
  /\ wallet = [w \in Wallets |-> IF w = 1 THEN [status |-> "active", net |-> 1]
                                  ELSE [status |-> "none", net |-> 0]]
  /\ live = 1
  /\ vaultAddr = 1
  /\ userFrozen = FALSE
  /\ mandState = [m \in Mandates |-> "active"]
  /\ merchBlocked = FALSE
  /\ lock = [l \in LockIds |-> None]
  /\ row = [k \in Keys |-> NoRow]
  /\ pc = [r \in Reqs |-> "start"]
  /\ seenW = [r \in Reqs |-> 0]
  /\ sigAddr = [r \in Reqs |-> 0]
  /\ attempts = [r \in Reqs |-> 0]
  /\ replaying = [r \in Reqs |-> FALSE]
  /\ snap = [r \in Reqs |-> NoRow]
  /\ decidedHalted = [r \in Reqs |-> FALSE]
  /\ merchantHas = {}
  /\ chainPending = {}
  /\ chainFinal = {}
  /\ expired = {}
  /\ pastExpiry = {}
  /\ scannedUses = {}
  /\ scannedPast = {}
  /\ settleCount = [k \in Keys |-> 0]
  /\ sentByKey = [k \in Keys |-> {}]
  /\ badResend = FALSE
  /\ badResendStrict = FALSE
  /\ badSwitch = FALSE
  /\ signedOnRetired = FALSE
  /\ adminSteps = 0
  /\ admPc = "idle"

ToReplay(r) ==
  /\ snap' = [snap EXCEPT ![r] = row[KeyOf(r)]]
  /\ Goto(r, "replay")

Start(r) ==
  LET k == KeyOf(r) IN
  /\ pc[r] = "start"
  /\ IF row[k].state # "none"
       THEN ToReplay(r) /\ UNCHANGED seenW
     ELSE IF live # 0 /\ wallet[live].status = "active" /\ mandState[MandateOf(k)] = "active"
       THEN Goto(r, "res_pre") /\ seenW' = [seenW EXCEPT ![r] = live] /\ UNCHANGED snap
     ELSE Goto(r, "done") /\ UNCHANGED <<seenW, snap>>
  /\ UNCHANGED <<authVars, lock, row, sigAddr, attempts, replaying, decidedHalted,
                 chainVars, ghostVars, adminSteps, admPc>>

ResPre(r) ==
  /\ pc[r] = "res_pre"
  /\ IF row[KeyOf(r)].state # "none" THEN ToReplay(r)
     ELSE Goto(r, "res_lw") /\ UNCHANGED snap
  /\ UNCHANGED <<authVars, lock, row, seenW, sigAddr, attempts, replaying,
                 decidedHalted, chainVars, ghostVars, adminSteps, admPc>>

Lock(r) ==
  /\ pc[r] \in DOMAIN LockPcs
  /\ Free(Wanted(r))
  /\ lock' = [lock EXCEPT ![Wanted(r)] = r]
  /\ Goto(r, LockPcs[pc[r]])
  /\ UNCHANGED <<authVars, row, localVars, chainVars, ghostVars, adminSteps, admPc>>

ResBody(r) ==
  LET k == KeyOf(r)
      m == MandateOf(k)
  IN
  /\ pc[r] = "res_body"
  /\ ReleaseAll(r)
  /\ IF row[k].state # "none"
       THEN ToReplay(r) /\ UNCHANGED row
     ELSE IF Authorized(seenW[r], m) /\ ~InFlight(m) /\ LimitsOk(k)
       THEN /\ row' = [row EXCEPT ![k] = [NoRow EXCEPT !.state = "reserved", !.owner = r,
                                          !.w = seenW[r], !.mand = m, !.amt = Amount(k)]]
            /\ Goto(r, "sign")
            /\ UNCHANGED snap
     ELSE Goto(r, "done") /\ UNCHANGED <<row, snap>>
  /\ UNCHANGED <<authVars, seenW, sigAddr, attempts, replaying, decidedHalted,
                 chainVars, ghostVars, adminSteps, admPc>>

Sign(r) ==
  LET k == KeyOf(r) IN
  /\ pc[r] = "sign"
  /\ \/ /\ sigAddr' = [sigAddr EXCEPT ![r] = vaultAddr]
        /\ Goto(r, "ms_read")
        /\ UNCHANGED row
     \/ /\ IF row[k].state = "reserved" THEN SetState(k, "released") ELSE UNCHANGED row
        /\ Goto(r, "done")
        /\ UNCHANGED sigAddr
  /\ UNCHANGED <<authVars, lock, seenW, attempts, replaying, snap, decidedHalted,
                 chainVars, ghostVars, adminSteps, admPc>>

MsRead(r) ==
  LET k == KeyOf(r) IN
  /\ pc[r] = "ms_read"
  /\ IF row[k].state = "reserved"
       THEN Goto(r, "ms_lw") /\ seenW' = [seenW EXCEPT ![r] = row[k].w]
     ELSE Goto(r, "ms_fail") /\ UNCHANGED seenW
  /\ UNCHANGED <<authVars, lock, row, sigAddr, attempts, replaying, snap,
                 decidedHalted, chainVars, ghostVars, adminSteps, admPc>>

MsBody(r) ==
  LET k == KeyOf(r)
      w == row[k].w
  IN
  /\ pc[r] = "ms_body"
  /\ ReleaseAll(r)
  /\ IF row[k].state # "reserved"
       THEN Goto(r, "ms_fail") /\ UNCHANGED <<row, attempts, replaying, signedOnRetired>>
     ELSE IF Authorized(w, row[k].mand) /\ w = sigAddr[r]
       THEN /\ row' = [row EXCEPT ![k].state = "signed", ![k].nonce = r, ![k].sig = sigAddr[r]]
            /\ signedOnRetired' = (signedOnRetired \/ wallet[w].status = "retired")
            /\ attempts' = [attempts EXCEPT ![r] = 0]
            /\ replaying' = [replaying EXCEPT ![r] = FALSE]
            /\ Goto(r, "send_http")
     ELSE /\ SetState(k, "released")
          /\ Goto(r, "ms_fail")
          /\ UNCHANGED <<attempts, replaying, signedOnRetired>>
  /\ UNCHANGED <<authVars, seenW, sigAddr, snap, decidedHalted, chainVars,
                 settleCount, sentByKey, badResend, badResendStrict, badSwitch,
                 adminSteps, admPc>>

MsFail(r) ==
  /\ pc[r] = "ms_fail"
  /\ IF row[KeyOf(r)].state = "signed" THEN ToReplay(r)
     ELSE Goto(r, "done") /\ UNCHANGED snap
  /\ UNCHANGED <<authVars, lock, row, seenW, sigAddr, attempts, replaying,
                 decidedHalted, chainVars, ghostVars, adminSteps, admPc>>

SendHttp(r) ==
  LET k == KeyOf(r)
      n == row[k].nonce
      resend == attempts[r] >= 1 \/ replaying[r]
  IN
  /\ pc[r] = "send_http"
  /\ merchantHas' = merchantHas \cup {n}
  /\ sentByKey' = [sentByKey EXCEPT ![k] = @ \cup {n}]
  /\ badResend' = (badResend \/ (resend /\ decidedHalted[r]))
  /\ badResendStrict' = (badResendStrict \/ (resend /\ Halted(row[k].w)))
  /\ attempts' = [attempts EXCEPT ![r] = @ + 1]
  /\ \/ row' = [row EXCEPT ![k].delivered = TRUE] /\ Goto(r, "done")
     \/ Goto(r, "send_next") /\ UNCHANGED row
  /\ UNCHANGED <<authVars, lock, seenW, sigAddr, replaying, snap, decidedHalted,
                 chainPending, chainFinal, expired, pastExpiry, scannedUses,
                 scannedPast, settleCount, badSwitch, signedOnRetired,
                 adminSteps, admPc>>

SendNext(r) ==
  LET k == KeyOf(r) IN
  /\ pc[r] = "send_next"
  /\ IF attempts[r] < MaxSend /\ row[k].nonce \notin expired
       THEN IF FixedResend
              THEN Goto(r, "send_check") /\ UNCHANGED decidedHalted
            ELSE /\ decidedHalted' = [decidedHalted EXCEPT ![r] = Halted(row[k].w)]
                 /\ Goto(r, "send_http")
     ELSE Goto(r, "done") /\ UNCHANGED decidedHalted
  /\ UNCHANGED <<authVars, lock, row, seenW, sigAddr, attempts, replaying, snap,
                 chainVars, ghostVars, adminSteps, admPc>>

SendCheck(r) ==
  LET w == row[KeyOf(r)].w IN
  /\ pc[r] = "send_check"
  /\ decidedHalted' = [decidedHalted EXCEPT ![r] = Halted(w)]
  /\ IF Halted(w) THEN Goto(r, "done") ELSE Goto(r, "send_http")
  /\ UNCHANGED <<authVars, lock, row, seenW, sigAddr, attempts, replaying, snap,
                 chainVars, ghostVars, adminSteps, admPc>>

Replay(r) ==
  LET s == snap[r] IN
  /\ pc[r] = "replay"
  /\ IF s.state = "signed" /\ ~s.delivered /\ s.nonce \notin expired
       THEN Goto(r, "rp_check") ELSE Goto(r, "done")
  /\ UNCHANGED <<authVars, lock, row, localVars, chainVars, ghostVars, adminSteps, admPc>>

RpCheck(r) ==
  LET w == snap[r].w IN
  /\ pc[r] = "rp_check"
  /\ decidedHalted' = [decidedHalted EXCEPT ![r] = Halted(w)]
  /\ IF Halted(w)
       THEN Goto(r, "done") /\ UNCHANGED <<attempts, replaying>>
     ELSE /\ Goto(r, "send_http")
          /\ attempts' = [attempts EXCEPT ![r] = 0]
          /\ replaying' = [replaying EXCEPT ![r] = TRUE]
  /\ UNCHANGED <<authVars, lock, row, seenW, sigAddr, snap, chainVars, ghostVars,
                 adminSteps, admPc>>

Submit(n) ==
  /\ n \in merchantHas
  /\ n \notin OnChain \cup expired
  /\ chainPending' = chainPending \cup {n}
  /\ UNCHANGED <<authVars, lock, row, pc, localVars, merchantHas, chainFinal,
                 expired, pastExpiry, scannedUses, scannedPast, ghostVars,
                 adminSteps, admPc>>

Finalize(n) ==
  /\ n \in chainPending
  /\ chainPending' = chainPending \ {n}
  /\ chainFinal' = chainFinal \cup {n}
  /\ UNCHANGED <<authVars, lock, row, pc, localVars, merchantHas, expired,
                 pastExpiry, scannedUses, scannedPast, ghostVars, adminSteps, admPc>>

Expire(n) ==
  /\ n \in SignedNonces \ expired
  /\ expired' = expired \cup {n}
  /\ UNCHANGED <<authVars, lock, row, pc, localVars, merchantHas, chainPending,
                 chainFinal, pastExpiry, scannedUses, scannedPast, ghostVars,
                 adminSteps, admPc>>

FinalizePast(n) ==
  /\ n \in expired \ pastExpiry
  /\ pastExpiry' = pastExpiry \cup {n}
  /\ chainFinal' = chainFinal \cup (chainPending \cap {n})
  /\ chainPending' = chainPending \ {n}
  /\ UNCHANGED <<authVars, lock, row, pc, localVars, merchantHas, expired,
                 scannedUses, scannedPast, ghostVars, adminSteps, admPc>>

RcStale(k) ==
  /\ row[k].state = "reserved"
  /\ SetState(k, "released")
  /\ UNCHANGED <<authVars, lock, pc, localVars, chainVars, ghostVars, adminSteps, admPc>>

RcScan(w) ==
  /\ wallet[w].status # "none"
  /\ Free(LW(w))
  /\ <<scannedUses, scannedPast>> # <<chainFinal, pastExpiry>>
  /\ scannedUses' = chainFinal
  /\ scannedPast' = pastExpiry
  /\ UNCHANGED <<authVars, lock, row, pc, localVars, merchantHas, chainPending,
                 chainFinal, expired, pastExpiry, ghostVars, adminSteps, admPc>>

RcSettle(k) ==
  /\ row[k].state = "signed"
  /\ row[k].nonce \in scannedUses
  /\ Free(LW(row[k].w))
  /\ SetState(k, "settled")
  /\ settleCount' = [settleCount EXCEPT ![k] = @ + 1]
  /\ UNCHANGED <<authVars, lock, pc, localVars, chainVars, sentByKey, badResend,
                 badResendStrict, badSwitch, signedOnRetired, adminSteps, admPc>>

RcExpire(k) ==
  /\ row[k].state = "signed"
  /\ row[k].nonce \notin scannedUses
  /\ row[k].nonce \in scannedPast
  /\ SetState(k, "released")
  /\ UNCHANGED <<authVars, lock, pc, localVars, chainVars, ghostVars, adminSteps, admPc>>

AdminStep(op) == op \in AdminOps /\ adminSteps < MaxAdmin /\ adminSteps' = adminSteps + 1

Freeze ==
  /\ AdminStep("freeze")
  /\ live # 0 /\ wallet[live].status = "active" /\ Free(LW(live))
  /\ wallet' = [wallet EXCEPT ![live].status = "frozen"]
  /\ UNCHANGED <<live, vaultAddr, userFrozen, mandState, merchBlocked, lock, row, pc,
                 localVars, chainVars, ghostVars, admPc>>

Unfreeze ==
  /\ AdminStep("freeze")
  /\ live # 0 /\ wallet[live].status = "frozen" /\ Free(LW(live))
  /\ wallet' = [wallet EXCEPT ![live].status = "active"]
  /\ UNCHANGED <<live, vaultAddr, userFrozen, mandState, merchBlocked, lock, row, pc,
                 localVars, chainVars, ghostVars, admPc>>

UserFreeze ==
  /\ AdminStep("userfreeze")
  /\ Free(LA)
  /\ userFrozen' = ~userFrozen
  /\ UNCHANGED <<wallet, live, vaultAddr, mandState, merchBlocked, lock, row, pc,
                 localVars, chainVars, ghostVars, admPc>>

Revoke(m) ==
  /\ AdminStep("revoke")
  /\ Free(LM(m)) /\ mandState[m] = "active"
  /\ mandState' = [mandState EXCEPT ![m] = "revoked"]
  /\ UNCHANGED <<wallet, live, vaultAddr, userFrozen, merchBlocked, lock, row, pc,
                 localVars, chainVars, ghostVars, admPc>>

Block1 ==
  /\ admPc = "idle" /\ ~merchBlocked /\ live # 0
  /\ AdminStep("block")
  /\ Free(LW(live))
  /\ lock' = [lock EXCEPT ![LW(live)] = ADM]
  /\ admPc' = "block2"
  /\ UNCHANGED <<authVars, row, pc, localVars, chainVars, ghostVars>>

Block2 ==
  /\ admPc = "block2"
  /\ Free(LMER)
  /\ merchBlocked' = TRUE
  /\ ReleaseAll(ADM)
  /\ admPc' = "idle"
  /\ UNCHANGED <<wallet, live, vaultAddr, userFrozen, mandState, row, pc, localVars,
                 chainVars, ghostVars, adminSteps>>

NewWallet(net) ==
  LET nw == live + 1 IN
  /\ wallet' = [wallet EXCEPT ![live].status = "retired",
                              ![nw] = [status |-> IF wallet[live].status = "frozen"
                                                  THEN "frozen" ELSE "active",
                                       net |-> net]]
  /\ live' = nw
  /\ vaultAddr' = nw
  /\ mandState' = [m \in Mandates |-> IF mandState[m] = "active" THEN "expired" ELSE mandState[m]]

RotationLocksFree == Free(LW(live)) /\ \A m \in Mandates : Free(LM(m))

Rotate ==
  /\ AdminStep("rotate")
  /\ live # 0 /\ live < MaxWallets /\ RotationLocksFree
  /\ NewWallet(wallet[live].net)
  /\ UNCHANGED <<userFrozen, merchBlocked, lock, row, pc, localVars, chainVars,
                 ghostVars, admPc>>

Switch ==
  /\ AdminStep("switch")
  /\ live # 0 /\ live < MaxWallets /\ RotationLocksFree
  /\ ~\E k \in Keys : row[k].w = live /\ row[k].state \in InFlightStates
  /\ badSwitch' = (badSwitch \/ \E k \in Keys : row[k].w = live /\ row[k].state \in InFlightStates)
  /\ NewWallet(3 - wallet[live].net)
  /\ UNCHANGED <<userFrozen, merchBlocked, lock, row, pc, localVars, chainVars,
                 settleCount, sentByKey, badResend, badResendStrict, signedOnRetired,
                 admPc>>

Terminated == (\A r \in Reqs : pc[r] = "done") /\ admPc = "idle"

ReqStep(r) ==
  \/ Start(r) \/ ResPre(r) \/ Lock(r) \/ ResBody(r) \/ Sign(r) \/ MsRead(r)
  \/ MsBody(r) \/ MsFail(r) \/ SendHttp(r) \/ SendNext(r) \/ SendCheck(r)
  \/ Replay(r) \/ RpCheck(r)

ChainStep ==
  \E n \in Reqs : Submit(n) \/ Finalize(n) \/ Expire(n) \/ FinalizePast(n)

RcStep ==
  \/ \E k \in Keys : RcStale(k) \/ RcSettle(k) \/ RcExpire(k)
  \/ \E w \in Wallets : RcScan(w)

AdminAct ==
  \/ Freeze \/ Unfreeze \/ UserFreeze \/ (\E m \in Mandates : Revoke(m))
  \/ Block1 \/ Block2 \/ Rotate \/ Switch

Next ==
  \/ \E r \in Reqs : ReqStep(r)
  \/ ChainStep
  \/ RcStep
  \/ AdminAct
  \/ (Terminated /\ UNCHANGED vars)

Fairness ==
  /\ \A r \in Reqs : WF_vars(ReqStep(r))
  /\ WF_vars(Block2)
  /\ \A n \in Reqs : WF_vars(Finalize(n)) /\ WF_vars(Expire(n)) /\ WF_vars(FinalizePast(n))
  /\ \A w \in Wallets : SF_vars(RcScan(w))
  /\ \A k \in Keys : SF_vars(RcSettle(k)) /\ WF_vars(RcExpire(k))

Spec == Init /\ [][Next]_vars
FairSpec == Spec /\ Fairness

TypeOK ==
  /\ live \in Wallets
  /\ \A k \in Keys : row[k].state \in {"none", "reserved", "signed", "settled", "released", "refused"}
  /\ \A l \in LockIds : lock[l] \in Procs \cup {None}

WithinLimits ==
  /\ \A m \in Mandates : MandUse(m) <= MandateLimit(m)
  /\ UserUse <= AllowanceDaily
  /\ UserUse <= AllowanceMonthly
  /\ MerchUse <= MerchantBudget
  /\ \A k \in Keys : row[k].state \in Counted => row[k].amt <= PurchaseCap /\ row[k].amt <= InstanceCeiling

OneAuthorizationPerKey == \A k \in Keys : Cardinality(sentByKey[k]) <= 1

SettledOnce == \A k \in Keys : settleCount[k] <= 1
SettledMeansUsed == \A k \in Keys : row[k].state = "settled" => row[k].nonce \in chainFinal

NoUnaccountedSpend ==
  /\ \A n \in OnChain : \E k \in Keys : row[k].nonce = n
  /\ \A k \in Keys : row[k].state = "released" => row[k].nonce \notin OnChain

NoResendAfterFreeze == ~badResend
NoResendAfterFreezeStrict == ~badResendStrict

NoSwitchInFlight == ~badSwitch
SignedByLiveKey ==
  /\ ~signedOnRetired
  /\ \A k \in Keys : row[k].state \in {"signed", "settled"} => row[k].sig = row[k].w

Waits(p, q) ==
  /\ q # None
  /\ \/ p \in Reqs /\ pc[p] \in DOMAIN LockPcs /\ lock[Wanted(p)] = q
     \/ p = ADM /\ admPc = "block2" /\ lock[LMER] = q
RECURSIVE Reach(_, _)
Reach(S, n) == IF n = 0 THEN S
               ELSE Reach(S \cup {q \in Procs : \E p \in S : Waits(p, q)}, n - 1)
NoLockCycle == \A p \in Procs : p \notin Reach({q \in Procs : Waits(p, q)}, Cardinality(Procs))

SignedResolves == \A k \in Keys : (row[k].state = "signed") ~> (row[k].state \in {"settled", "released"})
=============================================================================
