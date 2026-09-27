------------------------------ MODULE SubmitClaim ------------------------------
(***************************************************************************)
(* Exactly-once persistence of ONE web-chat submit (one client_msg_id)     *)
(* across its re-deliveries: the original send, the WS retry, and the      *)
(* "Not sent" bubble's Resend, which reuses the ORIGINAL client_msg_id.    *)
(*                                                                         *)
(* Variable / action  ->  code it models (app/chat/manager.py)             *)
(*   claim         coordination lease "chat-msg-claim:<chat>:<id>", holder *)
(*                 always "accepted", TTL 3600 s (never lapses inside the  *)
(*                 modelled horizon)                                       *)
(*   rows          chat_messages rows carrying this client_msg_id          *)
(*   down          coordination backend unreachable -> the claim FAILS     *)
(*                 OPEN (accept without a lease); a release only logs      *)
(*   cpc[p]        one send_user_message attempt's coroutine               *)
(*   tpc[p]        its _acquire_claim_in_thread worker thread              *)
(*   aband/fin/tw/tacc  _ClaimAcquireState.abandoned / .finished /         *)
(*                 .claimed (+ the thread's accept decision)               *)
(*                                                                         *)
(*   TAcquire(p)   thread: coordination().lease_acquire (fail open on an   *)
(*                 exception: tw = FALSE, accept = TRUE)                    *)
(*   TPublish(p)   thread, under state.lock: abandoned -> release_now =     *)
(*                 claimed; else publish claimed + finished                *)
(*   TRelease(p)   thread: lease_release of a claim won after abandonment  *)
(*   Resume(p)     claim_user_message returns the thread's accept; in      *)
(*                 send_user_message a refused claim is `dup` if a row     *)
(*                 exists, else UserMessageClaimBusy                       *)
(*   Cancel(p)     the coroutine is cancelled while awaiting to_thread:    *)
(*                 under state.lock abandoned := TRUE and won_already :=   *)
(*                 finished AND claimed -- the lock makes this and         *)
(*                 TPublish mutually exclusive. Covers "cancelled before   *)
(*                 the worker wins" (TPublish then releases) and "after    *)
(*                 it published" (the coroutine releases, CRelease).       *)
(*   Persist(p)    self._repo.append_message(...); UniqueIndex models the  *)
(*                 Postgres unique index of migration 0133                 *)
(*                 (DuplicateClientMessage); the frozen DuckDB backend     *)
(*                 has none                                                *)
(*   PersistFail(p) append_message raised Exception ->                     *)
(*                 release_user_message_claim (the holder id is shared)    *)
(*                                                                         *)
(* Not modelled: the process dying mid-send. Its claim is recovered only   *)
(* by the lease TTL (_MSG_CLAIM_TTL_SEC), by design.                       *)
(*                                                                         *)
(* Pre-fix counterexample (NoOrphanClaim, SubmitClaim__PgAbort):           *)
(*   1. p1's worker thread wins lease_acquire                              *)
(*   2. p1's coroutine is cancelled while awaiting to_thread;              *)
(*      CancelledError is a BaseException, `except Exception` does not     *)
(*      release                                                            *)
(*   3. claim held, no row, no producer left -> every Resend is `busy`     *)
(*      until the 3600 s TTL lapses                                        *)
(* Fixed by #2944 (lock handshake, commit 63468818f): whichever side sees   *)
(* the other already happened releases a won claim -- the thread if the    *)
(* coroutine gave up first, the coroutine if the thread published first.   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Producers, UniqueIndex, AllowDown, AllowAbort

VARIABLES claim, rows, down, cpc, tpc, aband, fin, tw, tacc
vars == <<claim, rows, down, cpc, tpc, aband, fin, tw, tacc>>

Init ==
  /\ claim = FALSE /\ rows = 0 /\ down = FALSE
  /\ cpc = [p \in Producers |-> "idle"]
  /\ tpc = [p \in Producers |-> "none"]
  /\ aband = [p \in Producers |-> FALSE]
  /\ fin = [p \in Producers |-> FALSE]
  /\ tw = [p \in Producers |-> FALSE]
  /\ tacc = [p \in Producers |-> FALSE]

Start(p) ==
  /\ cpc[p] = "idle"
  /\ cpc' = [cpc EXCEPT ![p] = "waiting"] /\ tpc' = [tpc EXCEPT ![p] = "pre"]
  /\ UNCHANGED <<claim, rows, down, aband, fin, tw, tacc>>

TAcquire(p) ==
  /\ tpc[p] = "pre"
  /\ IF down
       THEN tw' = [tw EXCEPT ![p] = FALSE] /\ tacc' = [tacc EXCEPT ![p] = TRUE]
            /\ UNCHANGED claim
       ELSE /\ tw' = [tw EXCEPT ![p] = ~claim] /\ tacc' = [tacc EXCEPT ![p] = ~claim]
            /\ claim' = TRUE
  /\ tpc' = [tpc EXCEPT ![p] = "acq"]
  /\ UNCHANGED <<rows, down, cpc, aband, fin>>

TPublish(p) ==
  /\ tpc[p] = "acq"
  /\ IF aband[p]
       THEN tpc' = [tpc EXCEPT ![p] = IF tw[p] THEN "rel" ELSE "done"] /\ UNCHANGED fin
       ELSE tpc' = [tpc EXCEPT ![p] = "done"] /\ fin' = [fin EXCEPT ![p] = TRUE]
  /\ UNCHANGED <<claim, rows, down, cpc, aband, tw, tacc>>

TRelease(p) ==
  /\ tpc[p] = "rel"
  /\ claim' = IF down THEN claim ELSE FALSE
  /\ tpc' = [tpc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<rows, down, cpc, aband, fin, tw, tacc>>

Resume(p) ==
  /\ cpc[p] = "waiting" /\ fin[p]
  /\ cpc' = [cpc EXCEPT ![p] = IF tacc[p] THEN "claimed" ELSE IF rows > 0 THEN "dup" ELSE "busy"]
  /\ UNCHANGED <<claim, rows, down, tpc, aband, fin, tw, tacc>>

Cancel(p) ==
  /\ AllowAbort /\ cpc[p] = "waiting"
  /\ aband' = [aband EXCEPT ![p] = TRUE]
  /\ cpc' = [cpc EXCEPT ![p] = IF fin[p] /\ tw[p] THEN "relC" ELSE "aborted"]
  /\ UNCHANGED <<claim, rows, down, tpc, fin, tw, tacc>>

CRelease(p) ==
  /\ cpc[p] = "relC"
  /\ claim' = IF down THEN claim ELSE FALSE
  /\ cpc' = [cpc EXCEPT ![p] = "aborted"]
  /\ UNCHANGED <<rows, down, tpc, aband, fin, tw, tacc>>

Persist(p) ==
  /\ cpc[p] = "claimed"
  /\ IF UniqueIndex /\ rows > 0
       THEN cpc' = [cpc EXCEPT ![p] = "dup"] /\ UNCHANGED rows
       ELSE rows' = rows + 1 /\ cpc' = [cpc EXCEPT ![p] = "ok"]
  /\ UNCHANGED <<claim, down, tpc, aband, fin, tw, tacc>>

PersistFail(p) ==
  /\ cpc[p] = "claimed"
  /\ claim' = IF down THEN claim ELSE FALSE
  /\ cpc' = [cpc EXCEPT ![p] = "fail"]
  /\ UNCHANGED <<rows, down, tpc, aband, fin, tw, tacc>>

Flip == AllowDown /\ down' = ~down /\ UNCHANGED <<claim, rows, cpc, tpc, aband, fin, tw, tacc>>

Next == Flip \/ \E p \in Producers :
          \/ Start(p) \/ TAcquire(p) \/ TPublish(p) \/ TRelease(p) \/ Resume(p)
          \/ Cancel(p) \/ CRelease(p) \/ Persist(p) \/ PersistFail(p)
Spec == Init /\ [][Next]_vars

\* S1 one submit never becomes two rows.
NoDoubleRow == rows <= 1

\* S2 a claim with no row behind it is held by an attempt that is still in
\* flight (on its way to the persist, or to releasing it) - otherwise every
\* Resend of this (unpersisted) submit is refused as `busy` until the
\* 3600 s TTL lapses.
InFlight(p) == cpc[p] \in {"waiting", "claimed", "relC"} \/ tpc[p] \in {"pre", "acq", "rel"}
NoOrphanClaim == (claim /\ rows = 0) => \E p \in Producers : InFlight(p)

\* (A transient `busy` is NOT a violation: app/api/chat.py::_deliver_user_msg
\* polls poll_busy_claim and retries once the claim is released. A first
\* draft checked "no busy without a live producer" and TLC flagged exactly
\* that benign poll window - model artefact, dropped.)
=============================================================================
