------------------------------ MODULE SubmitClaim ------------------------------
(***************************************************************************)
(* Exactly-once persistence of ONE web-chat submit (one client_msg_id)     *)
(* across its re-deliveries: the original send, the WS retry, and the      *)
(* "Not sent" bubble's Resend, which reuses the ORIGINAL client_msg_id.    *)
(*                                                                         *)
(* Variable / action  ->  code it models (app/chat/manager.py)             *)
(*   claim         coordination lease "chat-msg-claim:<chat>:<id>", holder *)
(*                 always "accepted", TTL 3600 s (never lapses inside the  *)
(*                 modelled horizon): claim_user_message /                 *)
(*                 release_user_message_claim / is_user_message_claimed    *)
(*   rows          chat_messages rows carrying this client_msg_id          *)
(*   ppc[p]        one send_user_message attempt (a producer)              *)
(*   won           producers whose lease_acquire actually returned True    *)
(*   down          coordination backend unreachable -> claim FAILS OPEN    *)
(*                 (claim_user_message returns True without a lease);      *)
(*                 release_user_message_claim only logs                    *)
(*   Claim(p)      `if not await claim_user_message(...)` -> a refused     *)
(*                 claim with no row raises UserMessageClaimBusy           *)
(*   Persist(p)    self._repo.append_message(...); UniqueIndex models the  *)
(*                 Postgres unique index of migration 0133                 *)
(*                 (DuplicateClientMessage); the frozen DuckDB backend     *)
(*                 has none                                                *)
(*   PersistFail(p) append_message raised Exception -> claim released      *)
(*   Abort(p)      the send is CANCELLED while awaiting the claim's        *)
(*                 asyncio.to_thread, after the acquire took effect: the   *)
(*                 except asyncio.CancelledError branch of                 *)
(*                 claim_user_message awaits the shielded acquire and      *)
(*                 releases a claim it won before re-raising; both awaits  *)
(*                 loop past repeated CancelledError, so any number of     *)
(*                 cancellations is one Abort step.                        *)
(*                                                                         *)
(* Not modelled: the process dying mid-send. Its claim is recovered only   *)
(* by the lease TTL (_MSG_CLAIM_TTL_SEC), by design.                       *)
(*                                                                         *)
(* Pre-fix counterexample (NoOrphanClaim, SubmitClaim__PgAbort):           *)
(*   1. p1 claims (lease acquired on the worker thread)                    *)
(*   2. p1's task is cancelled while awaiting to_thread; CancelledError is *)
(*      a BaseException, `except Exception` does not release              *)
(*   3. claim held, no row, no producer left -> every Resend is `busy`     *)
(*      until the 3600 s TTL lapses                                        *)
(* Fixed by #2944: the acquire is shielded; on cancellation its outcome is *)
(* awaited and a won claim is released before CancelledError propagates.   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Producers, UniqueIndex, AllowDown, AllowAbort

VARIABLES claim, rows, ppc, down, won
vars == <<claim, rows, ppc, down, won>>

Done == {"ok", "dup", "busy", "fail", "aborted"}

Init == claim = FALSE /\ rows = 0 /\ ppc = [p \in Producers |-> "idle"] /\ down = FALSE /\ won = {}

Start(p) == ppc[p] = "idle" /\ ppc' = [ppc EXCEPT ![p] = "claiming"] /\ UNCHANGED <<claim, rows, down, won>>

Claim(p) ==
  /\ ppc[p] = "claiming"
  /\ IF down THEN ppc' = [ppc EXCEPT ![p] = "claimed"] /\ UNCHANGED <<claim, won>>
     ELSE IF ~claim THEN /\ claim' = TRUE /\ won' = won \cup {p}
                         /\ ppc' = [ppc EXCEPT ![p] = "claimed"]
     ELSE UNCHANGED <<claim, won>> /\ ppc' = [ppc EXCEPT ![p] = IF rows > 0 THEN "dup" ELSE "busy"]
  /\ UNCHANGED <<rows, down>>

Persist(p) ==
  /\ ppc[p] = "claimed"
  /\ IF UniqueIndex /\ rows > 0
       THEN ppc' = [ppc EXCEPT ![p] = "dup"] /\ UNCHANGED rows
       ELSE rows' = rows + 1 /\ ppc' = [ppc EXCEPT ![p] = "ok"]
  /\ UNCHANGED <<claim, down, won>>

\* `except Exception: await release_user_message_claim(...)` -- releases
\* whether or not this producer won (the holder id is shared).
PersistFail(p) ==
  /\ ppc[p] = "claimed"
  /\ claim' = IF down THEN claim ELSE FALSE
  /\ ppc' = [ppc EXCEPT ![p] = "fail"]
  /\ UNCHANGED <<rows, down, won>>

\* Cancelled mid-claim: release only a claim this producer actually won.
Abort(p) ==
  /\ AllowAbort /\ ppc[p] = "claimed"
  /\ claim' = IF p \in won /\ ~down THEN FALSE ELSE claim
  /\ ppc' = [ppc EXCEPT ![p] = "aborted"]
  /\ UNCHANGED <<rows, down, won>>

Flip == AllowDown /\ down' = ~down /\ UNCHANGED <<claim, rows, ppc, won>>

Next == Flip \/ \E p \in Producers : Start(p) \/ Claim(p) \/ Persist(p) \/ PersistFail(p) \/ Abort(p)
Spec == Init /\ [][Next]_vars

\* S1 one submit never becomes two rows.
NoDoubleRow == rows <= 1

\* S2 a claim with no row behind it is held by a producer that is still on
\* its way to the persist - otherwise every Resend of this (unpersisted)
\* submit is refused as `busy` until the 3600 s TTL lapses.
NoOrphanClaim == (claim /\ rows = 0) => \E p \in Producers : ppc[p] \in {"claiming", "claimed"}

\* (A transient `busy` is NOT a violation: app/api/chat.py::_deliver_user_msg
\* polls poll_busy_claim and retries once the claim is released. A first
\* draft checked "no busy without a live producer" and TLC flagged exactly
\* that benign poll window - model artefact, dropped.)
=============================================================================
