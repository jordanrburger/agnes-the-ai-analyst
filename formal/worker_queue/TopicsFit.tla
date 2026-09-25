------------------------------ MODULE TopicsFit ------------------------------
(***************************************************************************)
(* Two executions of the session-topics-fit job racing through             *)
(* SessionTopicsPgRepository.complete_run.                                 *)
(*                                                                         *)
(* Why two executions exist at all: JobQueue.tla, invariant                *)
(* NoConcurrentExec -- a fit whose lease expires (heartbeat outage, paused *)
(* process) is reclaimed by another slot while the first handler thread    *)
(* keeps running (app/worker/runtime.py module docstring). The fixed key   *)
(* FIT_IDEMPOTENCY_KEY (app/worker/kinds_session_topics.py) dedups the      *)
(* ENQUEUE, not the EXECUTION of one job, so nothing else stops it.         *)
(*                                                                         *)
(* Code this models:                                                       *)
(*   app/worker/kinds_session_topics.py run_fit                            *)
(*     topics.start_run(run_id)  -> Start(f): own row 'running', its own   *)
(*                                  (READ COMMITTED) txn; created_at order  *)
(*     topics.complete_run(...)  -> Snap/Decide/Commit(f)                  *)
(*   src/repositories/session_topics_pg.py                                 *)
(*     complete_run      retry loop: a transient error (40001) re-runs     *)
(*                       _complete_run_once from scratch -> Abort(f)       *)
(*     _complete_run_once, one SERIALIZABLE transaction:                   *)
(*       txn snapshot                                     -> Snap(f)       *)
(*       SELECT own created_at, SELECT the 'active' run's created_at;      *)
(*       a newer run is active -> mark self 'superseded'; else             *)
(*       UPDATE .. 'superseded' WHERE status='active', then                *)
(*       UPDATE .. 'active' WHERE id = :run_id           -> Decide(f)      *)
(*       COMMIT                                           -> Commit(f)     *)
(*                                                                         *)
(* SERIALIZABLE (SSI) is abstracted as first-committer-wins: both fits     *)
(* read the status='active' predicate and write run rows, so when the      *)
(* other fit's complete_run commits after this one's snapshot the pair is  *)
(* a read-write cycle and this one fails with 40001 (at the blocked UPDATE *)
(* or at COMMIT -- either way nothing it wrote survives). The retry bound  *)
(* (_COMPLETE_RUN_RETRY_ATTEMPTS) is not modelled: exhausting it raises    *)
(* and leaves the run 'running', which removes behaviours only.            *)
(*                                                                         *)
(* Runs: 0 = the previously active run (present iff HasActive, created     *)
(* first), 1 and 2 = the two racing fits' own runs.                        *)
(*                                                                         *)
(* Pre-fix counterexample (AtMostOneActive, READ COMMITTED, first fit):     *)
(*   1. fit 1 and fit 2 start_run                                          *)
(*   2. both supersede statements snapshot "no active run"                 *)
(*   3. fit 1 activates itself and commits                                 *)
(*   4. fit 2 activates itself and commits -> runs 1 and 2 both 'active'   *)
(* (With an earlier active run the same happens: the second fit's         *)
(* supersede finds run 0 already superseded and still activates itself.)   *)
(* Fixed by #2945: SERIALIZABLE + retry from a fresh                       *)
(* snapshot, and a fit older than the active run records itself            *)
(* 'superseded' instead of replacing it.                                   *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS HasActive

Fits == {1, 2}
Runs == {0, 1, 2}

VARIABLES
  st,       \* committed session_topic_runs.status per run ("absent" = no row)
  created,  \* created_at order of each run (0 = no row yet)
  nextSeq,  \* clock for created_at
  snap,     \* the SERIALIZABLE transaction's snapshot of st
  snapAt,   \* complete_run commits visible when the snapshot was taken
  commits,  \* number of committed complete_run transactions
  pend,     \* the transaction's uncommitted writes: run -> status
  pc

vars == <<st, created, nextSeq, snap, snapAt, commits, pend, pc>>

NoWrites == [r \in Runs |-> "none"]

Init ==
  /\ st = [r \in Runs |-> IF r = 0 /\ HasActive THEN "active" ELSE "absent"]
  /\ created = [r \in Runs |-> IF r = 0 THEN 1 ELSE 0]
  /\ nextSeq = 2
  /\ snap = [f \in Fits |-> st]
  /\ snapAt = [f \in Fits |-> 0]
  /\ commits = 0
  /\ pend = [f \in Fits |-> NoWrites]
  /\ pc = [f \in Fits |-> "start"]

Start(f) ==
  /\ pc[f] = "start"
  /\ st' = [st EXCEPT ![f] = "running"]
  /\ created' = [created EXCEPT ![f] = nextSeq]
  /\ nextSeq' = nextSeq + 1
  /\ pc' = [pc EXCEPT ![f] = "snap"]
  /\ UNCHANGED <<snap, snapAt, commits, pend>>

Snap(f) ==
  /\ pc[f] = "snap"
  /\ snap' = [snap EXCEPT ![f] = st]
  /\ snapAt' = [snapAt EXCEPT ![f] = commits]
  /\ pc' = [pc EXCEPT ![f] = "decide"]
  /\ UNCHANGED <<st, created, nextSeq, commits, pend>>

Decide(f) ==
  /\ pc[f] = "decide"
  /\ LET active == {r \in Runs : snap[f][r] = "active"} IN
       pend' = [pend EXCEPT ![f] =
                  IF \E r \in active : created[r] > created[f]
                    THEN [r \in Runs |-> IF r = f THEN "superseded" ELSE "none"]
                    ELSE [r \in Runs |-> IF r = f THEN "active"
                                         ELSE IF r \in active THEN "superseded"
                                         ELSE "none"]]
  /\ pc' = [pc EXCEPT ![f] = "commit"]
  /\ UNCHANGED <<st, created, nextSeq, snap, snapAt, commits>>

\* 40001: the other fit committed after this snapshot -> retry from scratch.
Abort(f) ==
  /\ pc[f] = "commit" /\ commits > snapAt[f]
  /\ pend' = [pend EXCEPT ![f] = NoWrites]
  /\ pc' = [pc EXCEPT ![f] = "snap"]
  /\ UNCHANGED <<st, created, nextSeq, snap, snapAt, commits>>

Commit(f) ==
  /\ pc[f] = "commit" /\ commits = snapAt[f]
  /\ st' = [r \in Runs |-> IF pend[f][r] # "none" THEN pend[f][r] ELSE st[r]]
  /\ commits' = commits + 1
  /\ pc' = [pc EXCEPT ![f] = "done"]
  /\ UNCHANGED <<created, nextSeq, snap, snapAt, pend>>

Next == \E f \in Fits : Start(f) \/ Snap(f) \/ Decide(f) \/ Abort(f) \/ Commit(f)

Spec == Init /\ [][Next]_vars

\* complete_run's own comment: "two active runs must never coexist".
AtMostOneActive == Cardinality({r \in Runs : st[r] = "active"}) <= 1

\* complete_run's docstring: a stale fit "does not get to supersede" a run
\* that started later -- the active run is never older than a finished fit.
NewestActive == \A a \in Runs, f \in Fits :
  st[a] = "active" /\ pc[f] = "done" => created[a] >= created[f]
=============================================================================
