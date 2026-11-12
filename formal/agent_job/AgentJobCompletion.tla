-------------------------- MODULE AgentJobCompletion --------------------------
(***************************************************************************)
(* How an agent job (`agent_response`) learns its turn's outcome: today's  *)
(* late "continue" waiter, and the step-2 protocol proposed in             *)
(* docs/superpowers/specs/2026-10-06-agent-job-completion-design.md.       *)
(* `Proto` selects one; the remaining constants switch individual          *)
(* behaviours so every safeguard of the proposal can be dropped alone.     *)
(*                                                                         *)
(* Actors: two processes, each with ONE worker lane slot (pc/sj/sg) and a  *)
(* gateway ChatManager (host/gst/ggen); the runner in the sandbox; the     *)
(* sync API request; the reaper; the outbox sweep. A process crash         *)
(* (ProcCrash) loses everything process-local; jobs, bindings, persisted   *)
(* messages and outbox rows are durable.                                   *)
(*                                                                         *)
(* Shared by both protocols                                                *)
(*   Claim(p,j)     src/repositories/jobs_pg.py::claim_next (queued, or    *)
(*                  running + lease expired + attempts < max_attempts;     *)
(*                  attempts+1, fresh lease token = gen)                   *)
(*   Expire(j)      lease_expires_at passes: heartbeat stopped, stalled    *)
(*                  loop, or (proposal) gateway renewal failed             *)
(*   RunnerFinish   the runner emits the turn's assistant_message          *)
(*   GwPersist      app/chat/manager.py frame pump, assistant_message      *)
(*                  branch: persist the message (durable answer) and       *)
(*                  _broadcast it to the session's sinks                   *)
(*   GwDone         same pump, `done` branch: turn_in_flight=False,        *)
(*                  _broadcast done (sinks' done_event)                    *)
(*   RunnerCrash    sandbox crash, manager.py crash-respawn loop: respawn  *)
(*                  + _redeliver_pending_question (an unanswered prompt is *)
(*                  SENT AGAIN) when Redeliver, or give up                 *)
(*                  (_close_turn reason=runner_gone, NO done frame)        *)
(*                  proposed: the lost bound turn is recorded interrupted  *)
(*                  (manager.py::_interrupt_bound_turns) and a bound turn  *)
(*                  is never redelivered (_redeliver_pending_question      *)
(*                  -> _turn_is_job_bound)                                 *)
(*   ProcCrash(p)   process kill / deploy: _pause_live closes in-flight    *)
(*                  turns with reason=session_paused (NO done frame); the  *)
(*                  sandbox survives as "paused" and a later attach        *)
(*                  resumes it                                             *)
(*   SweepSend/Mark delivery of a terminal event (webhook, watch relay)    *)
(*                  with retry; KeyedOutbox = receivers dedupe by key      *)
(*                                                                         *)
(* Today (Proto = "today")                                                 *)
(*   ApiSend        app/api/agent_runtime.py sync path -> headless.py::    *)
(*                  run_one_shot (create session, attach sink, send)       *)
(*   ApiReturn      the sync request returns the collected answer          *)
(*   ApiTimeout     timeout_s ran out with no answer: enqueue a "continue" *)
(*                  job for the same chat_id                               *)
(*   FreshEnqueue   background call / schedule / trigger / watch: "fresh"  *)
(*   FreshSend(p)   app/worker/kinds.py::_run_agent_response "fresh" ->    *)
(*                  run_one_shot: new session ON THIS process, send prompt *)
(*   WAttach(p)     "continue" -> headless.py::await_completion:           *)
(*                  manager.attach (a foreign or paused session is taken   *)
(*                  over / resumed: _takeover_foreign_session, _resume_*   *)
(*                  -> _respawn_fresh -> _redeliver_pending_question),     *)
(*                  then the "already ended" check:                        *)
(*                  Step1=FALSE  the pre-fix check (`not sink.frames`)     *)
(*                               never passes: the ready frame is there    *)
(*                  Step1=TRUE   headless.py::_turn_already_ended          *)
(*   WGotDone(p)    _wait_for_sink: done_event set by a done frame         *)
(*   WaitTimeout(p) _wait_for_sink times out (AGENT_RESPONSE_JOB_TIMEOUT); *)
(*                  fallback _last_assistant_message(chat)                 *)
(*   TFinish        app/worker/runtime.py::_run_one -> jobs_pg.complete /  *)
(*                  fail, token-fenced (`mutated`)                         *)
(*   TNotify(p)     the SEPARATE follow-up: _notify_agent_response_webhooks*)
(*                  + _close_agent_run_for_job (best effort, after commit) *)
(*   TReap          runtime.py::_reap_loop -> jobs_pg.reap_exhausted, then *)
(*                  the same separate notify (TNotify)                     *)
(*                                                                         *)
(* Proposed (Proto = "proposed")                                           *)
(*   PCreate(j)     every producer: job + agent_runs row + binding         *)
(*                  (job, chat, turn, generation) = not_started, one tx    *)
(*                  repo: src/repositories/agent_job_protocol_pg.py        *)
(*                  (below: <repo>::<method>); PCreate = <repo>::create    *)
(*                  producers behind the agent_job_durable_runs switch:    *)
(*                  app/chat/agent_jobs.py::create_job from                *)
(*                  agent_runtime.py::_durable_agent_response,             *)
(*                  agent_schedules.py::_enqueue_schedule_job,             *)
(*                  agent_triggers.py (fire), watch_delivery.py::          *)
(*                  dispatch_agent_run                                     *)
(*   PCommit(p)     starter: CAS binding not_started -> dispatching, fenced*)
(*                  on the job generation (the dispatch authorisation)     *)
(*                  <repo>::begin_dispatch                                 *)
(*                  app/worker/kinds_agent_run.py::start_agent_run         *)
(*                  -> _dispatch (admission: agent_job_turns.admission;    *)
(*                  Deferred at capacity -> runtime jobs.defer)            *)
(*   PSend(p)       starter: the actual send to the chat's host gateway,   *)
(*                  which records a process-local binding (gst/ggen)       *)
(*                  <mgr> = app/chat/manager.py; PSend = <mgr>::           *)
(*                  send_user_message(turn_id=...): the turn id is the     *)
(*                  binding's, the binding is cached, and a second         *)
(*                  message into a non-terminal binding's chat is refused  *)
(*                  (_refuse_if_job_session_busy -> JobSessionBusy)        *)
(*                  called by kinds_agent_run.py::_dispatch                *)
(*   PHandOff(p)    typed "execution handed off": CAS dispatching ->       *)
(*                  running, same generation, owned by the hosting gateway *)
(*                  (its own job-lease renewal); the slot is released      *)
(*                  <repo>::hand_off (rotates the jobs lease token, clears *)
(*                  lease_expires_at; owner renewal = <repo>::renew)       *)
(*                  the typed result: registry.py::HandedOff, settled      *)
(*                  by runtime.py::_settle_typed_result in _run_one        *)
(*                  and _drain_in_flight; starter exceptions ->            *)
(*                  agent_jobs.py::fail_agent_run, never jobs.fail         *)
(*   PGwFinalize    the completion seam for the bound turn, after its      *)
(*                  outcome is persisted (or the gateway lost the runner): *)
(*                  terminal job + run + outbox row in one tx, fenced on   *)
(*                  the generation                                         *)
(*                  <repo>::record_final_answer / record_outcome, then     *)
(*                  <repo>::finalize                                       *)
(*                  gateway side: an envelope captured at the turn end,    *)
(*                  before any queue mutation:                             *)
(*                  <mgr>::_persist_bound_answer (final: message and       *)
(*                  outcome in one tx), _capture_bound_turn_end (error at  *)
(*                  done), _interrupt_bound_turns (pause, runner_gone,     *)
(*                  handover, kill); then _schedule_bound_outcome ->       *)
(*                  _process_bound_outcome: record_outcome, the turn's     *)
(*                  harvest, the outcome processor hook (below)           *)
(*                  renewal: <mgr>::_renew_routing_leases ->               *)
(*                  _renew_bound_turns (binding lease of live turns only)  *)
(*                  processor: agent_jobs.py::process_envelope             *)
(*                  -> settle_from_outcome (one outcome pipeline,          *)
(*                  app/chat/agent_outcome.py) -> finalize_job             *)
(*   PAdopt(q,j)    another gateway takes over the session (routing lease  *)
(*                  lost, a person opens it): new generation, the old      *)
(*                  gateway becomes a stale actor. Never a resend.         *)
(*                  AdoptWholeSession: every handed-off binding of the     *)
(*                  chat moves in the same tx, and no takeover while a     *)
(*                  dispatch on that chat is in flight (forced by          *)
(*                  __adopt_one_job)                                       *)
(*                  <repo>::rebind_chat                                    *)
(*                  called first by <mgr>::_takeover_foreign_session       *)
(*                  (_rebind_jobs_for_takeover; TakeoverDeferred while     *)
(*                  dispatching), before the old sandbox is destroyed      *)
(*   PReap         lease expired and the work is not safely retryable     *)
(*                  (binding left not_started, or attempts exhausted):     *)
(*                  terminal in ONE statement that reads the turn's durable*)
(*                  answer (ReaperRecovers) -> done(answer) else failed    *)
(*                  "unknown outcome"                                      *)
(*                  <repo>::resolve (require_expired=True for the sweep;   *)
(*                  jobs reap_exhausted skips kind agent_run)              *)
(*                  sweeper: agent_jobs.py::sweep (kind                    *)
(*                  agent-job-sweep): list_expired -> resolve_job,         *)
(*                  list_stuck_with_outcome -> settle_from_outcome,        *)
(*                  list_terminal_jobs_with_open_bindings ->               *)
(*                  reconcile_terminal; a reaped agent_run row ->          *)
(*                  runtime.py::_reconcile_reaped_agent_run                *)
(*                                                                         *)
(* Abstractions                                                            *)
(*   - Time is abstract. A wait timeout is only modelled where no done     *)
(*     frame can still reach the sink (DonePending false): a genuinely     *)
(*     long turn timing out is out of scope, and a timeout racing a done   *)
(*     frame already on its way is not the defect under study.             *)
(*   - Every finished turn has an answer, and turn j's answer is "j", so   *)
(*     outcomes are distinguishable. A runner crash may lose an answer     *)
(*     frame not yet persisted.                                            *)
(*   - Admission control is abstracted to "one active turn per chat"       *)
(*     (a second turn on a shared chat waits). Lease renewal is not an     *)
(*     action: a lease stays live until Expire, which can fire at any      *)
(*     time (fault) and, under fairness, whenever no holder is alive.      *)
(*   - Usage flush, structured-output validation, artifact harvest and     *)
(*     run-status mapping are folded into the terminal write. SQL syntax,  *)
(*     answer contents and provider internals are not modelled.            *)
(*   - Today's "fresh" retry creates a NEW session; the model reuses the   *)
(*     job's chat slot for it (the second send is what matters).           *)
(*   - LeaseLoss=FALSE restricts Expire to leases nobody holds any more    *)
(*     (crash only); TRUE adds stalls and renewal failures.                *)
(*                                                                         *)
(* Configs: <Model>.cfg, __separate_chats, __runner_crash and __slow check *)
(* the proposal; __liveness its liveness; __pre_fix* and __today* document *)
(* today's limits; every other __<variant> drops ONE safeguard of the      *)
(* proposal and must break exactly the invariant that safeguard protects.  *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  Procs, Jobs,
  Proto,              \* "today" | "proposed"
  Mode,               \* today only: "sync" (sync call degrading to "continue") | "fresh"
  Step1,              \* today: the step-1 ready-frame fix in await_completion
  MaxAtt,             \* max_attempts stored on the job row
  Redeliver,          \* ChatManager resends an unanswered prompt on respawn / takeover / resume
  SharedChat,         \* both jobs' turns run on one chat (multi-turn session)
  MaxCrashes, MaxRunnerCrashes, MaxAdopt,
  BindBeforeDispatch, \* proposal: durable dispatch marker committed BEFORE the send
  FenceFinalize,      \* proposal: terminal write fenced on the generation (else status-only)
  AtomicOutbox,       \* proposal: outbox row in the terminal transaction (else a later step)
  KeyedOutbox,        \* terminal events carry a unique key receivers dedupe on
  KeyedCompletion,    \* proposal: outcome = the BOUND turn's answer (else chat's last answer)
  ReaperRecovers,     \* proposal: reaper finalizes a durable answer as done
  AllowAdopt,         \* proposal: session takeover by another gateway is possible
  AdoptWholeSession,  \* proposal: a takeover re-binds every job bound to the session
  LeaseLoss           \* Expire may fire while the holder is alive (stall, renewal failure)

ASSUME Proto \in {"today", "proposed"} /\ Mode \in {"sync", "fresh"}

None == "none"
FirstJob == CHOOSE j \in Jobs : TRUE
Chat(j) == IF SharedChat THEN FirstJob ELSE j
Chats == {Chat(j) : j \in Jobs}

VARIABLES
  st, att, gen, live,     \* jobs row: status, attempts, lease token/generation, lease live
  bind,                   \* proposal: durable binding state
  outc,                   \* the job's recorded outcome: an answer (a job id), "unknown", "fail"
  persisted,              \* turn j's assistant message is durable
  chatLast,               \* chat's last persisted assistant message (whose answer)
  outbox, recv,           \* terminal event row; logical events the receiver accepted
  turn,                   \* runner-side turn state
  host,                   \* gateway hosting the chat's LiveSession
  sends,                  \* ghost: times turn j's prompt reached a runner
  rcr,                    \* runner crash budget used
  pc, sj, sg,             \* lane slot: program counter, job, token held
  sAns, sDone,            \* today: the slot's HeadlessSink (answer seen, done seen)
  gst, ggen,              \* proposal: gateway's process-local binding and generation held
  post,                   \* a terminal side effect still to run on p (non-atomic)
  api, apiAt, aAns, aDone,\* today: sync request, its process, its sink
  crashes, adopts,
  staleWrite,             \* ghost: a terminal write by a holder of an old generation
  badFail,                \* ghost: job made failed while its answer was durable
  timeoutHealthy,         \* ghost: WaitTimeout fired after the answer was durable
  terms                   \* ghost: terminal transitions of the job row

vars == <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
          turn, host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post,
          api, apiAt, aAns, aDone, crashes, adopts,
          staleWrite, badFail, timeoutHealthy, terms>>

Terminal(j) == st[j] \in {"done", "failed"}
InFlight(j) == turn[j] \in {"exec", "fin", "answered"}

TypeOK ==
  /\ st \in [Jobs -> {"none", "queued", "running", "done", "failed"}]
  /\ bind \in [Jobs -> {"none", "not_started", "dispatching", "running", "terminal"}]
  /\ outc \in [Jobs -> Jobs \cup {None, "unknown", "fail"}]
  /\ turn \in [Jobs -> {"idle", "exec", "fin", "answered", "ended", "gone", "paused"}]
  /\ host \in [Chats -> Procs \cup {None}]
  /\ pc \in [Procs -> {"idle", "claimed", "committed", "sent", "waiting"}]
  /\ outbox \in [Jobs -> {None, "pending", "sent"}]

Init ==
  /\ st = [j \in Jobs |-> "none"]
  /\ att = [j \in Jobs |-> 0]
  /\ gen = [j \in Jobs |-> 0]
  /\ live = [j \in Jobs |-> FALSE]
  /\ bind = [j \in Jobs |-> "none"]
  /\ outc = [j \in Jobs |-> None]
  /\ persisted = [j \in Jobs |-> FALSE]
  /\ chatLast = [c \in Chats |-> None]
  /\ outbox = [j \in Jobs |-> None]
  /\ recv = [j \in Jobs |-> 0]
  /\ turn = [j \in Jobs |-> "idle"]
  /\ host = [c \in Chats |-> None]
  /\ sends = [j \in Jobs |-> 0]
  /\ rcr = 0
  /\ pc = [p \in Procs |-> "idle"]
  /\ sj = [p \in Procs |-> FirstJob]
  /\ sg = [p \in Procs |-> 0]
  /\ sAns = [p \in Procs |-> None]
  /\ sDone = [p \in Procs |-> FALSE]
  /\ gst = [p \in Procs |-> [j \in Jobs |-> None]]
  /\ ggen = [p \in Procs |-> [j \in Jobs |-> 0]]
  /\ post = [p \in Procs |-> None]
  /\ api = [j \in Jobs |-> None]
  /\ apiAt = [j \in Jobs |-> CHOOSE p \in Procs : TRUE]
  /\ aAns = [j \in Jobs |-> None]
  /\ aDone = [j \in Jobs |-> FALSE]
  /\ crashes = 0
  /\ adopts = 0
  /\ staleWrite = [j \in Jobs |-> FALSE]
  /\ badFail = [j \in Jobs |-> FALSE]
  /\ timeoutHealthy = [j \in Jobs |-> FALSE]
  /\ terms = [j \in Jobs |-> 0]

-----------------------------------------------------------------------------
(* The terminal write. wg = generation the writer holds. *)
TermWrite(j, o, wg) ==
  /\ st' = [st EXCEPT ![j] = IF o \in Jobs THEN "done" ELSE "failed"]
  /\ outc' = [outc EXCEPT ![j] = o]
  /\ bind' = IF Proto = "proposed" THEN [bind EXCEPT ![j] = "terminal"] ELSE bind
  /\ terms' = [terms EXCEPT ![j] = @ + 1]
  /\ staleWrite' = [staleWrite EXCEPT ![j] = @ \/ wg # gen[j]]
  /\ badFail' = [badFail EXCEPT ![j] = @ \/ (o \notin Jobs /\ persisted[j])]

(* The terminal event: same transaction (outbox row) or a later step on p. *)
Emit(p, j) ==
  IF Proto = "proposed" /\ AtomicOutbox
  THEN outbox' = [outbox EXCEPT ![j] = "pending"] /\ UNCHANGED post
  ELSE post' = [post EXCEPT ![p] = j] /\ UNCHANGED outbox

TermUnchanged == UNCHANGED <<st, outc, bind, terms, staleWrite, badFail, outbox, post>>

-----------------------------------------------------------------------------
(* Producers *)

ApiSend(p, j) ==
  /\ Proto = "today" /\ Mode = "sync"
  /\ api[j] = None /\ st[j] = "none" /\ turn[j] = "idle" /\ host[Chat(j)] = None
  /\ api' = [api EXCEPT ![j] = "wait"]
  /\ apiAt' = [apiAt EXCEPT ![j] = p]
  /\ host' = [host EXCEPT ![Chat(j)] = p]
  /\ turn' = [turn EXCEPT ![j] = "exec"]
  /\ sends' = [sends EXCEPT ![j] = @ + 1]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 rcr, pc, sj, sg, sAns, sDone, gst, ggen, post, aAns, aDone,
                 crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

\* The sync request returns what its sink collected. The HTTP response is
\* the terminal event (no job row is ever written).
ApiReturn(j) ==
  /\ api[j] = "wait" /\ (aAns[j] # None \/ aDone[j])
  /\ api' = [api EXCEPT ![j] = "off"]
  /\ st' = [st EXCEPT ![j] = IF aAns[j] \in Jobs THEN "done" ELSE "failed"]
  /\ outc' = [outc EXCEPT ![j] = IF aAns[j] \in Jobs THEN aAns[j] ELSE "fail"]
  /\ terms' = [terms EXCEPT ![j] = @ + 1]
  /\ outbox' = [outbox EXCEPT ![j] = "sent"]
  /\ recv' = [recv EXCEPT ![j] = 1]
  /\ UNCHANGED <<att, gen, live, bind, persisted, chatLast, turn, host, sends, rcr,
                 pc, sj, sg, sAns, sDone, gst, ggen, post, apiAt, aAns, aDone,
                 crashes, adopts, staleWrite, badFail, timeoutHealthy>>

ApiTimeout(j) ==
  /\ api[j] = "wait" /\ aAns[j] = None /\ ~aDone[j]
  /\ api' = [api EXCEPT ![j] = "off"]
  /\ st' = [st EXCEPT ![j] = "queued"]
  /\ UNCHANGED <<att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 turn, host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post,
                 apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

FreshEnqueue(j) ==
  /\ Proto = "today" /\ Mode = "fresh" /\ st[j] = "none"
  /\ st' = [st EXCEPT ![j] = "queued"]
  /\ UNCHANGED <<att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 turn, host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post,
                 api, apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

PCreate(j) ==
  /\ Proto = "proposed" /\ st[j] = "none"
  /\ st' = [st EXCEPT ![j] = "queued"]
  /\ bind' = [bind EXCEPT ![j] = "not_started"]
  /\ UNCHANGED <<att, gen, live, outc, persisted, chatLast, outbox, recv,
                 turn, host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post,
                 api, apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

-----------------------------------------------------------------------------
(* Queue *)

Reclaimable(j) ==
  /\ st[j] = "running" /\ ~live[j] /\ att[j] < MaxAtt
  /\ (Proto = "today" \/ bind[j] = "not_started")

Claim(p, j) ==
  /\ pc[p] = "idle"
  /\ st[j] = "queued" \/ Reclaimable(j)
  /\ st' = [st EXCEPT ![j] = "running"]
  /\ att' = [att EXCEPT ![j] = @ + 1]
  /\ gen' = [gen EXCEPT ![j] = @ + 1]
  /\ live' = [live EXCEPT ![j] = TRUE]
  /\ pc' = [pc EXCEPT ![p] = "claimed"]
  /\ sj' = [sj EXCEPT ![p] = j]
  /\ sg' = [sg EXCEPT ![p] = gen[j] + 1]
  /\ sAns' = [sAns EXCEPT ![p] = None]
  /\ sDone' = [sDone EXCEPT ![p] = FALSE]
  /\ UNCHANGED <<bind, outc, persisted, chatLast, outbox, recv, turn, host, sends,
                 rcr, gst, ggen, post, api, apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

HolderAlive(j) ==
  \/ \E p \in Procs : pc[p] \in {"claimed", "committed", "sent", "waiting"}
                      /\ sj[p] = j /\ sg[p] = gen[j]
  \/ \E p \in Procs : gst[p][j] = "run" /\ ggen[p][j] = gen[j]

Expire(j) ==
  /\ st[j] = "running" /\ live[j]
  /\ LeaseLoss \/ ~HolderAlive(j)
  /\ live' = [live EXCEPT ![j] = FALSE]
  /\ UNCHANGED <<st, att, gen, bind, outc, persisted, chatLast, outbox, recv, turn,
                 host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post, api,
                 apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

\* Under fairness a lease lapses once nobody renews it.
ExpireDead(j) == ~HolderAlive(j) /\ Expire(j)

-----------------------------------------------------------------------------
(* Runner and gateway frame pump *)

RunnerFinish(j) ==
  /\ turn[j] = "exec" /\ host[Chat(j)] # None
  /\ turn' = [turn EXCEPT ![j] = "fin"]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post, api,
                 apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

SinkOn(q, p, j) == q = p /\ pc[q] = "waiting" /\ Chat(sj[q]) = Chat(j)
ApiSinkOn(k, p, j) == api[k] = "wait" /\ apiAt[k] = p /\ Chat(k) = Chat(j)

GwPersist(p, j) ==
  /\ host[Chat(j)] = p /\ turn[j] = "fin"
  /\ turn' = [turn EXCEPT ![j] = "answered"]
  /\ persisted' = [persisted EXCEPT ![j] = TRUE]
  /\ chatLast' = [chatLast EXCEPT ![Chat(j)] = j]
  /\ sAns' = [q \in Procs |-> IF SinkOn(q, p, j) THEN j ELSE sAns[q]]
  /\ aAns' = [k \in Jobs |-> IF ApiSinkOn(k, p, j) THEN j ELSE aAns[k]]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, outbox, recv, host, sends, rcr,
                 pc, sj, sg, sDone, gst, ggen, post, api, apiAt, aDone,
                 crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

GwDone(p, j) ==
  /\ host[Chat(j)] = p /\ turn[j] = "answered"
  /\ turn' = [turn EXCEPT ![j] = "ended"]
  /\ sDone' = [q \in Procs |-> IF SinkOn(q, p, j) THEN TRUE ELSE sDone[q]]
  /\ aDone' = [k \in Jobs |-> IF ApiSinkOn(k, p, j) THEN TRUE ELSE aDone[k]]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 host, sends, rcr, pc, sj, sg, sAns, gst, ggen, post, api, apiAt,
                 aAns, crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

\* Respawn + redelivery (an unanswered prompt only), or runner_gone: the turn
\* is closed with NO done frame.
RunnerCrash(j) ==
  /\ rcr < MaxRunnerCrashes
  /\ host[Chat(j)] # None /\ InFlight(j)
  /\ rcr' = rcr + 1
  /\ \/ /\ Redeliver /\ turn[j] \in {"exec", "fin"}
        /\ turn' = [turn EXCEPT ![j] = "exec"]
        /\ sends' = [sends EXCEPT ![j] = @ + 1]
     \/ /\ turn' = [turn EXCEPT ![j] = "gone"]
        /\ UNCHANGED sends
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 host, pc, sj, sg, sAns, sDone, gst, ggen, post, api, apiAt, aAns,
                 aDone, crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

ProcCrash(p) ==
  /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ pc' = [pc EXCEPT ![p] = "idle"]
  /\ sAns' = [sAns EXCEPT ![p] = None]
  /\ sDone' = [sDone EXCEPT ![p] = FALSE]
  /\ gst' = [gst EXCEPT ![p] = [j \in Jobs |-> None]]
  /\ post' = [post EXCEPT ![p] = None]
  /\ host' = [c \in Chats |-> IF host[c] = p THEN None ELSE host[c]]
  /\ turn' = [j \in Jobs |->
               IF host[Chat(j)] = p
               THEN CASE turn[j] \in {"exec", "fin"} -> "paused"
                      [] turn[j] = "answered"        -> "gone"
                      [] OTHER                       -> turn[j]
               ELSE turn[j]]
  /\ api' = [j \in Jobs |-> IF api[j] = "wait" /\ apiAt[j] = p THEN "off" ELSE api[j]]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 sends, rcr, sj, sg, ggen, apiAt, aAns, aDone, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

-----------------------------------------------------------------------------
(* Today: the agent_response handler and its terminal side effects *)

\* complete()/fail(): token-fenced; the notify runs as a separate step.
TFinish(p, j, o) ==
  /\ pc' = [pc EXCEPT ![p] = "idle"]
  /\ IF st[j] = "running" /\ gen[j] = sg[p]
     THEN TermWrite(j, o, sg[p]) /\ post' = [post EXCEPT ![p] = j] /\ UNCHANGED outbox
     ELSE TermUnchanged

FreshSend(p) ==
  LET j == sj[p] IN
  /\ Proto = "today" /\ Mode = "fresh" /\ pc[p] = "claimed"
  /\ host' = [host EXCEPT ![Chat(j)] = p]
  /\ turn' = [turn EXCEPT ![j] = "exec"]
  /\ sends' = [sends EXCEPT ![j] = @ + 1]
  /\ pc' = [pc EXCEPT ![p] = "waiting"]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 rcr, sj, sg, sAns, sDone, gst, ggen, post, api, apiAt, aAns, aDone,
                 crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

\* await_completion: attach (takeover / resume when not hosted here), then
\* the "already ended" check on the post-attach state.
WAttach(p) ==
  LET j == sj[p]
      c == Chat(j)
      took == host[c] # p
      unanswered == turn[j] \in {"exec", "fin", "paused"}
      resend == took /\ unanswered /\ Redeliver
      t2 == CASE resend                          -> "exec"
              [] took /\ turn[j] = "paused"      -> "exec"
              [] took /\ turn[j] = "answered"    -> "gone"
              [] OTHER                           -> turn[j]
      ended == t2 \in {"ended", "gone"}
      early == Step1 /\ ended /\ (chatLast[c] # None \/ t2 = "gone")
      o == IF chatLast[c] # None THEN chatLast[c] ELSE "fail"
  IN
  /\ Proto = "today" /\ Mode = "sync" /\ pc[p] = "claimed" /\ post[p] = None
  /\ host' = [host EXCEPT ![c] = p]
  /\ turn' = [turn EXCEPT ![j] = t2]
  /\ sends' = [sends EXCEPT ![j] = IF resend THEN @ + 1 ELSE @]
  /\ IF early
     THEN TFinish(p, j, o)
     ELSE /\ pc' = [pc EXCEPT ![p] = "waiting"]
          /\ TermUnchanged
  /\ UNCHANGED <<att, gen, live, persisted, chatLast, recv, rcr, sj, sg, sAns, sDone,
                 gst, ggen, api, apiAt, aAns, aDone, crashes, adopts, timeoutHealthy>>

WGotDone(p) ==
  /\ Proto = "today" /\ pc[p] = "waiting" /\ sDone[p] /\ post[p] = None
  /\ TFinish(p, sj[p], IF sAns[p] # None THEN sAns[p] ELSE "fail")
  /\ UNCHANGED <<att, gen, live, persisted, chatLast, recv, turn, host, sends, rcr,
                 sj, sg, sAns, sDone, gst, ggen, api, apiAt, aAns, aDone,
                 crashes, adopts, timeoutHealthy>>

\* A done frame can still reach this sink.
DonePending(p) == host[Chat(sj[p])] = p /\ InFlight(sj[p])

WaitTimeout(p) ==
  LET j == sj[p]
      c == Chat(j)
      o == CASE chatLast[c] # None -> chatLast[c]
             [] sAns[p] # None    -> sAns[p]
             [] OTHER             -> "fail"
  IN
  /\ Proto = "today" /\ pc[p] = "waiting" /\ ~sDone[p] /\ ~DonePending(p)
  /\ post[p] = None
  /\ timeoutHealthy' = [timeoutHealthy EXCEPT ![j] = @ \/ persisted[j]]
  /\ TFinish(p, j, o)
  /\ UNCHANGED <<att, gen, live, persisted, chatLast, recv, turn, host, sends, rcr,
                 sj, sg, sAns, sDone, gst, ggen, api, apiAt, aAns, aDone,
                 crashes, adopts>>

TNotify(p) ==
  /\ post[p] # None
  /\ outbox' = [outbox EXCEPT ![post[p]] = "pending"]
  /\ post' = [post EXCEPT ![p] = None]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, recv, turn,
                 host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, api, apiAt,
                 aAns, aDone, crashes, adopts, staleWrite, badFail, timeoutHealthy,
                 terms>>

TReap(p, j) ==
  /\ Proto = "today"
  /\ st[j] = "running" /\ ~live[j] /\ att[j] >= MaxAtt /\ post[p] = None
  /\ TermWrite(j, "fail", gen[j])
  /\ gen' = [gen EXCEPT ![j] = @ + 1]
  /\ post' = [post EXCEPT ![p] = j]
  /\ UNCHANGED <<att, live, persisted, chatLast, outbox, recv, turn, host, sends, rcr,
                 pc, sj, sg, sAns, sDone, gst, ggen, api, apiAt, aAns, aDone,
                 crashes, adopts, timeoutHealthy>>

-----------------------------------------------------------------------------
(* Proposed: starter, hand-off, gateway owner, reaper *)

PCommit(p) ==
  LET j == sj[p] IN
  /\ Proto = "proposed" /\ pc[p] = "claimed"
  /\ IF ~BindBeforeDispatch
     THEN pc' = [pc EXCEPT ![p] = "committed"] /\ UNCHANGED bind
     ELSE IF st[j] = "running" /\ gen[j] = sg[p] /\ bind[j] = "not_started"
          THEN /\ bind' = [bind EXCEPT ![j] = "dispatching"]
               /\ pc' = [pc EXCEPT ![p] = "committed"]
          ELSE pc' = [pc EXCEPT ![p] = "idle"] /\ UNCHANGED bind
  /\ UNCHANGED <<st, att, gen, live, outc, persisted, chatLast, outbox, recv, turn,
                 host, sends, rcr, sj, sg, sAns, sDone, gst, ggen, post, api, apiAt,
                 aAns, aDone, crashes, adopts, staleWrite, badFail, timeoutHealthy,
                 terms>>

OtherTurnActive(j) == \E k \in Jobs : k # j /\ Chat(k) = Chat(j) /\ InFlight(k)

\* The send goes to the gateway hosting the chat (this process when nobody
\* hosts it), which records the process-local binding.
PSend(p) ==
  LET j == sj[p]
      h == IF host[Chat(j)] = None THEN p ELSE host[Chat(j)]
  IN
  /\ Proto = "proposed" /\ pc[p] = "committed" /\ ~OtherTurnActive(j)
  /\ host' = [host EXCEPT ![Chat(j)] = h]
  /\ turn' = [turn EXCEPT ![j] = "exec"]
  /\ sends' = [sends EXCEPT ![j] = @ + 1]
  /\ gst' = [gst EXCEPT ![h][j] = "run"]
  /\ ggen' = [ggen EXCEPT ![h][j] = sg[p]]
  /\ pc' = [pc EXCEPT ![p] = "sent"]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, recv,
                 rcr, sj, sg, sAns, sDone, post, api, apiAt, aAns, aDone, crashes,
                 adopts, staleWrite, badFail, timeoutHealthy, terms>>

PHandOff(p) ==
  LET j == sj[p]
      expected == IF BindBeforeDispatch THEN "dispatching" ELSE "not_started"
  IN
  /\ Proto = "proposed" /\ pc[p] = "sent"
  /\ pc' = [pc EXCEPT ![p] = "idle"]
  /\ IF st[j] = "running" /\ gen[j] = sg[p] /\ bind[j] = expected
     THEN /\ bind' = [bind EXCEPT ![j] = "running"]
          /\ live' = [live EXCEPT ![j] = TRUE]
          /\ UNCHANGED <<gen, ggen>>
     ELSE UNCHANGED <<bind, gen, live, ggen>>
  /\ UNCHANGED <<st, att, outc, persisted, chatLast, outbox, recv, turn, host, sends,
                 rcr, sj, sg, sAns, sDone, gst, post, api, apiAt, aAns, aDone,
                 crashes, adopts, staleWrite, badFail, timeoutHealthy, terms>>

\* The completion seam for the bound turn. A gateway that no longer hosts the
\* chat (it was taken over) only knows it lost the runner: "unknown".
PGwFinalize(p, j) ==
  LET c == Chat(j)
      o == CASE host[c] # p                   -> "unknown"
             [] KeyedCompletion /\ persisted[j] -> j
             [] KeyedCompletion                -> "unknown"
             [] chatLast[c] # None             -> chatLast[c]
             [] OTHER                          -> "unknown"
      ok == st[j] = "running" /\ (~FenceFinalize \/ gen[j] = ggen[p][j])
  IN
  /\ Proto = "proposed" /\ gst[p][j] = "run"
  /\ AtomicOutbox \/ post[p] = None
  /\ turn[j] \in {"answered", "ended", "gone"} \/ host[c] # p
  /\ gst' = [gst EXCEPT ![p][j] = None]
  /\ IF ok
     THEN TermWrite(j, o, ggen[p][j]) /\ Emit(p, j)
     ELSE TermUnchanged
  /\ UNCHANGED <<att, gen, live, persisted, chatLast, recv, turn, host, sends, rcr,
                 pc, sj, sg, sAns, sDone, ggen, api, apiAt, aAns, aDone, crashes,
                 adopts, timeoutHealthy>>

\* Takeover is per SESSION. AdoptWholeSession: every handed-off binding of the
\* chat moves to q under a new generation in the same transaction, and a
\* takeover never races an in-flight dispatch on that chat. Otherwise only
\* job j moves, leaving the chat's other bound job with a current-generation
\* gateway that no longer hosts its turn.
Moves(j, k) ==
  /\ Chat(k) = Chat(j) /\ st[k] = "running" /\ bind[k] = "running"
  /\ (k = j \/ AdoptWholeSession)

PAdopt(q, j) ==
  LET c == Chat(j)
      resend(k) == Redeliver /\ turn[k] \in {"exec", "fin", "paused"}
  IN
  /\ Proto = "proposed" /\ AllowAdopt /\ adopts < MaxAdopt
  /\ st[j] = "running" /\ bind[j] = "running"
  /\ host[c] # q /\ gst[q][j] = None
  /\ AdoptWholeSession => \A k \in Jobs : Chat(k) = c => bind[k] # "dispatching"
  /\ adopts' = adopts + 1
  /\ gen' = [k \in Jobs |-> IF Moves(j, k) THEN gen[k] + 1 ELSE gen[k]]
  /\ live' = [k \in Jobs |-> IF Moves(j, k) THEN TRUE ELSE live[k]]
  /\ host' = [host EXCEPT ![c] = q]
  /\ gst' = [gst EXCEPT ![q] = [k \in Jobs |-> IF Moves(j, k) THEN "run" ELSE gst[q][k]]]
  /\ ggen' = [ggen EXCEPT ![q] = [k \in Jobs |-> IF Moves(j, k) THEN gen[k] + 1 ELSE ggen[q][k]]]
  /\ turn' = [k \in Jobs |-> IF Moves(j, k) /\ (resend(k) \/ turn[k] = "paused")
                              THEN "exec" ELSE turn[k]]
  /\ sends' = [k \in Jobs |-> IF Moves(j, k) /\ resend(k) THEN sends[k] + 1 ELSE sends[k]]
  /\ UNCHANGED <<st, att, bind, outc, persisted, chatLast, outbox, recv, rcr, pc, sj,
                 sg, sAns, sDone, post, api, apiAt, aAns, aDone, crashes,
                 staleWrite, badFail, timeoutHealthy, terms>>

PReap(p, j) ==
  /\ Proto = "proposed"
  /\ st[j] = "running" /\ ~live[j]
  /\ att[j] >= MaxAtt \/ bind[j] # "not_started"
  /\ AtomicOutbox \/ post[p] = None
  /\ TermWrite(j, IF ReaperRecovers /\ persisted[j] THEN j ELSE "unknown", gen[j])
  /\ gen' = [gen EXCEPT ![j] = @ + 1]
  /\ Emit(p, j)
  /\ UNCHANGED <<att, live, persisted, chatLast, recv, turn, host, sends, rcr, pc, sj,
                 sg, sAns, sDone, gst, ggen, api, apiAt, aAns, aDone, crashes,
                 adopts, timeoutHealthy>>

-----------------------------------------------------------------------------
(* Terminal event delivery: send (receiver records it), then mark. A crash  *)
(* between the two re-sends; a keyed event is deduplicated by the receiver. *)

SweepSend(j) ==
  /\ outbox[j] = "pending" /\ recv[j] < 2
  /\ recv' = [recv EXCEPT ![j] = IF KeyedOutbox THEN 1 ELSE @ + 1]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, outbox, turn,
                 host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post, api,
                 apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

SweepMark(j) ==
  /\ outbox[j] = "pending" /\ recv[j] >= 1
  /\ outbox' = [outbox EXCEPT ![j] = "sent"]
  /\ UNCHANGED <<st, att, gen, live, bind, outc, persisted, chatLast, recv, turn,
                 host, sends, rcr, pc, sj, sg, sAns, sDone, gst, ggen, post, api,
                 apiAt, aAns, aDone, crashes, adopts,
                 staleWrite, badFail, timeoutHealthy, terms>>

-----------------------------------------------------------------------------
Next ==
  \/ \E p \in Procs, j \in Jobs :
       \/ ApiSend(p, j) \/ Claim(p, j) \/ GwPersist(p, j) \/ GwDone(p, j)
       \/ TReap(p, j) \/ PGwFinalize(p, j) \/ PAdopt(p, j) \/ PReap(p, j)
  \/ \E p \in Procs :
       \/ FreshSend(p) \/ WAttach(p) \/ WGotDone(p) \/ WaitTimeout(p) \/ TNotify(p)
       \/ PCommit(p) \/ PSend(p) \/ PHandOff(p) \/ ProcCrash(p)
  \/ \E j \in Jobs :
       \/ ApiReturn(j) \/ ApiTimeout(j) \/ FreshEnqueue(j) \/ PCreate(j)
       \/ Expire(j) \/ RunnerFinish(j) \/ RunnerCrash(j)
       \/ SweepSend(j) \/ SweepMark(j)

Spec == Init /\ [][Next]_vars

\* Faults (Expire, crashes, adoption) are never forced; everything else
\* the protocol relies on eventually happens.
Fairness ==
  /\ \A p \in Procs, j \in Jobs :
       /\ WF_vars(Claim(p, j)) /\ WF_vars(GwPersist(p, j)) /\ WF_vars(GwDone(p, j))
       /\ WF_vars(PGwFinalize(p, j)) /\ WF_vars(PReap(p, j)) /\ WF_vars(TReap(p, j))
  /\ \A p \in Procs :
       /\ WF_vars(PCommit(p)) /\ WF_vars(PSend(p)) /\ WF_vars(PHandOff(p))
       /\ WF_vars(TNotify(p))
  /\ \A j \in Jobs :
       /\ WF_vars(ExpireDead(j)) /\ WF_vars(RunnerFinish(j))
       /\ WF_vars(SweepSend(j)) /\ WF_vars(SweepMark(j))

FairSpec == Spec /\ Fairness

-----------------------------------------------------------------------------
(* Properties *)

\* A job's prompt reaches a runner at most once, across crashes, reclaims,
\* takeovers and redelivery.
AtMostOneDispatch == \A j \in Jobs : sends[j] <= 1

\* Every terminal write is made by the holder of the current generation.
FencedFinalize == \A j \in Jobs : ~staleWrite[j]

\* A job that reports an answer reports its own turn's answer.
OutcomeIsOwnTurn == \A j \in Jobs : outc[j] \in Jobs => outc[j] = j

\* A turn whose answer was durable is never turned into a failed job.
DurableCompletionNotFailed == \A j \in Jobs : ~badFail[j]

\* One terminal transition and one logical terminal event per job.
OneTerminalEvent == \A j \in Jobs : terms[j] <= 1 /\ recv[j] <= 1

\* A terminal job has its event recorded durably, or a live process still
\* about to record it (a crash there loses it).
TerminalEventRecorded ==
  \A j \in Jobs : Terminal(j) => (outbox[j] # None \/ \E p \in Procs : post[p] = j)

\* The wait timeout never fires on a turn whose answer was already durable.
NoWaitTimeoutOnHealthyCompletion == \A j \in Jobs : ~timeoutHealthy[j]

\* Liveness (FairSpec): a created job ends, and its terminal event is delivered.
JobResolves == \A j \in Jobs : st[j] = "queued" ~> Terminal(j)
EventualDelivery == \A j \in Jobs : Terminal(j) ~> outbox[j] = "sent"

Sym == Permutations(Procs)
=============================================================================
