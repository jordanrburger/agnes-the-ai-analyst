--------------------------- MODULE TriggerDispatch ---------------------------
(***************************************************************************)
(* Agent-trigger delivery dispatch: several HTTP attempts carrying the SAME *)
(* delivery id (sender retries / redeliveries, possibly on different API    *)
(* replicas) racing through fire_trigger.                                   *)
(*                                                                         *)
(* Code this models (after signature verification, which is irrelevant):   *)
(*   app/api/agent_triggers.py fire_trigger                                *)
(*     repo.get_delivery                       -> Read(p)                  *)
(*     expired 'dispatching' -> _lookup_persisted_job_or_503               *)
(*                                             -> EarlyLookup(p)            *)
(*     repo.claim_accepted_within_limit        -> Claim(p)  (one txn under  *)
(*                                    pg_advisory_xact_lock: atomic step;   *)
(*                                    writes received_at = this attempt's   *)
(*                                    `now` -> claimer = p)                 *)
(*     _existing_run(run_id)                   -> CheckRun(p)              *)
(*     _lookup_persisted_job_or_503            -> CheckPersisted(p)        *)
(*     _accept_persisted_job                   -> AcceptPersisted(p)       *)
(*     jobs_repo().enqueue(idempotency_key=..., require_sql=               *)
(*       repo.claim_guard_sql(..., claimed_at=now))                        *)
(*                                   -> Enqueue(p) / EnqueueErr(p)          *)
(*     `if job is None:` (guard false) -> LostRun(p) / LostPersisted(p)    *)
(*     repo.set_delivery_status('accepted')    -> SetAccepted(p) (unguarded)*)
(*     _open_run                               -> OpenRun(p)               *)
(*   src/repositories/agent_triggers_pg.py                                 *)
(*     _DISPATCH_LEASE_SECONDS = 60 -> ClaimExpires: the only clock fact    *)
(*     that matters is "the claim is now older than 60 s".                  *)
(*     claim_guard_sql: status = 'dispatching' AND received_at = claimed_at *)
(*   src/repositories/jobs_pg.py enqueue(lock_key=_trigger_lock_key):      *)
(*     takes the SAME pg_advisory_xact_lock as claim_accepted_within_limit, *)
(*     then INSERT .. SELECT .. WHERE <guard> ON CONFLICT DO NOTHING -- so  *)
(*     a takeover and the guarded insert are mutually exclusive, which is   *)
(*     why Claim and Enqueue are each one atomic step. The guard decides    *)
(*     first (false -> None even if a live job exists; the DuckDB sibling   *)
(*     jobs.py evaluates it before its dedup lookup too); otherwise dedups  *)
(*     only against a queued|running row with the same key.                 *)
(*   worker -> JobRuns(j): queued -> running -> done.                       *)
(*                                                                         *)
(* Each Python step between two DB round trips is one TLA+ step: a process  *)
(* may stall (GC, VM pause, CPU starvation, slow pool checkout) between any *)
(* two of them, and may crash (Crash(p)). rate limiting, filters and        *)
(* rendering are omitted: they only end an attempt early.                   *)
(*                                                                         *)
(* Pre-fix counterexample (AtMostOneJob; the enqueue was unguarded):       *)
(*   1. a claims; the claim expires; a finds no run, no job                *)
(*   2. b takes the claim over, finds no run, no job                       *)
(*   3. a (no longer the holder) enqueues j1; j1 runs to 'done'            *)
(*   4. b enqueues j2 -- a done job is outside the partial unique index -> *)
(*      the delivery's work runs twice                                     *)
(* Fixed by #2947: the INSERT carries a guard that a's own claim (its exact *)
(* received_at) is still on the row; after a takeover it inserts nothing   *)
(* and the route reports what the new holder produced.                     *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Procs, MaxJobs

VARIABLES
  dstat,     \* agent_trigger_deliveries.status for this delivery id
  dExpired,  \* the 'dispatching' claim is older than _DISPATCH_LEASE_SECONDS
  claimer,   \* whose received_at the delivery row carries (last claim writer)
  jobs,      \* job id -> status, all under _job_key(trigger, delivery)
  runRow,    \* the deterministic agent_runs row exists
  pc,
  result     \* HTTP answer each attempt gave

vars == <<dstat, dExpired, claimer, jobs, runRow, pc, result>>

NoProc == "noproc"
JobIds == 1..MaxJobs
Exists(j) == jobs[j] # "none"
AnyJob == \E j \in JobIds : Exists(j)
LiveJob == \E j \in JobIds : jobs[j] \in {"queued", "running"}
NJobs == Cardinality({j \in JobIds : Exists(j)})

Init ==
  /\ dstat = "none"
  /\ dExpired = FALSE
  /\ claimer = NoProc
  /\ jobs = [j \in JobIds |-> "none"]
  /\ runRow = FALSE
  /\ pc = [p \in Procs |-> "idle"]
  /\ result = [p \in Procs |-> "none"]

Goto(p, l) == pc' = [pc EXCEPT ![p] = l]
Answer(p, r) == /\ pc' = [pc EXCEPT ![p] = "end"]
                /\ result' = [result EXCEPT ![p] = r]

Arrive(p) ==
  /\ pc[p] = "idle"
  /\ Goto(p, "read")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow, result>>

Read(p) ==
  /\ pc[p] = "read"
  /\ CASE dstat = "dispatching" /\ ~dExpired -> Answer(p, "in_progress")
       [] dstat = "dispatching" /\ dExpired  -> Goto(p, "earlyLookup") /\ UNCHANGED result
       [] dstat = "accepted"                 -> Answer(p, "duplicate")
       [] OTHER                              -> Goto(p, "claim") /\ UNCHANGED result
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow>>

EarlyLookup(p) ==
  /\ pc[p] = "earlyLookup"
  /\ IF AnyJob THEN Goto(p, "acceptPersisted") ELSE Goto(p, "claim")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow, result>>

Claim(p) ==
  /\ pc[p] = "claim"
  /\ CASE dstat = "accepted" ->
            Answer(p, "duplicate") /\ UNCHANGED <<dstat, dExpired, claimer>>
       [] dstat = "dispatching" /\ ~dExpired ->
            Answer(p, "in_progress") /\ UNCHANGED <<dstat, dExpired, claimer>>
       [] OTHER ->
            /\ dstat' = "dispatching" /\ dExpired' = FALSE /\ claimer' = p
            /\ Goto(p, "checkRun") /\ UNCHANGED result
  /\ UNCHANGED <<jobs, runRow>>

CheckRun(p) ==
  /\ pc[p] = "checkRun"
  /\ IF runRow
       THEN dstat' = "accepted" /\ Answer(p, "accepted")
       ELSE Goto(p, "checkPersisted") /\ UNCHANGED <<dstat, result>>
  /\ UNCHANGED <<dExpired, claimer, jobs, runRow>>

CheckPersisted(p) ==
  /\ pc[p] = "checkPersisted"
  /\ IF AnyJob THEN Goto(p, "acceptPersisted") ELSE Goto(p, "enqueue")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow, result>>

AcceptPersisted(p) ==
  /\ pc[p] = "acceptPersisted"
  /\ runRow' = TRUE
  /\ dstat' = "accepted"
  /\ Answer(p, "accepted")
  /\ UNCHANGED <<dExpired, claimer, jobs>>

\* claim_guard_sql, evaluated in the same statement as the INSERT.
OwnClaim(p) == dstat = "dispatching" /\ claimer = p

\* INSERT .. SELECT .. WHERE guard ON CONFLICT on the partial index: nothing
\* when the guard is false; dedup only against a live row otherwise.
Enqueue(p) ==
  /\ pc[p] = "enqueue"
  /\ IF ~OwnClaim(p)
       THEN UNCHANGED jobs /\ Goto(p, "lostRun")
       ELSE /\ IF LiveJob
                 THEN UNCHANGED jobs
                 ELSE \E j \in JobIds : ~Exists(j) /\ (\A k \in JobIds : k < j => Exists(k))
                                        /\ jobs' = [jobs EXCEPT ![j] = "queued"]
            /\ Goto(p, "setAccepted")
  /\ UNCHANGED <<dstat, dExpired, claimer, runRow, result>>

\* enqueue raised: the except branch flips the delivery to 'failed' (unguarded).
EnqueueErr(p) ==
  /\ pc[p] = "enqueue"
  /\ dstat' = "failed"
  /\ Answer(p, "enqueue_failed")
  /\ UNCHANGED <<dExpired, claimer, jobs, runRow>>

\* job is None: look at what the new claim holder produced.
LostRun(p) ==
  /\ pc[p] = "lostRun"
  /\ IF runRow
       THEN dstat' = "accepted" /\ Answer(p, "accepted")
       ELSE Goto(p, "lostPersisted") /\ UNCHANGED <<dstat, result>>
  /\ UNCHANGED <<dExpired, claimer, jobs, runRow>>

LostPersisted(p) ==
  /\ pc[p] = "lostPersisted"
  /\ IF AnyJob THEN Goto(p, "acceptPersisted") /\ UNCHANGED result
               ELSE Answer(p, "in_progress")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow>>

SetAccepted(p) ==
  /\ pc[p] = "setAccepted"
  /\ dstat' = "accepted"
  /\ Goto(p, "openRun")
  /\ UNCHANGED <<dExpired, claimer, jobs, runRow, result>>

OpenRun(p) ==
  /\ pc[p] = "openRun"
  /\ runRow' = TRUE
  /\ Answer(p, "accepted")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs>>

Crash(p) ==
  /\ pc[p] \notin {"idle", "end"}
  /\ Goto(p, "end")
  /\ UNCHANGED <<dstat, dExpired, claimer, jobs, runRow, result>>

ClaimExpires ==
  /\ dstat = "dispatching" /\ ~dExpired
  /\ dExpired' = TRUE
  /\ UNCHANGED <<dstat, claimer, jobs, runRow, pc, result>>

JobRuns(j) ==
  /\ jobs[j] \in {"queued", "running"}
  /\ jobs' = [jobs EXCEPT ![j] = IF @ = "queued" THEN "running" ELSE "done"]
  /\ UNCHANGED <<dstat, dExpired, claimer, runRow, pc, result>>

Next ==
  \/ ClaimExpires
  \/ \E j \in JobIds : JobRuns(j)
  \/ \E p \in Procs :
       \/ Arrive(p) \/ Read(p) \/ EarlyLookup(p) \/ Claim(p) \/ CheckRun(p)
       \/ CheckPersisted(p) \/ AcceptPersisted(p) \/ Enqueue(p) \/ EnqueueErr(p)
       \/ LostRun(p) \/ LostPersisted(p) \/ SetAccepted(p) \/ OpenRun(p)
       \/ Crash(p)

Spec == Init /\ [][Next]_vars

\* The commit message / docstring promise: a delivery's work is enqueued at
\* most once -- "reusing a job that did in fact land ... rather than ever
\* duplicating it".
AtMostOneJob == NJobs <= 1

\* "duplicate" / "accepted" answers promise a run exists.
AnswerHasJob == \A p \in Procs : result[p] \in {"accepted", "duplicate"} => AnyJob
=============================================================================
