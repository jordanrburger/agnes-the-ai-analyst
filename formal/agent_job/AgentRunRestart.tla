---------------------------- MODULE AgentRunRestart ----------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  Procs,
  N,
  Tools,
  Keyed,
  SandboxTools,
  MaxCrashes, MaxSigterms, MaxResumes,
  SuspendOnDrain,
  ResumeFromCrash,
  LiveAdopt,
  RuntimeResumes,
  KillBeforeRespawn,
  FenceLifecycle,
  ResumeFromScratch,
  ToolIntentFirst,
  FenceWrites,
  UnknownPolicy,
  BlockAfterUnknown,
  TransportErrorIsUnknown,
  BudgetResetsOnProgress,
  LeaseLoss

ASSUME /\ Tools \subseteq 1..(N - 1) /\ Keyed \subseteq Tools
       /\ SandboxTools \subseteq Tools \ Keyed
       /\ UnknownPolicy \in {"replay", "verify", "repeat"}

None == "none"
Steps == 1..N

VARIABLES
  bind, gen, owner, live,
  cp, ledger, outc,
  proc,
  rdr, gg,
  rl, gw, ex, es, eg, rc,
  rlv,
  sc,
  inflight, dup, landed, ext,
  stuck, noProg,
  crashes, sigterms,
  staleWrite

bvars == <<bind, gen, owner, live>>
dvars == <<cp, ledger, outc>>
rvars == <<rl, gw, ex, es, eg, rc, rlv>>
wvars == <<inflight, dup, landed, ext>>
cvars == <<stuck, noProg, crashes, sigterms, staleWrite>>
gvars == <<rdr, gg, sc>>
vars == <<bvars, dvars, proc, gvars, rvars, wvars, cvars>>

TypeOK ==
  /\ bind \in {"queued", "running", "suspended", "done", "failed"}
  /\ owner \in Procs \cup {None}
  /\ cp \in 0..N
  /\ ledger \in [Steps -> {"none", "started", "unknown", "absent", "done", "reported"}]
  /\ outc \in {None, "answer", "interrupted"}
  /\ proc \in [Procs -> {"up", "draining", "down"}]
  /\ rl \in [Procs -> {"none", "run", "paused", "dead"}]
  /\ gw \in [Procs -> Procs \cup {None}]
  /\ ex \in [Procs -> {"idle", "llm", "tool", "wire", "lost", "tool_done"}]
  /\ es \in [Procs -> Steps]
  /\ inflight \in [Steps -> 0..2] /\ dup \in [Steps -> 0..1]

Init ==
  /\ bind = "queued" /\ gen = 0 /\ owner = None /\ live = FALSE
  /\ cp = 0 /\ ledger = [s \in Steps |-> "none"] /\ outc = None
  /\ proc = [p \in Procs |-> "up"]
  /\ rdr = [p \in Procs |-> None] /\ gg = [p \in Procs |-> 0] /\ sc = [p \in Procs |-> 0]
  /\ rl = [r \in Procs |-> "none"]
  /\ gw = [r \in Procs |-> None]
  /\ ex = [r \in Procs |-> "idle"]
  /\ es = [r \in Procs |-> 1]
  /\ eg = [r \in Procs |-> 0]
  /\ rc = [r \in Procs |-> 0]
  /\ rlv = [r \in Procs |-> [s \in Steps |-> "none"]]
  /\ inflight = [s \in Steps |-> 0] /\ dup = [s \in Steps |-> 0]
  /\ landed = [s \in Steps |-> FALSE] /\ ext = [s \in Steps |-> 0]
  /\ stuck = 0 /\ noProg = 0 /\ crashes = 0 /\ sigterms = 0
  /\ staleWrite = FALSE

-----------------------------------------------------------------------------
AnyUp == \E p \in Procs : proc[p] # "down"
Alive(r) == rl[r] \in {"run", "paused"}
Fenced(r) == eg[r] = gen \/ ~FenceWrites
GwUp(r) == IF gw[r] = None THEN FALSE ELSE proc[gw[r]] # "down"
Driving(r) == eg[r] = gen /\ gw[r] = owner /\ owner # None /\ bind = "running"
InFlightTool(r) == ex[r] \in {"tool", "wire", "lost", "tool_done"} /\ es[r] \in Tools

Progress(s) ==
  /\ cp' = s
  /\ stuck' = IF BudgetResetsOnProgress THEN 0 ELSE stuck
  /\ noProg' = 0

Interrupted ==
  /\ bind' = "failed" /\ outc' = "interrupted" /\ gen' = gen + 1
  /\ owner' = None /\ live' = FALSE

-----------------------------------------------------------------------------

Resumable ==
  \/ bind = "suspended"
  \/ ResumeFromCrash /\ bind = "running" /\ ~live

Eligible(q) == proc[q] = "up" /\ \A r \in Procs : gw[r] # q

Resumed ==
  /\ stuck' = stuck + 1 /\ noProg' = noProg + 1

Settled(r, l) ==
  [s \in Steps |-> IF l[s] = "started" /\ ~(ex[r] # "idle" /\ es[r] = s) THEN "unknown" ELSE l[s]]

Adopt(q, r) ==
  /\ LiveAdopt /\ Eligible(q) /\ Resumable /\ Alive(r) /\ stuck < MaxResumes
  /\ gen' = gen + 1 /\ owner' = q
  /\ gw' = [gw EXCEPT ![r] = q]
  /\ eg' = [eg EXCEPT ![r] = gen + 1]
  /\ rl' = [rl EXCEPT ![r] = "run"]
  /\ IF rc[r] > cp
     THEN /\ cp' = rc[r] /\ noProg' = 0
          /\ stuck' = IF BudgetResetsOnProgress THEN 0 ELSE stuck + 1
          /\ ledger' = Settled(r, [s \in Steps |-> IF s \in Tools /\ cp < s /\ s <= rc[r] THEN "done" ELSE ledger[s]])
          /\ bind' = IF rc[r] = N THEN "done" ELSE "running"
          /\ outc' = IF rc[r] = N THEN "answer" ELSE outc
          /\ live' = (rc[r] # N)
     ELSE /\ Resumed /\ bind' = "running" /\ live' = TRUE
          /\ ledger' = Settled(r, ledger)
          /\ UNCHANGED <<cp, outc>>
  /\ rc' = [rc EXCEPT ![r] = IF rc[r] > cp THEN rc[r] ELSE cp]
  /\ rlv' = [rlv EXCEPT ![r] = ledger']
  /\ \/ UNCHANGED ex
     \/ ex[r] = "wire" /\ ex' = [ex EXCEPT ![r] = "lost"]
  /\ rdr' = [rdr EXCEPT ![q] = r] /\ gg' = [gg EXCEPT ![q] = gen + 1] /\ UNCHANGED sc
  /\ UNCHANGED <<proc, es, wvars, crashes, sigterms, staleWrite>>

RespawnClaim(q) ==
  LET first == bind = "queued" IN
  /\ Eligible(q) /\ sc[q] = 0
  /\ first \/ (Resumable /\ RuntimeResumes /\ stuck < MaxResumes)
  /\ gen' = gen + 1 /\ owner' = q /\ live' = TRUE /\ bind' = "running"
  /\ sc' = [sc EXCEPT ![q] = gen + 1]
  /\ gg' = [gg EXCEPT ![q] = gen + 1]
  /\ IF first THEN UNCHANGED <<stuck, noProg>> ELSE Resumed
  /\ UNCHANGED <<dvars, proc, rdr, rvars, wvars, crashes, sigterms, staleWrite>>

SpawnLand(q) ==
  LET waits == proc[q] # "down" /\ gg[q] = sc[q] IN
  /\ sc[q] > 0
  /\ sc' = [sc EXCEPT ![q] = 0]
  /\ IF FenceLifecycle /\ sc[q] # gen
     THEN UNCHANGED <<rdr, rvars, cp, ledger>>
     ELSE /\ rl' = [r \in Procs |-> IF r = q THEN "run"
                                   ELSE IF KillBeforeRespawn /\ Alive(r) THEN "dead" ELSE rl[r]]
          /\ gw' = [r \in Procs |-> IF r = q THEN (IF waits THEN q ELSE None)
                                   ELSE IF KillBeforeRespawn /\ Alive(r) THEN None ELSE gw[r]]
          /\ ex' = [r \in Procs |-> IF r = q \/ (KillBeforeRespawn /\ Alive(r)) THEN "idle" ELSE ex[r]]
          /\ eg' = [r \in Procs |-> IF r = q THEN sc[q]
                                   ELSE IF KillBeforeRespawn /\ Alive(r) THEN 0 ELSE eg[r]]
          /\ IF ResumeFromScratch
             THEN /\ cp' = 0 /\ ledger' = [s \in Steps |-> "none"]
                  /\ rc' = [rc EXCEPT ![q] = 0] /\ rlv' = [rlv EXCEPT ![q] = ledger']
             ELSE /\ ledger' = [s \in Steps |-> IF ledger[s] = "started" THEN "unknown" ELSE ledger[s]]
                  /\ rc' = [rc EXCEPT ![q] = cp] /\ rlv' = [rlv EXCEPT ![q] = ledger']
                  /\ UNCHANGED cp
          /\ rdr' = [p \in Procs |-> IF p = q THEN (IF waits THEN q ELSE rdr[p])
                                    ELSE IF rdr[p] # None /\ KillBeforeRespawn THEN None ELSE rdr[p]]
          /\ UNCHANGED es
  /\ UNCHANGED <<bvars, outc, proc, gg, wvars, cvars>>

Kill(q, r) ==
  /\ proc[q] = "up" /\ Resumable /\ Alive(r)
  /\ rl' = [rl EXCEPT ![r] = "dead"] /\ gw' = [gw EXCEPT ![r] = None]
  /\ ex' = [ex EXCEPT ![r] = "idle"] /\ eg' = [eg EXCEPT ![r] = 0]
  /\ rdr' = [p \in Procs |-> IF rdr[p] = r THEN None ELSE rdr[p]] /\ UNCHANGED sc
  /\ UNCHANGED <<bvars, dvars, proc, gg, es, rc, rlv, wvars, cvars>>

GiveUp(q) ==
  /\ proc[q] = "up" /\ Resumable /\ \A r \in Procs : ~Alive(r)
  /\ stuck >= MaxResumes \/ ~RuntimeResumes
  /\ Interrupted
  /\ UNCHANGED <<cp, ledger, proc, gvars, rvars, wvars, cvars>>

Reap ==
  /\ ~ResumeFromCrash /\ bind = "running" /\ ~live
  /\ Interrupted
  /\ UNCHANGED <<cp, ledger, proc, gvars, rvars, wvars, cvars>>

-----------------------------------------------------------------------------

Allows(s, v) ==
  \/ s \notin Tools
  \/ v \in {"none", "absent"}
  \/ v = "unknown" /\ (UnknownPolicy = "repeat" \/ (UnknownPolicy = "replay" /\ s \in Keyed))

CanStart(r, s) == IF eg[r] = gen THEN Allows(s, ledger[s]) ELSE Allows(s, rlv[r][s])

GateOpen(r) == IF gw[r] = None THEN TRUE ELSE proc[gw[r]] # "draining"

StartStep(r) ==
  LET s == rc[r] + 1
      fenced == s \notin SandboxTools
  IN
  /\ rl[r] = "run" /\ ex[r] = "idle" /\ eg[r] > 0 /\ rc[r] < N /\ CanStart(r, s)
  /\ GateOpen(r) /\ AnyUp
  /\ IF s \in Tools /\ ToolIntentFirst
     THEN IF ~fenced \/ Fenced(r)
          THEN /\ ledger' = [ledger EXCEPT ![s] = "started"]
               /\ ex' = [ex EXCEPT ![r] = "tool"] /\ es' = [es EXCEPT ![r] = s]
               /\ staleWrite' = (staleWrite \/ (fenced /\ eg[r] # gen))
               /\ UNCHANGED eg
          ELSE /\ eg' = [eg EXCEPT ![r] = 0]
               /\ UNCHANGED <<ledger, ex, es, staleWrite>>
     ELSE /\ ex' = [ex EXCEPT ![r] = IF s \in Tools THEN "tool" ELSE "llm"]
          /\ es' = [es EXCEPT ![r] = s]
          /\ UNCHANGED <<ledger, eg, staleWrite>>
  /\ UNCHANGED <<bvars, cp, outc, proc, gvars, rl, gw, rc, rlv, wvars, stuck, noProg, crashes, sigterms>>

ToolSend(r) ==
  /\ rl[r] = "run" /\ ex[r] = "tool" /\ inflight[es[r]] < 2
  /\ ex' = [ex EXCEPT ![r] = "wire"]
  /\ inflight' = [inflight EXCEPT ![es[r]] = @ + 1]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rl, gw, es, eg, rc, rlv, dup, landed, ext, cvars>>

ToolLand(s) ==
  /\ inflight[s] > 0
  /\ inflight' = [inflight EXCEPT ![s] = @ - 1]
  /\ ext' = [ext EXCEPT ![s] = IF s \in Keyed /\ landed[s] THEN @ ELSE @ + 1]
  /\ landed' = [landed EXCEPT ![s] = TRUE]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rvars, dup, cvars>>

DupLand(s) ==
  /\ dup[s] > 0
  /\ dup' = [dup EXCEPT ![s] = @ - 1]
  /\ ext' = [ext EXCEPT ![s] = @ + 1]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rvars, inflight, landed, cvars>>

ToolReply(r) ==
  /\ rl[r] = "run" /\ ex[r] = "wire" /\ landed[es[r]]
  /\ ex' = [ex EXCEPT ![r] = "tool_done"]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rl, gw, es, eg, rc, rlv, wvars, cvars>>

LostReply(r) ==
  LET s == es[r] IN
  /\ rl[r] = "run" /\ ex[r] = "lost" /\ AnyUp
  /\ ex' = [ex EXCEPT ![r] = "idle"]
  /\ rlv' = [rlv EXCEPT ![r][s] = IF TransportErrorIsUnknown THEN "unknown" ELSE "absent"]
  /\ IF Fenced(r)
     THEN /\ ledger' = [ledger EXCEPT ![s] = IF TransportErrorIsUnknown THEN "unknown" ELSE "absent"]
          /\ staleWrite' = (staleWrite \/ eg[r] # gen)
          /\ UNCHANGED eg
     ELSE eg' = [eg EXCEPT ![r] = 0] /\ UNCHANGED <<ledger, staleWrite>>
  /\ UNCHANGED <<bvars, cp, outc, proc, gvars, rl, gw, es, rc, wvars, stuck, noProg, crashes, sigterms>>

Readers(r) == {p \in Procs : rdr[p] = r /\ proc[p] # "down"}

StepLocal(r) ==
  /\ rl[r] = "run" /\ ex[r] \in {"llm", "tool_done"} /\ Readers(r) = {}
  /\ ex' = [ex EXCEPT ![r] = "idle"] /\ rc' = [rc EXCEPT ![r] = es[r]]
  /\ rlv' = [rlv EXCEPT ![r][es[r]] = IF es[r] \in Tools THEN "done" ELSE @]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rl, gw, es, eg, wvars, cvars>>

StepWrite(r, p) ==
  LET s == es[r] IN
  /\ rl[r] = "run" /\ ex[r] \in {"llm", "tool_done"} /\ p \in Readers(r)
  /\ IF (gg[p] = gen \/ ~FenceWrites) /\ bind = "running"
     THEN /\ Progress(s)
          /\ ex' = [ex EXCEPT ![r] = "idle"] /\ rc' = [rc EXCEPT ![r] = s]
          /\ ledger' = IF s \in Tools THEN [ledger EXCEPT ![s] = "done"] ELSE ledger
          /\ rlv' = [rlv EXCEPT ![r] = ledger']
          /\ bind' = IF s = N THEN "done" ELSE bind
          /\ outc' = IF s = N THEN "answer" ELSE outc
          /\ live' = IF s = N THEN FALSE ELSE live
          /\ staleWrite' = (staleWrite \/ gg[p] # gen)
          /\ UNCHANGED gvars
     ELSE /\ rdr' = [rdr EXCEPT ![p] = None] /\ gg' = [gg EXCEPT ![p] = 0] /\ UNCHANGED sc
          /\ UNCHANGED <<cp, stuck, noProg, ledger, bind, outc, live, staleWrite, ex, rc, rlv>>
  /\ UNCHANGED <<gen, owner, proc, rl, gw, es, eg, wvars, crashes, sigterms>>

Settling(r, s) ==
  /\ rl[r] = "run" /\ Driving(r) /\ GwUp(r) /\ ex[r] = "idle" /\ cp < N /\ rc[r] = cp
  /\ s = cp + 1 /\ s \in Tools /\ ledger[s] = "unknown"

Verify(r) ==
  LET s == cp + 1 IN
  /\ UnknownPolicy = "verify" /\ Settling(r, s)
  /\ IF landed[s]
     THEN /\ Progress(s) /\ ledger' = [ledger EXCEPT ![s] = "done"]
          /\ rc' = [rc EXCEPT ![r] = s] /\ rlv' = [rlv EXCEPT ![r] = ledger']
     ELSE /\ ledger' = [ledger EXCEPT ![s] = "absent"]
          /\ rlv' = [rlv EXCEPT ![r] = ledger']
          /\ UNCHANGED <<cp, stuck, noProg, rc>>
  /\ UNCHANGED <<bvars, outc, proc, gvars, rl, gw, ex, es, eg, wvars, crashes, sigterms, staleWrite>>

ReportUnknown(r) ==
  LET s == cp + 1 IN
  /\ UnknownPolicy = "replay" /\ Settling(r, s) /\ s \notin Keyed
  /\ Progress(s)
  /\ ledger' = [ledger EXCEPT ![s] = "reported"]
  /\ rc' = [rc EXCEPT ![r] = s] /\ rlv' = [rlv EXCEPT ![r] = ledger']
  /\ UNCHANGED <<bvars, outc, proc, gvars, rl, gw, ex, es, eg, wvars, crashes, sigterms, staleWrite>>

LLMRepeat(r) ==
  /\ ~BlockAfterUnknown /\ rl[r] = "run" /\ Driving(r) /\ ex[r] = "idle"
  /\ \E s \in Tools : ledger[s] = "reported" /\ dup[s] = 0 /\ dup' = [dup EXCEPT ![s] = 1]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rvars, inflight, landed, ext, cvars>>

RunnerCrash(r) ==
  /\ rl[r] = "run" /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ rl' = [rl EXCEPT ![r] = "dead"] /\ gw' = [gw EXCEPT ![r] = None]
  /\ ex' = [ex EXCEPT ![r] = "idle"] /\ eg' = [eg EXCEPT ![r] = 0]
  /\ rdr' = [p \in Procs |-> IF rdr[p] = r THEN None ELSE rdr[p]] /\ UNCHANGED sc
  /\ UNCHANGED <<bvars, dvars, proc, gg, es, rc, rlv, wvars, stuck, noProg, sigterms, staleWrite>>

-----------------------------------------------------------------------------

SigTerm(p) ==
  /\ proc[p] = "up" /\ sigterms < MaxSigterms
  /\ proc' = [proc EXCEPT ![p] = "draining"]
  /\ sigterms' = sigterms + 1
  /\ UNCHANGED <<bvars, dvars, gvars, rvars, wvars, stuck, noProg, crashes, staleWrite>>

Drain(p, r, marks) ==
  /\ IF Driving(r)
     THEN IF SuspendOnDrain
          THEN /\ bind' = "suspended" /\ owner' = None /\ live' = FALSE
               /\ ledger' = IF marks THEN [ledger EXCEPT ![es[r]] = "unknown"] ELSE ledger
               /\ UNCHANGED <<gen, outc>>
          ELSE Interrupted /\ UNCHANGED ledger
     ELSE UNCHANGED <<bvars, ledger, outc>>
  /\ rl' = [rl EXCEPT ![r] = "paused"] /\ gw' = [gw EXCEPT ![r] = None]
  /\ proc' = [proc EXCEPT ![p] = "down"]
  /\ rdr' = [rdr EXCEPT ![p] = None] /\ gg' = [gg EXCEPT ![p] = 0] /\ UNCHANGED sc

DrainExit(p) ==
  /\ proc[p] = "draining"
  /\ \/ \E r \in Procs :
          /\ gw[r] = p /\ rl[r] = "run" /\ ex[r] = "idle"
          /\ Drain(p, r, FALSE)
     \/ /\ \A r \in Procs : gw[r] # p \/ rl[r] # "run"
        /\ proc' = [proc EXCEPT ![p] = "down"]
        /\ rdr' = [rdr EXCEPT ![p] = None] /\ gg' = [gg EXCEPT ![p] = 0] /\ UNCHANGED sc
        /\ gw' = [r \in Procs |-> IF gw[r] = p THEN None ELSE gw[r]]
        /\ UNCHANGED <<bvars, ledger, outc, rl>>
  /\ UNCHANGED <<cp, ex, es, eg, rc, rlv, wvars, cvars>>

DrainDeadline(p) ==
  /\ proc[p] = "draining"
  /\ \E r \in Procs :
       /\ gw[r] = p /\ rl[r] = "run" /\ ex[r] # "idle"
       /\ Drain(p, r, InFlightTool(r))
  /\ UNCHANGED <<cp, ex, es, eg, rc, rlv, wvars, cvars>>

Crash(p) ==
  /\ proc[p] # "down" /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ proc' = [proc EXCEPT ![p] = "down"]
  /\ rdr' = [rdr EXCEPT ![p] = None] /\ gg' = [gg EXCEPT ![p] = 0] /\ UNCHANGED sc
  /\ gw' = [r \in Procs |-> IF gw[r] = p THEN None ELSE gw[r]]
  /\ UNCHANGED <<bvars, dvars, rl, ex, es, eg, rc, rlv, wvars, stuck, noProg, sigterms, staleWrite>>

Restart(p) ==
  /\ proc[p] = "down"
  /\ proc' = [proc EXCEPT ![p] = "up"]
  /\ UNCHANGED <<bvars, dvars, gvars, rvars, wvars, cvars>>

HolderAlive ==
  \E r \in Procs : rl[r] = "run" /\ Driving(r) /\ GwUp(r)

Expire ==
  /\ bind = "running" /\ live /\ (LeaseLoss \/ ~HolderAlive)
  /\ live' = FALSE
  /\ UNCHANGED <<bind, gen, owner, dvars, proc, gvars, rvars, wvars, cvars>>

ExpireDead == ~HolderAlive /\ Expire

-----------------------------------------------------------------------------
Next ==
  \/ \E q \in Procs :
       \/ RespawnClaim(q) \/ SpawnLand(q) \/ GiveUp(q) \/ SigTerm(q) \/ DrainExit(q) \/ DrainDeadline(q)
       \/ Crash(q) \/ Restart(q)
       \/ \E r \in Procs : Adopt(q, r) \/ Kill(q, r)
  \/ \E r \in Procs :
       \/ StartStep(r) \/ ToolSend(r) \/ ToolReply(r) \/ LostReply(r) \/ StepLocal(r)
       \/ (\E p \in Procs : StepWrite(r, p))
       \/ Verify(r) \/ ReportUnknown(r) \/ LLMRepeat(r) \/ RunnerCrash(r)
  \/ \E s \in Steps : ToolLand(s) \/ DupLand(s)
  \/ Reap \/ Expire

Spec == Init /\ [][Next]_vars

Fairness ==
  /\ \A q \in Procs :
       /\ WF_vars(RespawnClaim(q)) /\ WF_vars(SpawnLand(q)) /\ WF_vars(GiveUp(q)) /\ WF_vars(Restart(q))
       /\ WF_vars(DrainExit(q) \/ DrainDeadline(q))
       /\ \A r \in Procs : WF_vars(Adopt(q, r)) /\ WF_vars(Kill(q, r))
  /\ \A r \in Procs :
       /\ WF_vars(StartStep(r)) /\ WF_vars(ToolSend(r)) /\ WF_vars(ToolReply(r))
       /\ WF_vars(LostReply(r)) /\ WF_vars(StepLocal(r)) /\ WF_vars(Verify(r))
       /\ \A p \in Procs : WF_vars(StepWrite(r, p))
       /\ WF_vars(ReportUnknown(r))
  /\ \A s \in Steps : WF_vars(ToolLand(s)) /\ WF_vars(DupLand(s))
  /\ WF_vars(Reap) /\ WF_vars(ExpireDead)

FairSpec == Spec /\ Fairness

-----------------------------------------------------------------------------

AtMostOnceEffect == \A s \in Tools : ext[s] <= 1

FencedWrites == ~staleWrite

OneRunner == Cardinality({r \in Procs : Alive(r)}) <= 1

NoAmbiguousSuspend == bind = "suspended" => \A s \in Steps : ledger[s] # "started"

FailOnlyAsFallback ==
  bind = "failed" => (~RuntimeResumes \/ noProg >= MaxResumes)

OutcomeHonest ==
  /\ bind = "done" => (cp = N /\ outc = "answer")
  /\ bind = "failed" => (outc = "interrupted" /\ cp < N)

NoLostProgress == [][cp' >= cp]_cp

RunResolves == bind = "queued" ~> bind \in {"done", "failed"}
ShutdownCompletes == \A p \in Procs : proc[p] = "draining" ~> proc[p] = "down"

Sym == Permutations(Procs)
=============================================================================
