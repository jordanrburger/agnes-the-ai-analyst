------------------------------ MODULE JobQueue ------------------------------
(***************************************************************************)
(* The durable `jobs` queue and the worker lane slots that drain it.        *)
(*                                                                         *)
(* Code this models (Postgres backend, the canonical one):                  *)
(*   src/repositories/jobs_pg.py                                           *)
(*     enqueue        -> Enqueue(j)   one INSERT .. ON CONFLICT DO NOTHING  *)
(*                                    on the partial unique index           *)
(*                                    idx_jobs_idem (queued|running only)   *)
(*     claim_next     -> Claim(w, j)  one WITH .. FOR UPDATE SKIP LOCKED    *)
(*                                    UPDATE (atomic); mints a fresh token   *)
(*     heartbeat      -> Heartbeat(w) UPDATE .. WHERE lease_token = :t AND  *)
(*                                    status = 'running'                    *)
(*     complete       -> Complete(w)  same token-guarded UPDATE             *)
(*     fail           -> Fail(w)      SELECT attempts then token-guarded    *)
(*                                    UPDATE (the guard re-checks, so the   *)
(*                                    read-then-write is safe; modelled as  *)
(*                                    one step)                             *)
(*     cancel         -> Cancel(j)    lease-agnostic UPDATE                 *)
(*     reap_exhausted -> Reap(j)      lease-agnostic UPDATE                 *)
(*   app/worker/runtime.py                                                 *)
(*     _lane_slot / _run_one -> pc[w]: idle -> exec -> fin_ok|fin_err       *)
(*     _heartbeat_loop       -> Heartbeat(w) (may silently stop: not fair)  *)
(*     handler thread        -> HandlerOk / HandlerErr (never cancelled:    *)
(*                              it keeps running after its lease is lost)   *)
(*     process kill / crash  -> Crash(w) (thread gone, lease left as is)    *)
(*                                                                         *)
(* Abstractions:                                                           *)
(*   - Time is abstract. leaseLive[j] = "lease_expires_at > now". Expire(j) *)
(*     may fire at any moment a job is running: heartbeats that fail        *)
(*     transiently for a lease period, a paused process, a stalled event    *)
(*     loop, or wall-clock skew between workers all look the same.          *)
(*   - run_after / retry delay is abstracted away (a requeued job is        *)
(*     eventually due).                                                     *)
(*   - All jobs share ONE idempotency key (worst case for dedup); jobs      *)
(*     without a key never conflict and are not interesting here.           *)
(*   - The kind retries (retry_in_seconds not None); a no-retry kind only   *)
(*     removes behaviours.                                                  *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Workers, Jobs, MaxAttempts, MaxCrashes

VARIABLES
  status,     \* jobs.status            ("none" = row not inserted yet)
  attempts,   \* jobs.attempts
  tok,        \* jobs.lease_token       (0 = NULL)
  leaseLive,  \* jobs.lease_expires_at > now
  nextTok,    \* uuid4 source
  pc,         \* lane slot program counter
  wjob,       \* job the slot claimed
  wtok,       \* lease token the slot holds
  crashes,    \* crash budget used
  commitTok   \* ghost: lease token whose complete() made the job 'done'

vars == <<status, attempts, tok, leaseLive, nextTok, pc, wjob, wtok, crashes, commitTok>>

Live(j) == status[j] \in {"queued", "running"}
Terminal(j) == status[j] \in {"done", "failed"}

Init ==
  /\ status = [j \in Jobs |-> "none"]
  /\ attempts = [j \in Jobs |-> 0]
  /\ tok = [j \in Jobs |-> 0]
  /\ leaseLive = [j \in Jobs |-> FALSE]
  /\ nextTok = 1
  /\ pc = [w \in Workers |-> "idle"]
  /\ wjob = [w \in Workers |-> CHOOSE j \in Jobs : TRUE]
  /\ wtok = [w \in Workers |-> 0]
  /\ crashes = 0
  /\ commitTok = [j \in Jobs |-> 0]

\* enqueue(): the INSERT wins only if no queued/running row holds the key.
\* A losing INSERT returns the existing row (dedup) and changes nothing.
Enqueue(j) ==
  /\ status[j] = "none"
  /\ \A k \in Jobs : ~Live(k)
  /\ status' = [status EXCEPT ![j] = "queued"]
  /\ UNCHANGED <<attempts, tok, leaseLive, nextTok, pc, wjob, wtok, crashes, commitTok>>

\* claim_next(): queued, or running with an expired lease and attempts left.
Claimable(j) ==
  \/ status[j] = "queued"
  \/ status[j] = "running" /\ ~leaseLive[j] /\ attempts[j] < MaxAttempts

Claim(w, j) ==
  /\ pc[w] = "idle"
  /\ Claimable(j)
  /\ status' = [status EXCEPT ![j] = "running"]
  /\ attempts' = [attempts EXCEPT ![j] = @ + 1]
  /\ tok' = [tok EXCEPT ![j] = nextTok]
  /\ leaseLive' = [leaseLive EXCEPT ![j] = TRUE]
  /\ nextTok' = nextTok + 1
  /\ pc' = [pc EXCEPT ![w] = "exec"]
  /\ wjob' = [wjob EXCEPT ![w] = j]
  /\ wtok' = [wtok EXCEPT ![w] = nextTok]
  /\ UNCHANGED <<crashes, commitTok>>

Expire(j) ==
  /\ status[j] = "running" /\ leaseLive[j]
  /\ leaseLive' = [leaseLive EXCEPT ![j] = FALSE]
  /\ UNCHANGED <<status, attempts, tok, nextTok, pc, wjob, wtok, crashes, commitTok>>

\* heartbeat(): no expiry check in the WHERE clause, only the token.
Heartbeat(w) ==
  LET j == wjob[w] IN
  /\ pc[w] = "exec"
  /\ status[j] = "running" /\ tok[j] = wtok[w]
  /\ ~leaseLive[j]
  /\ leaseLive' = [leaseLive EXCEPT ![j] = TRUE]
  /\ UNCHANGED <<status, attempts, tok, nextTok, pc, wjob, wtok, crashes, commitTok>>

HandlerOk(w) ==
  /\ pc[w] = "exec"
  /\ pc' = [pc EXCEPT ![w] = "fin_ok"]
  /\ UNCHANGED <<status, attempts, tok, leaseLive, nextTok, wjob, wtok, crashes, commitTok>>

HandlerErr(w) ==
  /\ pc[w] = "exec"
  /\ pc' = [pc EXCEPT ![w] = "fin_err"]
  /\ UNCHANGED <<status, attempts, tok, leaseLive, nextTok, wjob, wtok, crashes, commitTok>>

Owns(w) == status[wjob[w]] = "running" /\ tok[wjob[w]] = wtok[w]

Complete(w) ==
  LET j == wjob[w] IN
  /\ pc[w] = "fin_ok"
  /\ IF Owns(w)
       THEN /\ status' = [status EXCEPT ![j] = "done"]
            /\ leaseLive' = [leaseLive EXCEPT ![j] = FALSE]
            /\ commitTok' = [commitTok EXCEPT ![j] = wtok[w]]
       ELSE UNCHANGED <<status, leaseLive, commitTok>>   \* stale-lease no-op
  /\ pc' = [pc EXCEPT ![w] = "idle"]
  /\ UNCHANGED <<attempts, tok, nextTok, wjob, wtok, crashes>>

Fail(w) ==
  LET j == wjob[w] IN
  /\ pc[w] = "fin_err"
  /\ IF Owns(w)
       THEN IF attempts[j] < MaxAttempts
              THEN /\ status' = [status EXCEPT ![j] = "queued"]
                   /\ tok' = [tok EXCEPT ![j] = 0]
              ELSE /\ status' = [status EXCEPT ![j] = "failed"]
                   /\ UNCHANGED tok
       ELSE UNCHANGED <<status, tok>>
  /\ leaseLive' = [leaseLive EXCEPT ![j] = IF Owns(w) THEN FALSE ELSE @]
  /\ pc' = [pc EXCEPT ![w] = "idle"]
  /\ UNCHANGED <<attempts, nextTok, wjob, wtok, crashes, commitTok>>

Crash(w) ==
  /\ crashes < MaxCrashes
  /\ pc[w] # "idle"
  /\ pc' = [pc EXCEPT ![w] = "idle"]
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<status, attempts, tok, leaseLive, nextTok, wjob, wtok, commitTok>>

Reap(j) ==
  /\ status[j] = "running" /\ ~leaseLive[j] /\ attempts[j] >= MaxAttempts
  /\ status' = [status EXCEPT ![j] = "failed"]
  /\ UNCHANGED <<attempts, tok, leaseLive, nextTok, pc, wjob, wtok, crashes, commitTok>>

Cancel(j) ==
  /\ Live(j)
  /\ status' = [status EXCEPT ![j] = "failed"]
  /\ tok' = [tok EXCEPT ![j] = 0]
  /\ leaseLive' = [leaseLive EXCEPT ![j] = FALSE]
  /\ UNCHANGED <<attempts, nextTok, pc, wjob, wtok, crashes, commitTok>>

Next ==
  \/ \E j \in Jobs : Enqueue(j) \/ Expire(j) \/ Reap(j) \/ Cancel(j)
  \/ \E w \in Workers, j \in Jobs : Claim(w, j)
  \/ \E w \in Workers : Heartbeat(w) \/ HandlerOk(w) \/ HandlerErr(w)
                        \/ Complete(w) \/ Fail(w) \/ Crash(w)

Fairness ==
  /\ \A j \in Jobs : WF_vars(Expire(j)) /\ WF_vars(Reap(j))
  /\ \A w \in Workers, j \in Jobs : WF_vars(Claim(w, j))
  /\ \A w \in Workers : WF_vars(HandlerOk(w) \/ HandlerErr(w))
                       /\ WF_vars(Complete(w)) /\ WF_vars(Fail(w))

Spec == Init /\ [][Next]_vars /\ Fairness

-----------------------------------------------------------------------------
TypeOK ==
  /\ status \in [Jobs -> {"none", "queued", "running", "done", "failed"}]
  /\ attempts \in [Jobs -> 0..MaxAttempts]
  /\ pc \in [Workers -> {"idle", "exec", "fin_ok", "fin_err"}]

\* One idempotency key -> at most one live (queued|running) job.
IdemAtMostOneLive == Cardinality({j \in Jobs : Live(j)}) <= 1

\* Fencing: a job reaches 'done' only through the claim that currently owns
\* it, never through a stale claimant whose lease was taken over.
FencedCommit == \A j \in Jobs : status[j] = "done" => commitTok[j] = tok[j]

\* attempts never exceeds max_attempts (reclaim and requeue both check it).
AttemptsBounded == \A j \in Jobs : attempts[j] <= MaxAttempts

\* NOT promised by the code (runtime.py docstring: the handler thread of a
\* reclaimed job keeps running). Checked separately to get the trace that
\* every handler with side effects outside the jobs row must survive.
NoConcurrentExec ==
  \A j \in Jobs : Cardinality({w \in Workers : pc[w] = "exec" /\ wjob[w] = j}) <= 1

\* Liveness: an enqueued job is never lost -- it reaches a terminal state.
NeverLost == \A j \in Jobs : Live(j) ~> Terminal(j)
=============================================================================
