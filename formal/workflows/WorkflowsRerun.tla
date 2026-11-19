------------------------------ MODULE WorkflowsRerun ------------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS
  Requesters,
  TakeOverByKey,
  CheckInFlight,
  AtomicCreate

Steps == {"a", "b", "c"}
Order == [s \in Steps |-> IF s = "a" THEN 0 ELSE IF s = "b" THEN 1 ELSE 2]
Deps == [s \in Steps |-> IF s = "c" THEN {"a", "b"} ELSE {}]

VARIABLES run, src, flight, applied, reruns, passed, rr

vars == <<run, src, flight, applied, reruns, passed, rr>>

TypeOK ==
  /\ run \in {"running", "failed", "succeeded"}
  /\ src \in [Steps -> {"none", "claimed", "done", "failed", "unknown"}]
  /\ flight \in [Steps -> BOOLEAN]
  /\ applied \in [Steps -> 0..3]
  /\ reruns \in 0..Cardinality(Requesters)
  /\ passed \subseteq Requesters
  /\ rr \in [Steps -> {"none", "taken", "done"}]

Init ==
  /\ run = "running"
  /\ src = [s \in Steps |-> "none"]
  /\ flight = [s \in Steps |-> FALSE]
  /\ applied = [s \in Steps |-> 0]
  /\ reruns = 0
  /\ passed = {}
  /\ rr = [s \in Steps |-> "none"]

Ready(s) == \A d \in Deps[s] : src[d] = "done"

Claim(s) ==
  /\ run = "running" /\ src[s] = "none" /\ Ready(s)
  /\ src' = [src EXCEPT ![s] = "claimed"]
  /\ flight' = [flight EXCEPT ![s] = TRUE]
  /\ UNCHANGED <<run, applied, reruns, passed, rr>>

Land(s) ==
  /\ flight[s]
  /\ flight' = [flight EXCEPT ![s] = FALSE]
  /\ applied' = [applied EXCEPT ![s] = @ + 1]
  /\ src' = IF src[s] = "claimed" THEN [src EXCEPT ![s] = "done"] ELSE src
  /\ run' = IF run = "running" /\ \A t \in Steps : src'[t] = "done" THEN "succeeded" ELSE run
  /\ UNCHANGED <<reruns, passed, rr>>

Fail(s) ==
  /\ run = "running"
  /\ \/ /\ src[s] = "none" /\ Ready(s)
        /\ flight' = flight
     \/ /\ src[s] = "claimed" /\ flight[s]
        /\ flight' = [flight EXCEPT ![s] = FALSE]
  /\ run' = "failed"
  /\ src' = [t \in Steps |-> IF t = s THEN "failed" ELSE IF src[t] = "claimed" THEN "unknown" ELSE src[t]]
  /\ UNCHANGED <<applied, reruns, passed, rr>>

Reconcile(s) ==
  /\ src[s] = "unknown" /\ ~flight[s]
  /\ src' = [src EXCEPT ![s] = IF applied[s] > 0 THEN "done" ELSE "failed"]
  /\ UNCHANGED <<run, flight, applied, reruns, passed, rr>>

InFlight == \E s \in Steps : src[s] \in {"claimed", "unknown"}

FailedOrders == {Order[s] : s \in {t \in Steps : src[t] = "failed"}}

FirstFailed == IF FailedOrders = {} THEN 3 ELSE CHOOSE i \in FailedOrders : \A j \in FailedOrders : i <= j

TakenOver(s) == IF TakeOverByKey THEN src[s] = "done" ELSE Order[s] < FirstFailed

Eligible ==
  /\ run = "failed"
  /\ reruns = 0
  /\ CheckInFlight => ~InFlight

Check(p) ==
  /\ ~AtomicCreate /\ p \notin passed /\ Eligible
  /\ passed' = passed \cup {p}
  /\ UNCHANGED <<run, src, flight, applied, reruns, rr>>

Create(p) ==
  /\ IF AtomicCreate THEN Eligible ELSE p \in passed
  /\ reruns' = reruns + 1
  /\ passed' = passed \ {p}
  /\ UNCHANGED <<run, src, flight, applied, rr>>

RerunStep(s) ==
  /\ reruns > 0 /\ rr[s] = "none"
  /\ \A d \in Deps[s] : rr[d] \in {"taken", "done"}
  /\ IF TakenOver(s)
       THEN /\ rr' = [rr EXCEPT ![s] = "taken"]
            /\ applied' = applied
       ELSE /\ rr' = [rr EXCEPT ![s] = "done"]
            /\ applied' = [applied EXCEPT ![s] = @ + 1]
  /\ UNCHANGED <<run, src, flight, reruns, passed>>

Next ==
  \/ \E s \in Steps : Claim(s) \/ Land(s) \/ Fail(s) \/ Reconcile(s) \/ RerunStep(s)
  \/ \E p \in Requesters : Check(p) \/ Create(p)

Spec == Init /\ [][Next]_vars

NoResend == \A s \in Steps : applied[s] <= 1

OneRerun == reruns <= 1

TakenOverWasDone == \A s \in Steps : rr[s] = "taken" => src[s] = "done"
=============================================================================
