----------------------------- MODULE LeaderLease -----------------------------
(***************************************************************************)
(* Singleton-consumer leader lease (Slack Socket Mode, Telegram long-poll,  *)
(* paused-sandbox reaper) across replicas sharing one coordination backend. *)
(*                                                                         *)
(* Code this models:                                                       *)
(*   app/coordination/leases.py run_with_lease                             *)
(*     not held: lease_acquire every renew_interval; True -> start(),      *)
(*       last_ok := now                                    -> Act(r)       *)
(*     held: every renew_interval lease_renew;                             *)
(*       True                       -> last_ok := now                      *)
(*       False                      -> stop()                              *)
(*       CoordinationUnavailable    -> tolerated while                     *)
(*                                     now - last_ok < stop_after_s        *)
(*                                     (= ttl_s - renew_interval),         *)
(*                                     then stop()                         *)
(*   app/coordination/memory.py / redis_backend.py lease_acquire/renew:    *)
(*     acquire succeeds iff no unexpired holder (SET NX PX);               *)
(*     renew succeeds iff same holder and unexpired. Backend clock only.   *)
(*                                                                         *)
(* Abstractions: discrete time, one tick = ttl_s/3 (the renew/poll          *)
(* interval), so TTL = 3 ticks and stop_after_s = 2 ticks. Every replica    *)
(* acts once per tick, in any order. reach[r] = replica r can talk to the   *)
(* backend this tick; it is chosen nondeterministically each tick (a        *)
(* partition of ONE replica, a client-side timeout, pool exhaustion, a DNS  *)
(* blip on one host). Call latency is ignored: the renew is bounded by    *)
(* asyncio.wait_for(timeout=remaining margin), so a hung renew counts as   *)
(* unavailable (~reach[r]) by the stop deadline. (Its thread may still     *)
(* renew on the backend after this holder stopped; that only delays the   *)
(* next acquire, never lets two hold.)                                     *)
(*                                                                         *)
(* Pre-fix counterexample (MutualExclusion): the outage tolerance was      *)
(* measured from the FIRST FAILED renew, not the last successful one.      *)
(*   t0  a acquires (backend expiry t0+3)                                  *)
(*   t1  a unreachable: renew fails, unavailable_since := t1               *)
(*   t2  a unreachable, t - since = 1 < 3: keeps holding                   *)
(*   t3  a unreachable, t - since = 2 < 3: keeps holding;                  *)
(*       the lease expired on the backend, b acquires -> a and b both hold *)
(* Fixed by #2943: the holder stops once now - last_ok >= ttl - interval,  *)
(* one tick BEFORE the backend expiry, so it has let go by the time any    *)
(* other replica can acquire.                                              *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Replicas, TTL, Horizon

VARIABLES t, owner, expiry, held, lastOk, acted, reach

vars == <<t, owner, expiry, held, lastOk, acted, reach>>

None == "none"
NoOk == 0              \* last_ok = None; only read while held, when it is set

\* stop_after_s = ttl_s - renew_interval, in ticks.
StopAfter == TTL - 1

Init ==
  /\ t = 0
  /\ owner = None
  /\ expiry = 0
  /\ held = [r \in Replicas |-> FALSE]
  /\ lastOk = [r \in Replicas |-> NoOk]
  /\ acted = [r \in Replicas |-> FALSE]
  /\ reach \in [Replicas -> BOOLEAN]

Act(r) ==
  /\ ~acted[r]
  /\ acted' = [acted EXCEPT ![r] = TRUE]
  /\ IF ~held[r]
       THEN IF reach[r] /\ (owner = None \/ expiry <= t)
              THEN /\ owner' = r /\ expiry' = t + TTL                \* start()
                   /\ held' = [held EXCEPT ![r] = TRUE]
                   /\ lastOk' = [lastOk EXCEPT ![r] = t]
              ELSE UNCHANGED <<owner, expiry, held, lastOk>>
       ELSE IF ~reach[r]
              THEN IF t - lastOk[r] >= StopAfter
                     THEN /\ held' = [held EXCEPT ![r] = FALSE]      \* stop()
                          /\ lastOk' = [lastOk EXCEPT ![r] = NoOk]
                          /\ UNCHANGED <<owner, expiry>>
                     ELSE UNCHANGED <<owner, expiry, held, lastOk>>
              ELSE IF owner = r /\ expiry > t
                     THEN /\ expiry' = t + TTL                       \* renewed
                          /\ lastOk' = [lastOk EXCEPT ![r] = t]
                          /\ UNCHANGED <<owner, held>>
                     ELSE /\ held' = [held EXCEPT ![r] = FALSE]      \* stop()
                          /\ lastOk' = [lastOk EXCEPT ![r] = NoOk]
                          /\ UNCHANGED <<owner, expiry>>
  /\ UNCHANGED <<t, reach>>

Tick ==
  /\ \A r \in Replicas : acted[r]
  /\ t < Horizon
  /\ t' = t + 1
  /\ acted' = [r \in Replicas |-> FALSE]
  /\ reach' \in [Replicas -> BOOLEAN]
  /\ UNCHANGED <<owner, expiry, held, lastOk>>

Next == Tick \/ \E r \in Replicas : Act(r)

Spec == Init /\ [][Next]_vars

\* leases.py module docstring: "no two replicas ever believe they hold the
\* same lease at once".
MutualExclusion == Cardinality({r \in Replicas : held[r]}) <= 1
=============================================================================
