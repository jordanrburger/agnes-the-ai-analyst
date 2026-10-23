---------------------------- MODULE AgentRunRestart ----------------------------
(***************************************************************************)
(* An unattended agent run surviving a restart of the gateway process that *)
(* drives it: docs/superpowers/specs/2026-10-20-agent-run-restart-         *)
(* survival-design.md. Extends the bound-turn protocol of                  *)
(* AgentJobCompletion.tla (same directory) one level down: a run is a      *)
(* sequence of STEPS (an LLM call or a tool call), and a SIGTERM, a crash  *)
(* or a gateway handover suspends the run instead of failing it.           *)
(*                                                                         *)
(* One run. Procs are gateway processes; each may also have spawned one    *)
(* RUNNER for the run (the sandbox, indexed by its spawner). A runner is a *)
(* separate container: it outlives its gateway's crash or exit, keeps      *)
(* executing while orphaned, and only a pause or a confirmed kill stops    *)
(* it. Steps in Tools are tool calls with an external effect; Keyed ones   *)
(* carry an idempotency key the outside world deduplicates on (Agent       *)
(* Wallet); SandboxTools run inside the sandbox and their intent is the    *)
(* runner's own transcript, which no generation fence protects. Step N is  *)
(* the LLM call that produces the final answer.                            *)
(*                                                                         *)
(* Durable: the binding (bind, gen, owner, lease `live`), the checkpoint   *)
(* (`cp` = completed steps), the tool ledger, the outcome. Runner-local:   *)
(* ex/es/eg (what it executes, under which generation). The outside world: *)
(* requests on the wire land even after their sender stopped; `dup` are    *)
(* requests the LLM issued afresh (a new tool_use, a new key).             *)
(*                                                                         *)
(* Actions -> design section                                               *)
(*   Adopt(q,r)      level 1: a gateway re-binds a live (paused or         *)
(*                   orphaned) runner under gen+1 and releases its gates   *)
(*   RespawnClaim(q) level 2 (and the first start): the durable claim under *)
(*                   gen+1; "started" tool steps become "unknown"          *)
(*   SpawnLand(q)    apps-runner executes the spawn, possibly late; it      *)
(*                   replaces the chat's container (sandbox_api.py:320)     *)
(*   Kill(q,r)       apps-runner confirms the old runner is gone           *)
(*   GiveUp(q)       the fallback: failed, "interrupted by a server        *)
(*                   update" (agent_job_protocol_pg.py::resolve)           *)
(*   StartStep(r)    the runner begins step cp+1; a tool step first writes *)
(*                   its intent (fenced, unless it is a sandbox tool)      *)
(*   ToolSend/Land/Reply, LostReply  a tool request leaves, takes effect,  *)
(*                   answers, or its answer is lost (socket died across a  *)
(*                   pause); TransportErrorIsUnknown decides what the run  *)
(*                   is told                                               *)
(*   StepWrite(r,p)  the step result joins the checkpoint through gateway  *)
(*                   p, fenced on p's generation; StepLocal: no reader     *)
(*   Replay/Verify/ReportUnknown  settling an unknown tool step            *)
(*   LLMRepeat(r)    the model re-issues an operation it was told may have *)
(*                   happened, as a NEW call (new key)                     *)
(*   SigTerm, DrainExit, DrainDeadline  the restart drain: no new steps;   *)
(*                   parked -> suspended; deadline -> suspended with the   *)
(*                   in-flight tool step unknown; the runner is paused     *)
(*   Crash(p)        the gateway dies; its runner keeps running, orphaned  *)
(*   RunnerCrash(r)  the sandbox dies                                      *)
(*   Expire, Reap    the binding lease lapses; today it is then resolved   *)
(*                                                                         *)
(* Abstractions                                                            *)
(*   - Time is abstract. The drain budget is "DrainDeadline may fire at any *)
(*     moment while a step is in flight"; that the deadline is 30 s and    *)
(*     the whole shutdown fits stop_grace_period is a timer, not a model   *)
(*     property. ShutdownCompletes proves the drain never waits for the    *)
(*     run.                                                                *)
(*   - A runner retains its frames until the gateway acknowledges them:    *)
(*     a step result is never lost while the runner is detached (the spec  *)
(*     requires sequence-numbered replay). It is held until a gateway is   *)
(*     attached again.                                                     *)
(*   - LLM calls have no external effect; re-running one costs tokens.     *)
(*   - Job delivery, chat sharing and takeover by a person are             *)
(*     AgentJobCompletion.tla's subject, folded into the terminal write.   *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  Procs,
  N,                       \* steps; step N is the final LLM answer
  Tools,                   \* steps that are tool calls with an external effect
  Keyed,                   \* tool steps deduplicated by an idempotency key
  SandboxTools,            \* tool steps run inside the sandbox (unfenced intent)
  MaxCrashes, MaxSigterms, MaxResumes,
  SuspendOnDrain,          \* the drain writes `suspended` (else today: failed)
  ResumeFromCrash,         \* an expired binding is resumed (else today: reaped)
  LiveAdopt,               \* level 1: a live runner can be adopted
  RuntimeResumes,          \* level 2: a fresh runner can continue from the checkpoint
  KillBeforeRespawn,       \* a spawn replaces (kills) every old runner of the chat
  FenceLifecycle,          \* apps-runner refuses a spawn whose generation is not current
  ResumeFromScratch,       \* a respawn restarts the run from step 1
  ToolIntentFirst,         \* a durable intent precedes every tool request
  FenceWrites,             \* durable writes are fenced on the generation
  UnknownPolicy,           \* "replay": keyed re-sent with its stored key, unkeyed reported
                           \* "verify": look for the effect, re-send if absent
                           \* "repeat": re-send blindly
  BlockAfterUnknown,       \* a reported operation cannot be issued again by the LLM
  TransportErrorIsUnknown, \* a lost reply after the send is "unknown", not "failed"
  BudgetResetsOnProgress,  \* the resume budget counts resumes without progress
  LeaseLoss                \* a lease may lapse while its holder is still alive

ASSUME /\ Tools \subseteq 1..(N - 1) /\ Keyed \subseteq Tools
       /\ SandboxTools \subseteq Tools \ Keyed
       /\ UnknownPolicy \in {"replay", "verify", "repeat"}

None == "none"
Steps == 1..N

VARIABLES
  bind, gen, owner, live,    \* durable binding
  cp, ledger, outc,          \* durable checkpoint, tool ledger, outcome
  proc,                      \* gateway process state
  rdr, gg,                   \* gateway: the runner whose output it reads, the generation it holds
  rl, gw, ex, es, eg, rc,    \* runner: lifecycle, attached gateway, executor, step, generation,
                             \* steps it has completed by its own transcript
  rlv,                       \* runner: the tool ledger as its own transcript has it
  sc,                        \* spawn command in flight to apps-runner, by issuer: its generation
  inflight, dup, landed, ext,\* outside world
  stuck, noProg,             \* resume budget counter; ghost: resumes since progress
  crashes, sigterms,
  staleWrite                 \* ghost: a fenced durable write by an old generation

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
\* The runner r drives the run on behalf of its gateway, under the current generation.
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
(* Resume: adopt a live runner, respawn from the checkpoint, or give up. *)

Resumable ==
  \/ bind = "suspended"
  \/ ResumeFromCrash /\ bind = "running" /\ ~live

Eligible(q) == proc[q] = "up" /\ \A r \in Procs : gw[r] # q

\* Budget bookkeeping of a resume (not of the first start).
Resumed ==
  /\ stuck' = stuck + 1 /\ noProg' = noProg + 1

\* A "started" intent the adopted runner is not executing any more (its reply
\* was lost, its write refused) is unfinished: unknown.
Settled(r, l) ==
  [s \in Steps |-> IF l[s] = "started" /\ ~(ex[r] # "idle" /\ es[r] = s) THEN "unknown" ELSE l[s]]

Adopt(q, r) ==
  /\ LiveAdopt /\ Eligible(q) /\ Resumable /\ Alive(r) /\ stuck < MaxResumes
  /\ gen' = gen + 1 /\ owner' = q
  /\ gw' = [gw EXCEPT ![r] = q]
  /\ eg' = [eg EXCEPT ![r] = gen + 1]
  /\ rl' = [rl EXCEPT ![r] = "run"]
  \* The runner's retained frames are replayed: results it completed while
  \* detached join the checkpoint.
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
  \* A reply whose socket died while the runner was paused or orphaned is lost.
  /\ \/ UNCHANGED ex
     \/ ex[r] = "wire" /\ ex' = [ex EXCEPT ![r] = "lost"]
  /\ rdr' = [rdr EXCEPT ![q] = r] /\ gg' = [gg EXCEPT ![q] = gen + 1] /\ UNCHANGED sc
  /\ UNCHANGED <<proc, es, wvars, crashes, sigterms, staleWrite>>

\* Level 2 (and the first start), in two parts: the durable claim, then the
\* spawn command to apps-runner, which can land late (after a lease loss and
\* another resume). A spawn reuses the chat's container name, so it replaces
\* every old runner (KillBeforeRespawn); FenceLifecycle refuses a spawn that
\* carries a superseded generation.
RespawnClaim(q) ==
  LET first == bind = "queued" IN
  /\ Eligible(q) /\ sc[q] = 0
  /\ first \/ (Resumable /\ RuntimeResumes /\ stuck < MaxResumes)
  /\ gen' = gen + 1 /\ owner' = q /\ live' = TRUE /\ bind' = "running"
  /\ sc' = [sc EXCEPT ![q] = gen + 1]
  /\ gg' = [gg EXCEPT ![q] = gen + 1]
  /\ IF first THEN UNCHANGED <<stuck, noProg>> ELSE Resumed
  /\ UNCHANGED <<dvars, proc, rdr, rvars, wvars, crashes, sigterms, staleWrite>>

\* The issuer attaches only if it still waits for this spawn; otherwise the
\* new runner starts orphaned.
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
          \* Only now, with every old runner gone, is a "started" intent known
          \* to be unfinished (forced: the orphan can still start a step after
          \* the claim).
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

\* apps-runner confirms an old runner of a resumable run is gone.
Kill(q, r) ==
  /\ proc[q] = "up" /\ Resumable /\ Alive(r)
  /\ rl' = [rl EXCEPT ![r] = "dead"] /\ gw' = [gw EXCEPT ![r] = None]
  /\ ex' = [ex EXCEPT ![r] = "idle"] /\ eg' = [eg EXCEPT ![r] = 0]
  /\ rdr' = [p \in Procs |-> IF rdr[p] = r THEN None ELSE rdr[p]] /\ UNCHANGED sc
  /\ UNCHANGED <<bvars, dvars, proc, gg, es, rc, rlv, wvars, cvars>>

\* The fallback. Every runner is confirmed gone first: a failed run whose
\* sandbox still runs would go on acting (forced by __level1_only before
\* this precondition existed).
GiveUp(q) ==
  /\ proc[q] = "up" /\ Resumable /\ \A r \in Procs : ~Alive(r)
  /\ stuck >= MaxResumes \/ ~RuntimeResumes
  /\ Interrupted
  /\ UNCHANGED <<cp, ledger, proc, gvars, rvars, wvars, cvars>>

\* Today: an expired binding is resolved, never resumed.
Reap ==
  /\ ~ResumeFromCrash /\ bind = "running" /\ ~live
  /\ Interrupted
  /\ UNCHANGED <<cp, ledger, proc, gvars, rvars, wvars, cvars>>

-----------------------------------------------------------------------------
(* The runner *)

\* A runner holding an old generation does not know it: it follows its own
\* transcript. Only the current runner reads the repaired checkpoint.
Allows(s, v) ==
  \/ s \notin Tools
  \/ v \in {"none", "absent"}
  \/ v = "unknown" /\ (UnknownPolicy = "repeat" \/ (UnknownPolicy = "replay" /\ s \in Keyed))

CanStart(r, s) == IF eg[r] = gen THEN Allows(s, ledger[s]) ELSE Allows(s, rlv[r][s])



\* The drain gate: closed once the attached gateway is draining.
GateOpen(r) == IF gw[r] = None THEN TRUE ELSE proc[gw[r]] # "draining"

\* r believes it holds the run (eg[r] > 0). A sandbox tool's intent goes to
\* the runner's own transcript: no fence can refuse it.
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

\* The outside world applies a request, whether or not its sender still runs.
ToolLand(s) ==
  /\ inflight[s] > 0
  /\ inflight' = [inflight EXCEPT ![s] = @ - 1]
  /\ ext' = [ext EXCEPT ![s] = IF s \in Keyed /\ landed[s] THEN @ ELSE @ + 1]
  /\ landed' = [landed EXCEPT ![s] = TRUE]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rvars, dup, cvars>>

\* A fresh call issued by the LLM: a new tool_use, a new key, a new effect.
DupLand(s) ==
  /\ dup[s] > 0
  /\ dup' = [dup EXCEPT ![s] = @ - 1]
  /\ ext' = [ext EXCEPT ![s] = @ + 1]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rvars, inflight, landed, cvars>>

ToolReply(r) ==
  /\ rl[r] = "run" /\ ex[r] = "wire" /\ landed[es[r]]
  /\ ex' = [ex EXCEPT ![r] = "tool_done"]
  /\ UNCHANGED <<bvars, dvars, proc, gvars, rl, gw, es, eg, rc, rlv, wvars, cvars>>

\* The tool wrapper got a transport error after the request left.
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

\* The step's result reaches the checkpoint through a gateway reading the
\* runner's output, fenced on the generation THAT gateway holds. A gateway
\* that was superseded may still be attached (docker allows several
\* attaches); a refused write detaches it. With no reader at all the runner
\* completes the step locally and retains the frames; the SDK goes on.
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

\* Settling the unknown tool step that is next, before the gates open.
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
(* Gateway lifecycle and the restart drain *)

SigTerm(p) ==
  /\ proc[p] = "up" /\ sigterms < MaxSigterms
  /\ proc' = [proc EXCEPT ![p] = "draining"]
  /\ sigterms' = sigterms + 1
  /\ UNCHANGED <<bvars, dvars, gvars, rvars, wvars, stuck, noProg, crashes, staleWrite>>

\* The drain's checkpoint write for the runner r attached to p, then exit.
\* The runner is paused (a live checkpoint) and detached.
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

\* The gateway dies; its runner keeps running, orphaned.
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

\* Faults (SigTerm, Crash, RunnerCrash, Expire while alive) and the
\* LLM's own choices are never forced. A draining process always exits
\* through a drain action: the server never waits for the run.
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
(* Properties *)

\* No operation takes effect twice: not through a resume, a stale runner, a
\* lost reply, or the LLM asking again.
AtMostOnceEffect == \A s \in Tools : ext[s] <= 1

\* Every fenced durable write is made by the holder of the current generation.
FencedWrites == ~staleWrite

\* At most one runner exists for the run at any time.
OneRunner == Cardinality({r \in Procs : Alive(r)}) <= 1

\* A suspended run carries no ambiguous intent.
NoAmbiguousSuspend == bind = "suspended" => \A s \in Steps : ledger[s] # "started"

\* A restart fails a run only as the fallback: no way to continue exists, or
\* the run was resumed MaxResumes times without completing a step.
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
