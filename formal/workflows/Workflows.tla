------------------------------- MODULE Workflows -------------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  Workers,
  Cap,
  Keyed,
  Rejectable,
  MaxAttempts,
  MaxCrashes, MaxStalls, MaxLosses, MaxEpoch,
  HumanCancels,
  DryRun,
  EpochCheckLive,
  CancelCheckLive,
  ApprovalOncePerInvocation,
  JoinAll,
  DryRunAdapter,
  ReserveBudget,
  UnkeyedOneAttempt,
  NoAutoRetryUnknown,
  FenceExpiredLease

None == "none"
RunEpoch == 1
Agents == {"a1", "l1", "l2"}
Actions == {"f1", "j"}
Picked == Agents \cup Actions
Invs == Picked \cup {"c"}
Child == {"l1", "l2"}
Approved == {"j"}
Preds(i) ==
  CASE i = "f1" -> {"a1"}
    [] i = "l2" -> {"l1"}
    [] i = "j" -> {"f1", "c"}
    [] OTHER -> {}
Stops == {"blocked", "unknown", "waiting_for_approval"}
States == {"pending", "ready", "running", "succeeded", "failed", "cancelled", "rejected"} \cup Stops

ASSUME /\ Keyed \subseteq Actions /\ Rejectable \subseteq Actions
       /\ Cap \in Nat /\ MaxAttempts \in Nat \ {0} /\ MaxEpoch \in Nat \ {0}

VARIABLES
  st, lease, holder, claim, att, resv,
  up, ext, sends, req, rep,
  appr, apEpoch, consumed, epoch, cancelled,
  reserved, spent, charged,
  wi, wg, wph, wact, wEp, wCan,
  crashes, stalls, losses,
  joinFired, badEpoch, badCancel, expiredWrite,
  wasUnknown, retriedUnknown

ivars == <<st, lease, holder, claim, att, resv>>
nvars == <<up, ext, sends, req, rep>>
avars == <<appr, apEpoch, consumed, epoch, cancelled>>
bvars == <<reserved, spent, charged>>
wvars == <<wi, wg, wph, wact, wEp, wCan>>
fvars == <<crashes, stalls, losses>>
gvars == <<joinFired, badEpoch, badCancel, expiredWrite>>
uvars == <<wasUnknown, retriedUnknown>>
vars == <<ivars, nvars, avars, bvars, wvars, fvars, gvars, uvars>>

TypeOK ==
  /\ st \in [Invs -> States]
  /\ holder \in [Invs -> Workers \cup {None}]
  /\ claim \in [Invs -> {"none", "claimed", "receipt"}]
  /\ resv \in [Invs -> 0..1]
  /\ up \in [Invs -> {None, "accepted", "rejected"}]
  /\ appr \in {None, "pending", "granted", "rejected", "consumed"}
  /\ epoch \in 1..MaxEpoch
  /\ wi \in [Workers -> Picked \cup {None}]
  /\ wph \in [Workers -> {"idle", "start", "call", "reply", "send", "wait"}]
  /\ wact \in [Workers -> 0..1]

Init ==
  /\ st = [i \in Invs |-> "pending"]
  /\ lease = [i \in Invs |-> 0] /\ holder = [i \in Invs |-> None]
  /\ claim = [i \in Invs |-> "none"] /\ att = [i \in Invs |-> 0] /\ resv = [i \in Invs |-> 0]
  /\ up = [i \in Invs |-> None] /\ ext = [i \in Invs |-> 0] /\ sends = [i \in Invs |-> 0]
  /\ req = [i \in Invs |-> 0] /\ rep = [i \in Invs |-> 0]
  /\ appr = None /\ apEpoch = 0 /\ consumed = 0 /\ epoch = RunEpoch /\ cancelled = FALSE
  /\ reserved = 0 /\ spent = 0 /\ charged = 0
  /\ wi = [w \in Workers |-> None] /\ wg = [w \in Workers |-> 0]
  /\ wph = [w \in Workers |-> "idle"] /\ wact = [w \in Workers |-> 0]
  /\ wEp = [w \in Workers |-> 0] /\ wCan = [w \in Workers |-> FALSE]
  /\ crashes = 0 /\ stalls = 0 /\ losses = 0
  /\ joinFired = FALSE /\ badEpoch = FALSE /\ badCancel = FALSE /\ expiredWrite = FALSE
  /\ wasUnknown = [i \in Invs |-> FALSE] /\ retriedUnknown = FALSE

-----------------------------------------------------------------------------

Holds(w) == holder[wi[w]] = w

Fenced(w) == wi[w] # None /\ wg[w] = lease[wi[w]] /\ (FenceExpiredLease => Holds(w))

Persist(w) == expiredWrite' = (expiredWrite \/ ~Holds(w))

gw == <<joinFired, badEpoch, badCancel>>

Idle(w) ==
  /\ wi' = [wi EXCEPT ![w] = None] /\ wg' = [wg EXCEPT ![w] = 0]
  /\ wph' = [wph EXCEPT ![w] = "idle"] /\ wact' = [wact EXCEPT ![w] = 0]
  /\ wEp' = [wEp EXCEPT ![w] = 0] /\ wCan' = [wCan EXCEPT ![w] = FALSE]

Finish(w, i, s) ==
  /\ st' = [st EXCEPT ![i] = s]
  /\ holder' = [holder EXCEPT ![i] = None]
  /\ Idle(w)

Phase(w, p) ==
  /\ wph' = [wph EXCEPT ![w] = p]
  /\ UNCHANGED <<st, holder, wi, wg, wact, wEp, wCan>>

-----------------------------------------------------------------------------

Schedule(i) ==
  /\ st[i] = "pending" /\ ~cancelled
  /\ i \in Child => st["c"] = "running"
  /\ IF JoinAll \/ Cardinality(Preds(i)) < 2
     THEN \A p \in Preds(i) : st[p] = "succeeded"
     ELSE \E p \in Preds(i) : st[p] = "succeeded"
  /\ st' = [st EXCEPT ![i] = CASE i = "c" -> "running"
                               [] i \in Approved -> "waiting_for_approval"
                               [] OTHER -> "ready"]
  /\ IF i \in Approved
     THEN appr' = "pending" /\ apEpoch' = epoch
     ELSE UNCHANGED <<appr, apEpoch>>
  /\ joinFired' = (joinFired \/ Cardinality(Preds(i)) > 1)
  /\ UNCHANGED <<lease, holder, claim, att, resv, nvars, consumed, epoch, cancelled,
                 bvars, wvars, fvars, badEpoch, badCancel, expiredWrite>>

ChildDone ==
  /\ st["c"] = "running" /\ st["l2"] = "succeeded"
  /\ st' = [st EXCEPT !["c"] = "succeeded"]
  /\ UNCHANGED <<lease, holder, claim, att, resv, nvars, avars, bvars, wvars, fvars, gvars>>

Pick(w, i) ==
  /\ wi[w] = None /\ st[i] \in {"ready", "running"} /\ holder[i] = None
  /\ st' = [st EXCEPT ![i] = "running"]
  /\ lease' = [lease EXCEPT ![i] = @ + 1]
  /\ holder' = [holder EXCEPT ![i] = w]
  /\ wi' = [wi EXCEPT ![w] = i] /\ wg' = [wg EXCEPT ![w] = lease[i] + 1]
  /\ wph' = [wph EXCEPT ![w] = "start"]
  /\ wEp' = [wEp EXCEPT ![w] = epoch] /\ wCan' = [wCan EXCEPT ![w] = cancelled]
  /\ UNCHANGED <<claim, att, resv, nvars, avars, bvars, wact, fvars, gvars>>

Abandon(w) ==
  /\ wi[w] # None /\ ~Fenced(w)
  /\ Idle(w)
  /\ UNCHANGED <<ivars, nvars, avars, bvars, fvars, gvars>>

-----------------------------------------------------------------------------

AgentStart(w) ==
  LET i == wi[w]
      sp == spent + resv[i]
      rs == reserved - resv[i]
      verdict ==
        CASE cancelled -> "cancelled"
          [] epoch # RunEpoch -> "blocked"
          [] (IF ReserveBudget THEN rs + sp ELSE sp) + 1 <= Cap -> "reserve"
          [] OTHER -> "blocked"
  IN
  /\ i \in Agents /\ wph[w] = "start" /\ Fenced(w)
  /\ spent' = sp
  /\ reserved' = IF verdict = "reserve" THEN rs + 1 ELSE rs
  /\ resv' = [resv EXCEPT ![i] = IF verdict = "reserve" THEN 1 ELSE 0]
  /\ IF verdict = "reserve"
     THEN Phase(w, "call")
     ELSE Finish(w, i, verdict)
  /\ Persist(w)
  /\ UNCHANGED <<lease, claim, att, nvars, avars, charged, fvars, gw>>

ModelCall(w) ==
  /\ wi[w] \in Agents /\ wph[w] = "call"
  /\ \E a \in 0..1 :
       /\ charged' = charged + a
       /\ wact' = [wact EXCEPT ![w] = a]
  /\ wph' = [wph EXCEPT ![w] = "reply"]
  /\ UNCHANGED <<st, holder, wi, wg, wEp, wCan, lease, claim, att, resv, nvars, avars,
                 reserved, spent, fvars, gvars>>

AgentCommit(w) ==
  LET i == wi[w] IN
  /\ i \in Agents /\ wph[w] = "reply" /\ Fenced(w)
  /\ spent' = spent + wact[w]
  /\ reserved' = reserved - resv[i]
  /\ resv' = [resv EXCEPT ![i] = 0]
  /\ Finish(w, i, "succeeded")
  /\ Persist(w)
  /\ UNCHANGED <<lease, claim, att, nvars, avars, charged, fvars, gw>>

-----------------------------------------------------------------------------

Authorize(w, i, first) ==
  LET can == IF CancelCheckLive THEN cancelled ELSE wCan[w]
      epOk == IF EpochCheckLive THEN epoch = RunEpoch ELSE wEp[w] = RunEpoch
      needAp == i \in Approved /\ (first \/ ~ApprovalOncePerInvocation)
      apOk == ~needAp \/ (/\ appr \in (IF first THEN {"granted"} ELSE {"granted", "consumed"})
                          /\ apEpoch = epoch)
      verdict ==
        CASE can -> IF first THEN "cancelled" ELSE "unknown"
          [] ~epOk -> IF first THEN "blocked" ELSE "unknown"
          [] ~apOk -> "blocked"
          [] DryRun /\ DryRunAdapter -> "dry"
          [] OTHER -> "send"
      ok == verdict \in {"dry", "send"}
  IN
  /\ claim' = IF ok THEN [claim EXCEPT ![i] = IF verdict = "dry" THEN "receipt" ELSE "claimed"] ELSE claim
  /\ att' = IF ok THEN [att EXCEPT ![i] = @ + 1] ELSE att
  /\ consumed' = IF ok /\ needAp THEN consumed + 1 ELSE consumed
  /\ appr' = IF ok /\ needAp THEN "consumed" ELSE appr
  /\ badEpoch' = (badEpoch \/ (ok /\ epoch # RunEpoch))
  /\ badCancel' = (badCancel \/ (ok /\ cancelled))
  /\ IF verdict = "send"
     THEN Phase(w, "send")
     ELSE Finish(w, i, IF verdict = "dry" THEN "succeeded" ELSE verdict)

ActStart(w) ==
  LET i == wi[w] IN
  /\ i \in Actions /\ wph[w] = "start" /\ Fenced(w)
  /\ IF claim[i] = "none"
     THEN Authorize(w, i, TRUE)
     ELSE IF (i \in Keyed \/ ~UnkeyedOneAttempt) /\ att[i] < MaxAttempts
          THEN Authorize(w, i, FALSE)
          ELSE /\ Finish(w, i, "unknown")
               /\ UNCHANGED <<claim, att, consumed, appr, badEpoch, badCancel>>
  /\ Persist(w)
  /\ UNCHANGED <<lease, resv, nvars, apEpoch, epoch, cancelled, bvars, fvars, joinFired>>

Send(w) ==
  LET i == wi[w] IN
  /\ i \in Actions /\ wph[w] = "send"
  /\ req' = [req EXCEPT ![i] = @ + 1]
  /\ sends' = [sends EXCEPT ![i] = @ + 1]
  /\ Phase(w, "wait")
  /\ UNCHANGED <<lease, claim, att, resv, up, ext, rep, avars, bvars, fvars, gvars>>

Accept(i) ==
  /\ req[i] > 0
  /\ req' = [req EXCEPT ![i] = @ - 1]
  /\ rep' = [rep EXCEPT ![i] = @ + 1]
  /\ IF i \in Keyed /\ up[i] # None
     THEN UNCHANGED <<up, ext>>
     ELSE \E d \in (IF i \in Rejectable THEN {"accepted", "rejected"} ELSE {"accepted"}) :
            /\ up' = [up EXCEPT ![i] = d]
            /\ ext' = [ext EXCEPT ![i] = IF d = "accepted" THEN @ + 1 ELSE @]
  /\ UNCHANGED <<ivars, sends, avars, bvars, wvars, fvars, gvars>>

Waiting(i) == {w \in Workers : wi[w] = i /\ wph[w] = "wait"}

RecvReply(w) ==
  LET i == wi[w] IN
  /\ i \in Actions /\ wph[w] = "wait" /\ rep[i] > 0 /\ Fenced(w)
  /\ rep' = [rep EXCEPT ![i] = @ - 1]
  /\ claim' = [claim EXCEPT ![i] = "receipt"]
  /\ Finish(w, i, IF up[i] = "accepted" THEN "succeeded" ELSE "failed")
  /\ Persist(w)
  /\ UNCHANGED <<lease, att, resv, up, ext, sends, req, avars, bvars, fvars, gw>>

Timeout(w) ==
  LET i == wi[w] IN
  /\ i \in Actions /\ wph[w] = "wait" /\ req[i] = 0 /\ rep[i] = 0
  /\ Phase(w, "start")
  /\ UNCHANGED <<lease, claim, att, resv, nvars, avars, bvars, fvars, gvars>>

DropReply(i) ==
  /\ rep[i] > 0 /\ Waiting(i) = {}
  /\ rep' = [rep EXCEPT ![i] = @ - 1]
  /\ UNCHANGED <<ivars, up, ext, sends, req, avars, bvars, wvars, fvars, gvars>>

ExpireDead(i) ==
  /\ holder[i] # None /\ wi[holder[i]] # i
  /\ holder' = [holder EXCEPT ![i] = None]
  /\ UNCHANGED <<st, lease, claim, att, resv, nvars, avars, bvars, wvars, fvars, gvars>>

RetryUnknown(i) ==
  /\ ~NoAutoRetryUnknown /\ i \in Actions /\ st[i] = "unknown" /\ ~cancelled /\ sends[i] < 2
  /\ st' = [st EXCEPT ![i] = "ready"]
  /\ claim' = [claim EXCEPT ![i] = "none"]
  /\ att' = [att EXCEPT ![i] = 0]
  /\ UNCHANGED <<lease, holder, resv, nvars, avars, bvars, wvars, fvars, gvars>>

-----------------------------------------------------------------------------

Approve ==
  /\ appr = "pending" /\ st["j"] = "waiting_for_approval"
  /\ appr' = "granted"
  /\ st' = [st EXCEPT !["j"] = "ready"]
  /\ UNCHANGED <<lease, holder, claim, att, resv, nvars, apEpoch, consumed, epoch, cancelled,
                 bvars, wvars, fvars, gvars>>

RejectApproval ==
  /\ appr = "pending" /\ st["j"] = "waiting_for_approval"
  /\ appr' = "rejected"
  /\ st' = [st EXCEPT !["j"] = "rejected"]
  /\ UNCHANGED <<lease, holder, claim, att, resv, nvars, apEpoch, consumed, epoch, cancelled,
                 bvars, wvars, fvars, gvars>>

Cancel ==
  /\ HumanCancels /\ ~cancelled
  /\ cancelled' = TRUE
  /\ st' = [i \in Invs |->
              IF st[i] \in {"pending", "ready", "waiting_for_approval"} \/ (i = "c" /\ st[i] = "running")
              THEN "cancelled" ELSE st[i]]
  /\ UNCHANGED <<lease, holder, claim, att, resv, nvars, appr, apEpoch, consumed, epoch,
                 bvars, wvars, fvars, gvars>>

Handover ==
  /\ epoch < MaxEpoch
  /\ epoch' = epoch + 1
  /\ UNCHANGED <<ivars, nvars, appr, apEpoch, consumed, cancelled, bvars, wvars, fvars, gvars>>

Crash(w) ==
  /\ wi[w] # None /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ Idle(w)
  /\ UNCHANGED <<ivars, nvars, avars, bvars, stalls, losses, gvars>>

Stall(i) ==
  /\ holder[i] # None /\ wi[holder[i]] = i /\ stalls < MaxStalls
  /\ stalls' = stalls + 1
  /\ holder' = [holder EXCEPT ![i] = None]
  /\ UNCHANGED <<st, lease, claim, att, resv, nvars, avars, bvars, wvars, crashes, losses, gvars>>

LoseRequest(i) ==
  /\ req[i] > 0 /\ losses < MaxLosses
  /\ losses' = losses + 1
  /\ req' = [req EXCEPT ![i] = @ - 1]
  /\ UNCHANGED <<ivars, up, ext, sends, rep, avars, bvars, wvars, crashes, stalls, gvars>>

LoseReply(i) ==
  /\ rep[i] > 0 /\ losses < MaxLosses
  /\ losses' = losses + 1
  /\ rep' = [rep EXCEPT ![i] = @ - 1]
  /\ UNCHANGED <<ivars, up, ext, sends, req, avars, bvars, wvars, crashes, stalls, gvars>>

-----------------------------------------------------------------------------

Ghosts ==
  /\ wasUnknown' = [i \in Invs |-> wasUnknown[i] \/ st'[i] = "unknown"]
  /\ retriedUnknown' = (retriedUnknown \/ \E i \in Actions : wasUnknown[i] /\ att'[i] > att[i])

Engine ==
  \/ ChildDone
  \/ \E i \in Invs : Schedule(i) \/ Accept(i) \/ DropReply(i) \/ ExpireDead(i) \/ RetryUnknown(i)
  \/ \E w \in Workers :
       \/ \E i \in Picked : Pick(w, i)
       \/ AgentStart(w) \/ ModelCall(w) \/ AgentCommit(w)
       \/ ActStart(w) \/ Send(w) \/ RecvReply(w) \/ Timeout(w) \/ Abandon(w)

Env ==
  \/ Approve \/ RejectApproval \/ Cancel \/ Handover
  \/ \E w \in Workers : Crash(w)
  \/ \E i \in Invs : Stall(i) \/ LoseRequest(i) \/ LoseReply(i)

EngineStep == Engine /\ Ghosts

Next == (Engine \/ Env) /\ Ghosts

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ WF_vars(EngineStep)

-----------------------------------------------------------------------------

Quiet == ~ENABLED EngineStep

Terminal ==
  \/ st["j"] \in {"succeeded", "rejected"}
  \/ cancelled
  \/ \E i \in Invs : st[i] = "failed"

ActionableStop == \E i \in Invs : st[i] \in Stops

Settled == Terminal \/ ActionableStop

NoDuplicateDispatch ==
  /\ \A i \in Actions : ext[i] <= 1
  /\ \A i \in Actions \ Keyed : sends[i] <= 1

NoDispatchStaleEpoch == ~badEpoch

NoDispatchAfterCancel == ~badCancel

ApprovalConsumedOnce == consumed <= 1

JoinOnlyOnAllSuccess == joinFired => \A p \in Preds("j") : st[p] = "succeeded"

DryRunNoEffects == DryRun => \A i \in Actions : sends[i] = 0 /\ ext[i] = 0

BudgetConservation == reserved + spent <= Cap /\ charged <= reserved + spent

UnknownNeverRetried == ~retriedUnknown

NoWriteFromExpiredLease == ~expiredWrite

NoSilentStall == Quiet => Settled

RunSettles == <>[](Quiet /\ Settled)

Sym == Permutations(Workers)
=============================================================================
