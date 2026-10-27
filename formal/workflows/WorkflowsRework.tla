------------------------------ MODULE WorkflowsRework ------------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  MaxRepeats,
  MaxCrashes,
  Bounded,
  KeyHasIteration,
  VoidOnRetire,
  FenceRetired,
  DrainBeforeNext,
  CarryForward,
  Dedupe,
  ReserveKey,
  RepeatOnlyDenial,
  PersistPath,
  ClaimChecksApproved,
  CancelChecked

Steps == {"r", "p"}
HardMax == MaxRepeats + 1
Its == 0..HardMax
K(i) == IF KeyHasIteration THEN i ELSE 0
Ks == IF KeyHasIteration THEN Its ELSE {0}
StStates == {"none", "pending", "approved", "claimed", "received", "carried",
             "denied", "unavailable", "expired", "cancelled"}
Phases == {"run", "retiring", "done", "rejected", "cancelled"}

ASSUME /\ MaxRepeats \in 1..5 /\ MaxCrashes \in Nat

VARIABLES
  it, phase, vd, cancelled,
  st, apIt, who, esc, rpath, asks,
  sends, acc, bkey, crashes,
  badApproval, rejDispatch, badFence, badStart, badKey, badRepeat, badAdvance

core == <<it, phase, vd, cancelled>>
slots == <<st, apIt, who, esc, rpath, asks>>
sent == <<sends, acc, bkey, crashes>>
ghosts == <<badApproval, rejDispatch, badFence, badStart, badKey, badRepeat, badAdvance>>
vars == <<core, slots, sent, ghosts>>

Cur == K(it)
AnyClaimed == \E k \in Ks, s \in Steps : st[k][s] = "claimed"
RepeatPossible == IF Bounded THEN it < MaxRepeats ELSE it < HardMax
Rejecting == IF RepeatOnlyDenial THEN {"denied"} ELSE {"denied", "unavailable", "expired"}
HoldsKey == Dedupe /\ ReserveKey

TypeOK ==
  /\ it \in Its /\ phase \in Phases /\ vd \in BOOLEAN /\ cancelled \in BOOLEAN
  /\ st \in [Ks -> [Steps -> StStates]]
  /\ who \in [Ks -> {"agent", "person"}]
  /\ esc \in [Ks -> BOOLEAN]
  /\ rpath \in [Ks -> SUBSET {"agent", "person"}]
  /\ sends \in [Steps -> Nat]
  /\ bkey \in {"free", "pending", "final"}

Init ==
  /\ it = 0 /\ phase = "run" /\ vd = FALSE /\ cancelled = FALSE
  /\ st = [k \in Ks |-> [s \in Steps |-> "none"]]
  /\ apIt = [k \in Ks |-> [s \in Steps |-> 0]]
  /\ who = [k \in Ks |-> "agent"]
  /\ esc = [k \in Ks |-> FALSE]
  /\ rpath = [k \in Ks |-> {}]
  /\ asks = [k \in Ks |-> 0]
  /\ sends = [s \in Steps |-> 0] /\ acc = [s \in Steps |-> FALSE]
  /\ bkey = "free" /\ crashes = 0
  /\ badApproval = FALSE /\ rejDispatch = FALSE /\ badFence = FALSE
  /\ badStart = FALSE /\ badKey = FALSE /\ badRepeat = FALSE /\ badAdvance = FALSE

-----------------------------------------------------------------------------

Carried(s) ==
  \/ s = "p" /\ CarryForward /\ acc["p"]
  \/ s = "p" /\ HoldsKey /\ bkey = "final"

PlanStep(s) ==
  /\ phase = "run" /\ ~cancelled /\ st[Cur][s] = "none"
  /\ IF Carried(s)
     THEN /\ st' = [st EXCEPT ![Cur][s] = "carried"]
          /\ UNCHANGED <<apIt, who, esc, rpath, asks>>
     ELSE /\ st' = [st EXCEPT ![Cur][s] = "pending"]
          /\ apIt' = [apIt EXCEPT ![Cur][s] = it]
          /\ who' = IF s = "r" THEN [who EXCEPT ![Cur] = "agent"] ELSE who
          /\ UNCHANGED <<esc, rpath, asks>>
  /\ UNCHANGED <<core, sent, ghosts>>

AgentPending(k) == st[k]["r"] = "pending" /\ who[k] = "agent"

AgentAllow ==
  /\ phase = "run" /\ ~cancelled /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "approved"]
  /\ rpath' = [rpath EXCEPT ![Cur] = @ \cup {"agent"}]
  /\ UNCHANGED <<core, apIt, who, esc, sent, ghosts>>

AgentDeny ==
  /\ phase = "run" /\ ~cancelled /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "denied"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, sent, ghosts>>

AgentUnavailable ==
  /\ phase = "run" /\ ~cancelled /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "unavailable"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, sent, ghosts>>

AgentEscalate ==
  /\ phase = "run" /\ ~cancelled /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ who' = [who EXCEPT ![Cur] = "person"]
  /\ esc' = [esc EXCEPT ![Cur] = TRUE]
  /\ UNCHANGED <<core, st, apIt, rpath, sent, ghosts>>

PersonAnswer(k, s) ==
  /\ st[k][s] = "pending" /\ (s = "p" \/ who[k] = "person")
  /\ \E d \in {"approve", "deny", "expire"} :
       /\ st' = [st EXCEPT ![k][s] = CASE d = "approve" -> "approved"
                                       [] d = "deny" -> "denied"
                                       [] OTHER -> "expired"]
       /\ rpath' = IF d = "approve" /\ s = "r"
                   THEN [rpath EXCEPT ![k] = @ \cup {"person"}] ELSE rpath
  /\ UNCHANGED <<core, apIt, who, esc, asks, sent, ghosts>>

-----------------------------------------------------------------------------

Claim(k, s) ==
  /\ ~cancelled
  /\ IF FenceRetired THEN phase = "run" /\ k = Cur ELSE TRUE
  /\ st[k][s] = "approved" \/ (~ClaimChecksApproved /\ st[k][s] = "denied")
  /\ IF s = "p" /\ HoldsKey THEN bkey = "free" ELSE TRUE
  /\ st' = [st EXCEPT ![k][s] = "claimed"]
  /\ sends' = [sends EXCEPT ![s] = @ + 1]
  /\ bkey' = IF s = "p" /\ HoldsKey THEN "pending" ELSE bkey
  /\ badApproval' = (badApproval \/ apIt[k][s] # it)
  /\ rejDispatch' = (rejDispatch \/ st[k][s] = "denied")
  /\ badFence' = (badFence \/ phase # "run" \/ k # Cur)
  /\ badKey' = (badKey \/ (s = "p" /\ Dedupe /\ \E j \in Ks : st[j]["p"] \in {"claimed", "received"}))
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, acc, crashes, badStart, badRepeat, badAdvance>>

Receive(k, s) ==
  /\ st[k][s] = "claimed"
  /\ st' = [st EXCEPT ![k][s] = "received"]
  /\ acc' = [acc EXCEPT ![s] = TRUE]
  /\ bkey' = IF s = "p" /\ HoldsKey THEN "final" ELSE bkey
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, sends, crashes, ghosts>>

-----------------------------------------------------------------------------

ObserveReject ==
  /\ phase = "run" /\ ~cancelled
  /\ \E s \in Steps : st[Cur][s] \in Rejecting
  /\ IF RepeatPossible
     THEN /\ phase' = "retiring" /\ vd' = FALSE
          /\ badRepeat' = (badRepeat \/ ~(\E s \in Steps : st[Cur][s] = "denied"))
     ELSE /\ phase' = "rejected" /\ UNCHANGED <<vd, badRepeat>>
  /\ UNCHANGED <<it, cancelled, slots, sent, badApproval, rejDispatch, badFence, badStart, badKey, badAdvance>>

EndRejected ==
  /\ RepeatOnlyDenial /\ phase = "run" /\ ~cancelled
  /\ \E s \in Steps : st[Cur][s] \in {"unavailable", "expired"}
  /\ phase' = "rejected"
  /\ UNCHANGED <<it, vd, cancelled, slots, sent, ghosts>>

Void ==
  /\ phase = "retiring" /\ ~vd
  /\ st' = IF VoidOnRetire
           THEN [st EXCEPT ![Cur] = [s \in Steps |-> IF st[Cur][s] \in {"pending", "approved"}
                                                      THEN "cancelled" ELSE st[Cur][s]]]
           ELSE st
  /\ vd' = TRUE
  /\ UNCHANGED <<it, phase, cancelled, apIt, who, esc, rpath, asks, sent, ghosts>>

Advance ==
  /\ phase = "retiring" /\ vd /\ it < HardMax
  /\ (DrainBeforeNext => ~AnyClaimed)
  /\ (CancelChecked => ~cancelled)
  /\ it' = it + 1 /\ phase' = "run" /\ vd' = FALSE
  /\ badStart' = (badStart \/ AnyClaimed)
  /\ badAdvance' = (badAdvance \/ cancelled)
  /\ UNCHANGED <<cancelled, slots, sent, badApproval, rejDispatch, badFence, badKey, badRepeat>>

Finish ==
  /\ phase = "run" /\ \A s \in Steps : st[Cur][s] \in {"received", "carried"}
  /\ phase' = "done"
  /\ UNCHANGED <<it, vd, cancelled, slots, sent, ghosts>>

Finalize ==
  /\ cancelled /\ phase \in {"run", "retiring"}
  /\ phase' = "cancelled"
  /\ UNCHANGED <<it, vd, cancelled, slots, sent, ghosts>>

Cancel ==
  /\ ~cancelled
  /\ cancelled' = TRUE
  /\ UNCHANGED <<it, phase, vd, slots, sent, ghosts>>

Crash ==
  /\ ~PersistPath /\ crashes < MaxCrashes
  /\ \E k \in Ks : st[k]["r"] = "pending" /\ who[k] = "person"
  /\ crashes' = crashes + 1
  /\ who' = [k \in Ks |-> IF st[k]["r"] = "pending" /\ who[k] = "person" THEN "agent" ELSE who[k]]
  /\ esc' = [k \in Ks |-> IF st[k]["r"] = "pending" /\ who[k] = "person" THEN FALSE ELSE esc[k]]
  /\ UNCHANGED <<core, st, apIt, rpath, asks, sends, acc, bkey, ghosts>>

-----------------------------------------------------------------------------

Engine ==
  \/ \E s \in Steps : PlanStep(s)
  \/ AgentAllow \/ AgentDeny \/ AgentUnavailable \/ AgentEscalate
  \/ \E k \in Ks, s \in Steps : Claim(k, s) \/ Receive(k, s)
  \/ ObserveReject \/ EndRejected \/ Void \/ Advance \/ Finish \/ Finalize

Env ==
  \/ \E k \in Ks, s \in Steps : PersonAnswer(k, s)
  \/ Cancel \/ Crash

Next == Engine \/ Env

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ WF_vars(Engine)

-----------------------------------------------------------------------------

Quiet == ~ENABLED Engine
Terminal == phase \in {"done", "rejected", "cancelled"}
WaitingForPerson == \E k \in Ks, s \in Steps : st[k][s] = "pending" /\ (s = "p" \/ who[k] = "person")
Settled == Terminal \/ WaitingForPerson

ApprovalBoundToIteration == ~badApproval

RejectedNeverDispatched == ~rejDispatch

ReworkBounded == it <= MaxRepeats

AcceptedNotRedone == sends["p"] <= 1

RetiredIterationFenced == ~badFence

NextIterationAfterDrain == ~badStart

PendingKeyUnique == ~badKey

OnlyDenialRepeats == ~badRepeat

CancelWinsOverRepeat == ~badAdvance

ConditionalPolicySatisfied ==
  /\ \A k \in Ks : asks[k] <= 1
  /\ \A k \in Ks : Cardinality(rpath[k]) <= 1
  /\ \A k \in Ks : st[k]["r"] \in {"claimed", "received"} =>
       (rpath[k] = {"agent"} \/ (rpath[k] = {"person"} /\ esc[k]))

NoSilentStall == Quiet => Settled

RunSettles == <>[](Quiet /\ Settled)
=============================================================================
