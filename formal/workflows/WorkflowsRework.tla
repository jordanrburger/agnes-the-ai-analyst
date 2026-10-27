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
  ConfirmAgents,
  FenceResults,
  CarryForward,
  RecoverAccepted,
  Dedupe,
  ReserveKey,
  RepeatOnlyDenial,
  PersistPath,
  AtomicTerminal,
  PersistRetiring,
  ClaimChecksApproved,
  CancelChecked,
  AtomicAdvance,
  SwitchChecked,
  ApproverPinned

Steps == {"r", "p"}
HardMax == MaxRepeats + 1
Its == 0..HardMax
K(i) == IF KeyHasIteration THEN i ELSE 0
Ks == IF KeyHasIteration THEN Its ELSE {0}
StStates == {"none", "pending", "approved", "claimed", "unknown", "recon", "received", "carried",
             "lost", "denied", "unavailable", "expired", "cancelled"}
AgStates == {"none", "running", "stopreq", "stopped", "done"}
Phases == {"run", "retiring", "done", "rejected", "cancelled"}

ASSUME /\ MaxRepeats \in 1..5 /\ MaxCrashes \in Nat

VARIABLES
  it, phase, vd, cancelled, clear, switchOn, apChanged, rejSeen,
  st, apIt, who, esc, rpath, asks, ag,
  sends, acc, bkey, crashes, losses,
  badApproval, rejDispatch, badFence, badStart, badKey, badRepeat, badAdvance,
  badReopen, badResult, badSwitch, badApprover

core == <<it, phase, vd, cancelled, clear, switchOn, apChanged, rejSeen>>
slots == <<st, apIt, who, esc, rpath, asks, ag>>
sent == <<sends, acc, bkey, crashes, losses>>
ghosts == <<badApproval, rejDispatch, badFence, badStart, badKey, badRepeat, badAdvance,
            badReopen, badResult, badSwitch, badApprover>>
vars == <<core, slots, sent, ghosts>>

Cur == K(it)
Unsettled == \E k \in Ks, s \in Steps : st[k][s] \in {"claimed", "unknown", "recon"}
AgentActive == \E k \in Ks : ag[k] \in {"running", "stopreq"}
RepeatPossible == IF Bounded THEN it < MaxRepeats ELSE it < HardMax
Rejecting == IF RepeatOnlyDenial THEN {"denied"} ELSE {"denied", "unavailable", "expired"}
HoldsKey == Dedupe /\ ReserveKey
ApproverBlocked == ApproverPinned /\ apChanged

TypeOK ==
  /\ it \in Its /\ phase \in Phases /\ vd \in BOOLEAN /\ cancelled \in BOOLEAN
  /\ clear \in BOOLEAN /\ switchOn \in BOOLEAN /\ apChanged \in BOOLEAN
  /\ rejSeen \subseteq Its
  /\ st \in [Ks -> [Steps -> StStates]]
  /\ ag \in [Ks -> AgStates]
  /\ who \in [Ks -> {"agent", "person"}]
  /\ esc \in [Ks -> BOOLEAN]
  /\ rpath \in [Ks -> SUBSET {"agent", "person"}]
  /\ sends \in [Steps -> Nat]
  /\ bkey \in {"free", "pending", "final"}

Init ==
  /\ it = 0 /\ phase = "run" /\ vd = FALSE /\ cancelled = FALSE /\ clear = FALSE
  /\ switchOn = TRUE /\ apChanged = FALSE /\ rejSeen = {}
  /\ st = [k \in Ks |-> [s \in Steps |-> "none"]]
  /\ ag = [k \in Ks |-> "none"]
  /\ apIt = [k \in Ks |-> [s \in Steps |-> 0]]
  /\ who = [k \in Ks |-> "agent"]
  /\ esc = [k \in Ks |-> FALSE]
  /\ rpath = [k \in Ks |-> {}]
  /\ asks = [k \in Ks |-> 0]
  /\ sends = [s \in Steps |-> 0] /\ acc = [s \in Steps |-> FALSE]
  /\ bkey = "free" /\ crashes = 0 /\ losses = 0
  /\ badApproval = FALSE /\ rejDispatch = FALSE /\ badFence = FALSE
  /\ badStart = FALSE /\ badKey = FALSE /\ badRepeat = FALSE /\ badAdvance = FALSE
  /\ badReopen = FALSE /\ badResult = FALSE /\ badSwitch = FALSE /\ badApprover = FALSE

-----------------------------------------------------------------------------

Carried(s) ==
  \/ s = "p" /\ CarryForward /\ acc["p"]
  \/ s = "p" /\ HoldsKey /\ bkey = "final"

PlanStep(s) ==
  /\ phase = "run" /\ ~cancelled /\ st[Cur][s] = "none"
  /\ IF Carried(s)
     THEN /\ st' = [st EXCEPT ![Cur][s] = "carried"]
          /\ UNCHANGED <<apIt, who>>
     ELSE /\ st' = [st EXCEPT ![Cur][s] = "pending"]
          /\ apIt' = [apIt EXCEPT ![Cur][s] = it]
          /\ who' = IF s = "r" THEN [who EXCEPT ![Cur] = "agent"] ELSE who
  /\ UNCHANGED <<core, esc, rpath, asks, ag, sent, ghosts>>

AgentPending(k) == st[k]["r"] = "pending" /\ who[k] = "agent"

CanAsk == phase = "run" /\ ~cancelled /\ ~ApproverBlocked

AgentAllow ==
  /\ CanAsk /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "approved"]
  /\ rpath' = [rpath EXCEPT ![Cur] = @ \cup {"agent"}]
  /\ badApprover' = (badApprover \/ apChanged)
  /\ UNCHANGED <<core, apIt, who, esc, ag, sent, badApproval, rejDispatch, badFence, badStart, badKey,
                 badRepeat, badAdvance, badReopen, badResult, badSwitch>>

AgentDeny ==
  /\ CanAsk /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "denied"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, ag, sent, ghosts>>

AgentUnavailable ==
  /\ CanAsk /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ st' = [st EXCEPT ![Cur]["r"] = "unavailable"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, ag, sent, ghosts>>

AgentEscalate ==
  /\ CanAsk /\ AgentPending(Cur)
  /\ asks' = [asks EXCEPT ![Cur] = @ + 1]
  /\ who' = [who EXCEPT ![Cur] = "person"]
  /\ esc' = [esc EXCEPT ![Cur] = TRUE]
  /\ UNCHANGED <<core, st, apIt, rpath, ag, sent, ghosts>>

PersonAnswer(k, s) ==
  /\ st[k][s] = "pending" /\ (s = "p" \/ who[k] = "person")
  /\ \E d \in {"approve", "deny", "expire"} :
       /\ st' = [st EXCEPT ![k][s] = CASE d = "approve" -> "approved"
                                       [] d = "deny" -> "denied"
                                       [] OTHER -> "expired"]
       /\ rpath' = IF d = "approve" /\ s = "r"
                   THEN [rpath EXCEPT ![k] = @ \cup {"person"}] ELSE rpath
  /\ UNCHANGED <<core, apIt, who, esc, asks, ag, sent, ghosts>>

StaleReopen ==
  /\ ~AtomicTerminal
  /\ \E k \in Ks :
       /\ esc[k] /\ who[k] = "person" /\ st[k]["r"] = "denied"
       /\ st' = [st EXCEPT ![k]["r"] = "pending"]
  /\ badReopen' = TRUE
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sent, badApproval, rejDispatch, badFence, badStart,
                 badKey, badRepeat, badAdvance, badResult, badSwitch, badApprover>>

-----------------------------------------------------------------------------

AgentStart ==
  /\ phase = "run" /\ ~cancelled /\ ag[Cur] = "none"
  /\ ag' = [ag EXCEPT ![Cur] = "running"]
  /\ UNCHANGED <<core, st, apIt, who, esc, rpath, asks, sent, ghosts>>

AgentFinish(k) ==
  /\ ag[k] \in {"running", "stopreq"}
  /\ LET live == phase = "run" /\ k = Cur /\ ag[k] = "running"
     IN IF FenceResults /\ ~live
        THEN /\ ag' = [ag EXCEPT ![k] = "stopped"] /\ UNCHANGED badResult
        ELSE /\ ag' = [ag EXCEPT ![k] = "done"] /\ badResult' = (badResult \/ ~live)
  /\ UNCHANGED <<core, st, apIt, who, esc, rpath, asks, sent, badApproval, rejDispatch, badFence, badStart,
                 badKey, badRepeat, badAdvance, badReopen, badSwitch, badApprover>>

AgentStop(k) ==
  /\ phase = "retiring" /\ ag[k] = "running"
  /\ ag' = [ag EXCEPT ![k] = "stopreq"]
  /\ UNCHANGED <<core, st, apIt, who, esc, rpath, asks, sent, ghosts>>

AgentAck(k) ==
  /\ ag[k] = "stopreq"
  /\ ag' = [ag EXCEPT ![k] = "stopped"]
  /\ UNCHANGED <<core, st, apIt, who, esc, rpath, asks, sent, ghosts>>

-----------------------------------------------------------------------------

Claim(k, s) ==
  /\ ~cancelled
  /\ (SwitchChecked => switchOn)
  /\ (ApproverPinned => ~(s = "r" /\ apChanged))
  /\ IF FenceRetired THEN phase = "run" /\ k = Cur ELSE TRUE
  /\ st[k][s] = "approved" \/ (~ClaimChecksApproved /\ st[k][s] = "denied")
  /\ IF s = "p" /\ HoldsKey THEN bkey = "free" ELSE TRUE
  /\ st' = [st EXCEPT ![k][s] = "claimed"]
  /\ sends' = [sends EXCEPT ![s] = @ + 1]
  /\ bkey' = IF s = "p" /\ HoldsKey THEN "pending" ELSE bkey
  /\ badApproval' = (badApproval \/ apIt[k][s] # it)
  /\ rejDispatch' = (rejDispatch \/ st[k][s] = "denied")
  /\ badFence' = (badFence \/ phase # "run" \/ k # Cur \/ Cur \in rejSeen)
  /\ badKey' = (badKey \/ (s = "p" /\ Dedupe /\ \E j \in Ks : st[j]["p"] \in {"claimed", "received"}))
  /\ badSwitch' = (badSwitch \/ ~switchOn)
  /\ badApprover' = (badApprover \/ (s = "r" /\ apChanged /\ "agent" \in rpath[k]))
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, acc, crashes, losses, badStart, badRepeat, badAdvance,
                 badReopen, badResult>>

Receive(k, s) ==
  /\ st[k][s] = "claimed"
  /\ st' = [st EXCEPT ![k][s] = "received"]
  /\ acc' = [acc EXCEPT ![s] = TRUE]
  /\ bkey' = IF s = "p" /\ HoldsKey THEN "final" ELSE bkey
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sends, crashes, losses, ghosts>>

Lose(k, s) ==
  /\ losses < 1 /\ st[k][s] = "claimed"
  /\ st' = [st EXCEPT ![k][s] = "unknown"]
  /\ losses' = losses + 1
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sends, acc, bkey, crashes, ghosts>>

Reconcile(k, s) ==
  /\ st[k][s] = "unknown"
  /\ st' = [st EXCEPT ![k][s] = "recon"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sent, ghosts>>

Recover(k, s) ==
  /\ st[k][s] = "recon"
  /\ IF phase = "retiring" /\ ~RecoverAccepted
     THEN /\ st' = [st EXCEPT ![k][s] = "lost"] /\ UNCHANGED <<acc, bkey>>
     ELSE /\ st' = [st EXCEPT ![k][s] = "received"]
          /\ acc' = [acc EXCEPT ![s] = TRUE]
          /\ bkey' = IF s = "p" /\ HoldsKey THEN "final" ELSE bkey
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sends, crashes, losses, ghosts>>

-----------------------------------------------------------------------------

ObserveReject ==
  /\ phase = "run" /\ ~cancelled
  /\ \E s \in Steps : st[Cur][s] \in Rejecting
  /\ rejSeen' = rejSeen \cup {it}
  /\ IF RepeatPossible
     THEN /\ phase' = "retiring" /\ vd' = FALSE
          /\ badRepeat' = (badRepeat \/ ~(\E s \in Steps : st[Cur][s] = "denied"))
     ELSE /\ phase' = "rejected" /\ UNCHANGED <<vd, badRepeat>>
  /\ UNCHANGED <<it, cancelled, clear, switchOn, apChanged, slots, sent, badApproval, rejDispatch, badFence,
                 badStart, badKey, badAdvance, badReopen, badResult, badSwitch, badApprover>>

EndRejected ==
  /\ RepeatOnlyDenial /\ phase = "run" /\ ~cancelled
  /\ \E s \in Steps : st[Cur][s] \in {"unavailable", "expired"}
  /\ phase' = "rejected"
  /\ UNCHANGED <<it, vd, cancelled, clear, switchOn, apChanged, rejSeen, slots, sent, ghosts>>

Void ==
  /\ phase = "retiring" /\ ~vd
  /\ st' = IF VoidOnRetire
           THEN [st EXCEPT ![Cur] = [s \in Steps |-> IF st[Cur][s] \in {"pending", "approved"}
                                                      THEN "cancelled" ELSE st[Cur][s]]]
           ELSE st
  /\ vd' = TRUE
  /\ UNCHANGED <<it, phase, cancelled, clear, switchOn, apChanged, rejSeen, apIt, who, esc, rpath, asks, ag,
                 sent, ghosts>>

CheckClear ==
  /\ ~AtomicAdvance /\ phase = "retiring" /\ vd /\ ~clear /\ ~cancelled
  /\ clear' = TRUE
  /\ UNCHANGED <<it, phase, vd, cancelled, switchOn, apChanged, rejSeen, slots, sent, ghosts>>

Advance ==
  /\ phase = "retiring" /\ vd /\ it < HardMax
  /\ (DrainBeforeNext => ~Unsettled)
  /\ (ConfirmAgents => ~AgentActive)
  /\ (CancelChecked => IF AtomicAdvance THEN ~cancelled ELSE clear)
  /\ (SwitchChecked => switchOn)
  /\ it' = it + 1 /\ phase' = "run" /\ vd' = FALSE /\ clear' = FALSE
  /\ badStart' = (badStart \/ Unsettled \/ AgentActive)
  /\ badAdvance' = (badAdvance \/ cancelled)
  /\ badSwitch' = (badSwitch \/ ~switchOn)
  /\ UNCHANGED <<cancelled, switchOn, apChanged, rejSeen, slots, sent, badApproval, rejDispatch, badFence,
                 badKey, badRepeat, badReopen, badResult, badApprover>>

Finish ==
  /\ phase = "run" /\ \A s \in Steps : st[Cur][s] \in {"received", "carried"}
  /\ ag[Cur] \in {"none", "done"}
  /\ phase' = "done"
  /\ UNCHANGED <<it, vd, cancelled, clear, switchOn, apChanged, rejSeen, slots, sent, ghosts>>

Finalize ==
  /\ cancelled /\ phase \in {"run", "retiring"}
  /\ phase' = "cancelled"
  /\ UNCHANGED <<it, vd, cancelled, clear, switchOn, apChanged, rejSeen, slots, sent, ghosts>>

InvalidateApproval ==
  /\ ApproverPinned /\ apChanged
  /\ \E k \in Ks : st[k]["r"] = "approved" /\ "agent" \in rpath[k]
       /\ st' = [st EXCEPT ![k]["r"] = "cancelled"]
  /\ UNCHANGED <<core, apIt, who, esc, rpath, asks, ag, sent, ghosts>>

Cancel ==
  /\ ~cancelled
  /\ cancelled' = TRUE
  /\ UNCHANGED <<it, phase, vd, clear, switchOn, apChanged, rejSeen, slots, sent, ghosts>>

SwitchOff ==
  /\ switchOn
  /\ switchOn' = FALSE
  /\ UNCHANGED <<it, phase, vd, cancelled, clear, apChanged, rejSeen, slots, sent, ghosts>>

EditApprover ==
  /\ ~apChanged
  /\ apChanged' = TRUE
  /\ UNCHANGED <<it, phase, vd, cancelled, clear, switchOn, rejSeen, slots, sent, ghosts>>

Crash ==
  /\ ~PersistPath /\ crashes < MaxCrashes
  /\ \E k \in Ks : st[k]["r"] = "pending" /\ who[k] = "person"
  /\ crashes' = crashes + 1
  /\ who' = [k \in Ks |-> IF st[k]["r"] = "pending" /\ who[k] = "person" THEN "agent" ELSE who[k]]
  /\ esc' = [k \in Ks |-> IF st[k]["r"] = "pending" /\ who[k] = "person" THEN FALSE ELSE esc[k]]
  /\ UNCHANGED <<core, st, apIt, rpath, asks, ag, sends, acc, bkey, losses, ghosts>>

CrashRetiring ==
  /\ ~PersistRetiring /\ phase = "retiring" /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ phase' = "run" /\ vd' = FALSE /\ clear' = FALSE
  /\ UNCHANGED <<it, cancelled, switchOn, apChanged, rejSeen, slots, sends, acc, bkey, losses, ghosts>>

RestartRetiring ==
  /\ PersistRetiring /\ phase = "retiring" /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ vd' = FALSE /\ clear' = FALSE
  /\ UNCHANGED <<it, phase, cancelled, switchOn, apChanged, rejSeen, slots, sends, acc, bkey, losses, ghosts>>

-----------------------------------------------------------------------------

Engine ==
  \/ \E s \in Steps : PlanStep(s)
  \/ AgentAllow \/ AgentDeny \/ AgentUnavailable \/ AgentEscalate
  \/ AgentStart \/ StaleReopen
  \/ \E k \in Ks : AgentFinish(k) \/ AgentStop(k) \/ AgentAck(k)
  \/ \E k \in Ks, s \in Steps : Claim(k, s) \/ Receive(k, s) \/ Recover(k, s)
  \/ ObserveReject \/ EndRejected \/ Void \/ CheckClear \/ Advance \/ Finish \/ Finalize \/ InvalidateApproval

Env ==
  \/ \E k \in Ks, s \in Steps : PersonAnswer(k, s) \/ Lose(k, s) \/ Reconcile(k, s)
  \/ Cancel \/ SwitchOff \/ EditApprover \/ Crash \/ CrashRetiring \/ RestartRetiring

Next == Engine \/ Env

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ WF_vars(Engine)

-----------------------------------------------------------------------------

Quiet == ~ENABLED Engine
Terminal == phase \in {"done", "rejected", "cancelled"}
WaitingForPerson ==
  \E k \in Ks, s \in Steps : st[k][s] \in {"pending", "unknown"} /\ (s = "p" \/ who[k] = "person" \/ st[k][s] = "unknown")
Settled == Terminal \/ WaitingForPerson \/ ~switchOn \/ ApproverBlocked

ApprovalBoundToIteration == ~badApproval

RejectedNeverDispatched == ~rejDispatch

ReworkBounded == it <= MaxRepeats

AcceptedNotRedone == sends["p"] <= 1

RetiredIterationFenced == ~badFence

NextIterationAfterDrain == ~badStart

PendingKeyUnique == ~badKey

OnlyDenialRepeats == ~badRepeat

CancelWinsOverRepeat == ~badAdvance

TerminalStageNeverReopened == ~badReopen

AgentResultFenced == ~badResult

SwitchRespected == ~badSwitch

PinnedApproverOnly == ~badApprover

ConditionalPolicySatisfied ==
  /\ \A k \in Ks : asks[k] <= 1
  /\ \A k \in Ks : Cardinality(rpath[k]) <= 1
  /\ \A k \in Ks : st[k]["r"] \in {"claimed", "received"} =>
       (rpath[k] = {"agent"} \/ (rpath[k] = {"person"} /\ esc[k]))

NoSilentStall == Quiet => Settled

RunSettles == <>[](Quiet /\ Settled)
=============================================================================
