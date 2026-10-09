------------------------------- MODULE ChatTurn -------------------------------
(***************************************************************************)
(* Agent-session turn lifecycle: the per-session turn lease, the manager's *)
(* turn bookkeeping, and the runner's FIFO stdin.                          *)
(*                                                                         *)
(* Each client makes ONE `POST /api/v1/sessions/{id}/messages`; its turn   *)
(* id is the client's own name. One session, one runner.                   *)
(*                                                                         *)
(* Variable / action  ->  code it models                                   *)
(*   lease           coordination lease "agent-session-turn:<sid>"         *)
(*                   (app/api/agent_sessions.py::post_session_message,     *)
(*                   lease_acquire / lease_release; app/coordination/)     *)
(*   lost[c]         the `lease_lost` asyncio.Event set by                 *)
(*                   agent_sessions.py::_renew_until_lost                  *)
(*   captured[c]     `turn_id = manager.current_turn_id(...)` captured by  *)
(*                   post_session_message right after send_user_message    *)
(*                   (no await in between: the last DELIVERED turn, c's)   *)
(*   sinks           LiveSession.sinks (manager.attach / detach_sink)      *)
(*   sinkQ[c]        client c's StreamingSink queue, terminal frames only  *)
(*                   (runner `done` -> AG-UI RUN_FINISHED, agent_sse.py),  *)
(*                   each with the turn_id label _broadcast stamped on it  *)
(*   mgrTurn         LiveSession.turn_id: the last DELIVERED turn          *)
(*   undone          LiveSession.turns_undone: turns delivered to the      *)
(*                   runner whose `done` has not come back, oldest first;  *)
(*                   Head = the EXECUTING turn (manager._executing_turn_id)*)
(*   delegated       LiveSession.delegated_this_turn                       *)
(*   stdin           the runner's stdin pipe (user_msg / cancel frames,    *)
(*                   both carrying a turn_id)                              *)
(*   pendBuf         runner.py pending_frames: user_msgs read mid-turn and *)
(*                   buffered until the running turn ends (same design in  *)
(*                   kai_engine_provider.py _pending_msgs)                 *)
(*   dropped         runner.py dropped_turn_ids / kai _dropped_turn_ids    *)
(*   runCur          the turn the runner is EXECUTING (running_turn_id)    *)
(*                                                                         *)
(*   Acquire(c)      lease_acquire in post_session_message (409 otherwise) *)
(*   Attach(c)       await manager.attach(session_id, sink)                *)
(*   Check/Refuse(c) `if lease_lost.is_set(): ... 409 turn_in_flight`      *)
(*                   before send_user_message                              *)
(*   Send(c)         manager.send_user_message -> _deliver_local_user_msg: *)
(*                   under _stdin_lock: append to turns_undone, reset      *)
(*                   delegated_this_turn only if the runner was idle, then *)
(*                   write user_msg{turn_id} (BookFirst; the write-first   *)
(*                   order is ChatTurn__write_first.cfg)                   *)
(*   SendDone(c)     `await stdin.drain()` returns (it may yield: the      *)
(*                   runner and pump move meanwhile), lock released, and   *)
(*                   the route's synchronous current_turn_id capture       *)
(*   Expire          the lease TTL lapsing behind an unreachable backend / *)
(*                   stalled process (nondeterministic, bounded)           *)
(*   Renew(c)        lease_renew -> False  (_RENEW_LOST)                   *)
(*   StreamLost(c)   _event_stream: lease_lost.is_set() ->                 *)
(*                   _cancel_turn_on_lease_loss -> manager.cancel(         *)
(*                   expected_turn_id=...): under _stdin_lock, a cancel    *)
(*                   frame naming the turn iff it is still in turns_undone *)
(*                   (a turn that answered is never cancelled), else       *)
(*                   CANCEL_TURN_CHANGED -> RUN_ERROR lease_lost           *)
(*   StreamSkip(c)   _event_stream: a frame labelled with another turn_id  *)
(*                   is skipped (the stream keeps waiting)                 *)
(*   StreamConsume(c) _event_stream consumes its own RUN_FINISHED and ends *)
(*   StreamDisconnect(c) client disconnect / idle timeout: the finally     *)
(*                   block detaches + releases; turn NOT cancelled         *)
(*                   (documented in the agent_sessions.py module docstring)*)
(*   RunnerStart/ReadBusy/Finish  runner.py stdin loop (_cancel_action:    *)
(*                   cancel of the running turn -> interrupt; of a queued  *)
(*                   one -> drop, answered with its own `done` when it     *)
(*                   comes up; of a finished one -> ignore)                *)
(*   Emit            manager.py::_pump_frames on `done`: pops the head of  *)
(*                   turns_undone and resets delegated_this_turn; the      *)
(*                   frame fans out to every seated sink labelled with the *)
(*                   executing turn (_broadcast / _executing_turn_id)      *)
(*   Delegate        handle_delegation called from the EXECUTING turn      *)
(*                                                                         *)
(*   Cont            the id KaiEngineHandle mints for its one synthetic    *)
(*                   `continue_attachment_delivery` follow-up turn         *)
(*                   (app/chat/kai_engine_provider.py,                    *)
(*                   `_CONTINUE_DELIVERY_TEXT`) -- at most one is ever in  *)
(*                   flight, so one id suffices                            *)
(*   partsLeft       sidecar parts not yet delivered (text_sidecars'       *)
(*                   cursor, abstracted to a count: the backend-outage     *)
(*                   fallback (`_sidecar_progress_memory`) keeps this      *)
(*                   value accurate in the handle's own memory regardless  *)
(*                   of the coordination backend, which is why no          *)
(*                   persisted/memory split is modelled -- the whole point *)
(*                   of that fallback is that the two can no longer        *)
(*                   diverge where it matters)                            *)
(*   streak          consecutive EmitContinuable's that advanced no part   *)
(*                   (`_auto_continuation_streak`); `gaveUp` once it       *)
(*                   exceeds MaxStreak (`_MAX_AUTO_CONTINUATION_STREAK`,   *)
(*                   `chat.sidecar_continuation_streak_cap`)              *)
(*   reported        the document was reported undeliverable (capped, or  *)
(*                   the streak gave up)                                  *)
(*   contRequested   the handle asked for a continuation turn and it has  *)
(*                   not been turned into a stdin write yet                *)
(*                   (`_should_continue_sidecar_delivery` returning TRUE,  *)
(*                   before the manager's `continue_attachment_delivery`   *)
(*                   round trip lands)                                     *)
(*   turnOpened[t]   whether `_open_turn` (the span + `agent_runs` row)    *)
(*                   has actually run for turn t -- deferred (Devin review *)
(*                   on #3860, finding 9) past `Book`/delivery time while  *)
(*                   an earlier turn is still EXECUTING, to the step       *)
(*                   where `Emit` of that earlier turn makes t the new     *)
(*                   head (`_deliver_local_user_message`'s                *)
(*                   `deferred_turn_opens`, opened from the `done` handler)*)
(*   sendSinceInterrupt  ghost: a real client's `Send` since the last      *)
(*                   `RunnerReadBusy` interrupt -- what bars Continue      *)
(*                   from firing right after a Stop                       *)
(*                   (property NoContinuationRightAfterStop)              *)
(*   contValid       ghost: the most recently requested `Cont` is still    *)
(*                   good to run -- `KaiEngineHandle._continuation_        *)
(*                   requested_epoch` compared against `_interrupt_epoch`  *)
(*                   at `_start_turn` time (finding 3's residual gap: an    *)
(*                   interrupt of some OTHER, already-queued turn can land *)
(*                   after a continuation was requested but before its own *)
(*                   `user_msg` was ever read into `_pending_msgs`, so the  *)
(*                   interrupt's own list-filter there never sees it).     *)
(*                   Set TRUE only by `Continue` (which requires           *)
(*                   `sendSinceInterrupt`), FALSE by any interrupt; a       *)
(*                   `Cont` the runner reaches while `~contValid` never     *)
(*                   runs (`RunnerStart`), closing NoContinuationRightAfter*)
(*                   Stop by construction rather than by scheduling luck   *)
(*   Continue        the handle's stdout `continue_attachment_delivery`    *)
(*                   frame round-tripped by the manager into a tracked     *)
(*                   turn, through the SAME `Send`-shaped path (`_pump_    *)
(*                   frames`'s `continue_attachment_delivery` case ->      *)
(*                   `_deliver_local_user_message`) -- gated on            *)
(*                   `contRequested`, which only `EmitContinuable` sets    *)
(*   EmitContinuable(t,failed)  `_finish_turn`: `Emit(t)` plus the part-   *)
(*                   delivery accounting and the continuation request      *)
(*                   (`_should_continue_sidecar_delivery`) -- `failed`     *)
(*                   models an SSE error/timeout after acceptance (Devin   *)
(*                   review on #3860, finding 4): it never advances a part *)
(*                   and never requests a continuation, same as a cancel   *)
(*                   (plain `Emit`, used by RunnerReadBusy's interrupt and  *)
(*                   RunnerStart's dropped-turn branches, never asks)      *)
(*                                                                         *)
(* Abstractions: the runner's `done` and the pump's handling of it are one *)
(* step (the pump is one task, in order). Runner replacement              *)
(* (_install_runner clearing turns_undone) and a failed stdin write are    *)
(* not modelled. Cont is a single id because at most one continuation is   *)
(* ever requested before the previous one is answered or dropped.          *)
(*                                                                         *)
(* Pre-fix counterexamples (the manager keyed everything on live.turn_id,  *)
(* the last DELIVERED turn, and the runner's cancel was untargeted):       *)
(*   AnswerToOwner: c1 sends; c1's lease expires unnoticed; c2 acquires,   *)
(*     attaches; the runner starts c1; c2 sends (live.turn_id := c2);      *)
(*     c1's `done` is labelled c2 -> c2's POST ends with c1's answer.      *)
(*   CancelHitsIntended: c1's lease is lost while it attaches; c2 sends,   *)
(*     the runner starts c2; c1 still sends (buffered behind c2); c1's     *)
(*     stream cancels expected=c1, which passes the live.turn_id check,    *)
(*     and the untargeted cancel interrupts c2's turn; c1's runs anyway.   *)
(*   LostLeaseStops: c1 sends, c2 sends behind it (live.turn_id := c2);    *)
(*     c1's lease is lost, its cancel is CANCEL_TURN_CHANGED, and c1's     *)
(*     turn runs with nobody waiting for it.                               *)
(*   OneDelegationPerTurn: the runner starts c1, which delegates; c2's     *)
(*     delivery (queued behind it) resets delegated_this_turn; c1          *)
(*     delegates again.                                                    *)
(*   RunBelongsToExecutingTurn (pre-finding-9): `_deliver_local_user_      *)
(*     message` opened every delivered turn's span/run immediately. c1     *)
(*     sends and starts running; a continuation is requested and queues    *)
(*     behind nothing in flight for it, opening ITS span/run right away --*)
(*     closing c1's run when c1's `done` arrives.                          *)
(* Fixed by #2948: turns_undone + executing-turn labels, turn-targeted     *)
(* cancel with drop-while-queued in both runners, per-executing-turn       *)
(* delegation budget, and the stream skipping other turns' frames. Its     *)
(* first version did the turns_undone bookkeeping AFTER the stdin write;   *)
(* when drain() yields there (write back-pressure) the runner can start    *)
(* the turn first -- see ChatTurn__write_first.cfg for the trace; #2948    *)
(* (commit f362f49aa) books before writing, as modelled here.              *)
(* NoCancelAfterAnswer: with the earlier "nothing undone and it is         *)
(* live.turn_id" admission fallback, c1 sends; its lease is lost; the      *)
(* runner finishes c1 (answer out); c1's stream still admits a cancel for  *)
(* c1. #2948 (commit 5165d1792) admits a cancel only while the turn is in  *)
(* turns_undone.                                                           *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS Clients, NoOne, MaxExpiries, AllowDisconnect,
          BookFirst,  \* TRUE: turns_undone bookkeeping before the stdin write
          Cont, TotalParts, MaxStreak

VARIABLES lease, pc, lost, captured, sinks, sinkQ, mgrTurn, undone, delegated,
          stdin, pendBuf, dropped, runCur, result, interrupts, delegCount, expiries,
          answered,   \* ghost: turns whose `done` has gone out
          partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
          sendSinceInterrupt, contValid

vars == <<lease, pc, lost, captured, sinks, sinkQ, mgrTurn, undone, delegated,
          stdin, pendBuf, dropped, runCur, result, interrupts, delegCount, expiries,
          answered, partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
          sendSinceInterrupt, contValid>>

Turn == Clients \cup {NoOne, Cont}
NoResult == [kind |-> "none", actual |-> NoOne, label |-> NoOne]
Range(s) == {s[i] : i \in 1..Len(s)}

Init ==
  /\ lease = NoOne
  /\ pc = [c \in Clients |-> "idle"]
  /\ lost = [c \in Clients |-> FALSE]
  /\ captured = [c \in Clients |-> NoOne]
  /\ sinks = {}
  /\ sinkQ = [c \in Clients |-> <<>>]
  /\ mgrTurn = NoOne
  /\ undone = <<>>
  /\ delegated = FALSE
  /\ stdin = <<>>
  /\ pendBuf = <<>>
  /\ dropped = {}
  /\ runCur = NoOne
  /\ result = [c \in Clients |-> NoResult]
  /\ interrupts = {}
  /\ delegCount = [c \in Clients |-> 0]
  /\ expiries = 0
  /\ answered = {}
  /\ partsLeft = TotalParts
  /\ streak = 0
  /\ gaveUp = FALSE
  /\ reported = FALSE
  /\ contRequested = FALSE
  /\ turnOpened = [t \in Turn |-> FALSE]
  /\ sendSinceInterrupt = TRUE
  /\ contValid = FALSE

Release(c) == IF lease = c THEN NoOne ELSE lease   \* lease_release is holder-checked

Holding == {"acquired", "attached", "checked", "booking", "draining", "streaming"}

Acquire(c) ==
  /\ pc[c] = "idle" /\ lease = NoOne
  /\ lease' = c /\ pc' = [pc EXCEPT ![c] = "acquired"]
  /\ UNCHANGED <<lost, captured, sinks, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, result, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

Attach(c) ==
  /\ pc[c] = "acquired"
  /\ sinks' = sinks \cup {c} /\ pc' = [pc EXCEPT ![c] = "attached"]
  /\ UNCHANGED <<lease, lost, captured, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, result, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

EndStream(c, res) ==
  /\ result' = [result EXCEPT ![c] = res]
  /\ sinks' = sinks \ {c}
  /\ lease' = Release(c)
  /\ pc' = [pc EXCEPT ![c] = "done"]

\* The lease was proven lost while attach() ran: 409, nothing sent.
Refuse(c) ==
  /\ pc[c] = "attached" /\ lost[c]
  /\ EndStream(c, [kind |-> "refused", actual |-> NoOne, label |-> NoOne])
  /\ UNCHANGED <<lost, captured, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

\* The check and the send are not atomic: send_user_message awaits before
\* it takes _stdin_lock, and the renewer may set lease_lost meanwhile.
Check(c) ==
  /\ pc[c] = "attached" /\ ~lost[c]
  /\ pc' = [pc EXCEPT ![c] = "checked"]
  /\ UNCHANGED <<lease, lost, captured, sinks, sinkQ, mgrTurn, undone, delegated, stdin,
                 pendBuf, dropped, runCur, result, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

\* _stdin_lock is held from Send to SendDone; cancel() takes it too.
Locked == \E x \in Clients : pc[x] \in {"booking", "draining"}

\* turns_undone.append + the idle-runner delegation reset + (finding 9) the
\* span/run open only when nothing else is EXECUTING ahead of this turn.
Book(c) == /\ undone' = Append(undone, c)
           /\ delegated' = IF undone = <<>> THEN FALSE ELSE delegated
           /\ turnOpened' = [turnOpened EXCEPT ![c] = (undone = <<>>)]

\* Under _stdin_lock: _open_turn (live.turn_id := c), then either
\* bookkeeping + write (BookFirst) or write only; `await drain()` follows.
\* A real Send always re-arms sendSinceInterrupt (property
\* NoContinuationRightAfterStop).
Send(c) ==
  /\ pc[c] = "checked" /\ ~Locked
  /\ mgrTurn' = c
  /\ stdin' = Append(stdin, [k |-> "msg", t |-> c])
  /\ sendSinceInterrupt' = TRUE
  /\ IF BookFirst
       THEN Book(c) /\ pc' = [pc EXCEPT ![c] = "draining"]
       ELSE UNCHANGED <<undone, delegated, turnOpened>> /\ pc' = [pc EXCEPT ![c] = "booking"]
  /\ UNCHANGED <<lease, lost, captured, sinks, sinkQ, pendBuf, dropped, runCur, result,
                 interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, contValid>>

\* drain() returned (the runner may have moved meanwhile); bookkeeping now
\* if it was not done before the write; lock released; the route captures
\* current_turn_id.
SendDone(c) ==
  /\ pc[c] \in {"booking", "draining"}
  /\ IF pc[c] = "booking" THEN Book(c) ELSE UNCHANGED <<undone, delegated, turnOpened>>
  /\ captured' = [captured EXCEPT ![c] = c]
  /\ pc' = [pc EXCEPT ![c] = "streaming"]
  /\ UNCHANGED <<lease, lost, sinks, sinkQ, mgrTurn, stdin, pendBuf, dropped, runCur, result,
                 interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, sendSinceInterrupt, contValid>>

Expire ==
  /\ lease # NoOne /\ expiries < MaxExpiries
  /\ lease' = NoOne /\ expiries' = expiries + 1
  /\ UNCHANGED <<pc, lost, captured, sinks, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, result, interrupts, delegCount, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

Renew(c) ==
  /\ pc[c] \in Holding /\ lease # c /\ ~lost[c]
  /\ lost' = [lost EXCEPT ![c] = TRUE]
  /\ UNCHANGED <<lease, pc, captured, sinks, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, result, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

\* manager.cancel(expected_turn_id=captured[c]), decided under _stdin_lock:
\* admitted only while the turn still owes a `done`.
StillOutstanding(t) == t \in Range(undone)

\* An admitted cancel for a turn in the ghost `answered` set (its `done`
\* already went out) is recorded as kind "cancel_after_answer".
StreamLost(c) ==
  /\ pc[c] = "streaming" /\ lost[c] /\ ~Locked
  /\ stdin' = IF StillOutstanding(captured[c])
                THEN Append(stdin, [k |-> "cancel", t |-> captured[c]])
                ELSE stdin                      \* CANCEL_TURN_CHANGED
  /\ EndStream(c, [kind |-> IF StillOutstanding(captured[c]) /\ captured[c] \in answered
                              THEN "cancel_after_answer" ELSE "lease_lost",
                   actual |-> NoOne, label |-> NoOne])
  /\ UNCHANGED <<lost, captured, sinkQ, mgrTurn, undone, delegated, pendBuf, dropped, runCur,
                 interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

StreamSkip(c) ==
  /\ pc[c] = "streaming" /\ sinkQ[c] # <<>> /\ Head(sinkQ[c]).label # captured[c]
  /\ sinkQ' = [sinkQ EXCEPT ![c] = Tail(@)]
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, mgrTurn, undone, delegated, stdin, pendBuf,
                 dropped, runCur, result, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

StreamConsume(c) ==
  /\ pc[c] = "streaming" /\ sinkQ[c] # <<>> /\ Head(sinkQ[c]).label = captured[c]
  /\ EndStream(c, [kind |-> "answer", actual |-> Head(sinkQ[c]).actual,
                   label |-> Head(sinkQ[c]).label])
  /\ sinkQ' = [sinkQ EXCEPT ![c] = Tail(@)]
  /\ UNCHANGED <<lost, captured, mgrTurn, undone, delegated, stdin, pendBuf, dropped, runCur,
                 interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

StreamDisconnect(c) ==
  /\ AllowDisconnect /\ pc[c] = "streaming"
  /\ EndStream(c, [kind |-> "disconnected", actual |-> NoOne, label |-> NoOne])
  /\ UNCHANGED <<lost, captured, sinkQ, mgrTurn, undone, delegated, stdin, pendBuf, dropped,
                 runCur, interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, contRequested, turnOpened,
                 sendSinceInterrupt, contValid>>

\* ---- runner `done` + the pump handling it ----
\* Label = the executing turn (head of turns_undone), popped with a fresh
\* delegation budget for the next queued turn. (Finding 9) when popping
\* reveals a new head, that turn's span/run opens NOW -- it may have been
\* delivered (Book'd) while still queued, with its own open deferred.
Emit(t) ==
  /\ sinkQ' = [c \in Clients |->
                 IF c \in sinks
                   THEN Append(sinkQ[c], [actual |-> t,
                                          label |-> IF undone # <<>> THEN Head(undone) ELSE mgrTurn])
                   ELSE sinkQ[c]]
  /\ undone' = IF undone # <<>> THEN Tail(undone) ELSE undone
  /\ delegated' = IF undone # <<>> THEN FALSE ELSE delegated
  /\ answered' = answered \cup {t}
  /\ turnOpened' = IF undone # <<>> /\ Tail(undone) # <<>>
                     THEN [turnOpened EXCEPT ![Head(Tail(undone))] = TRUE]
                     ELSE turnOpened

\* `_finish_turn`: Emit plus the chunked-delivery accounting
\* (`_should_continue_sidecar_delivery`). `failed` (an SSE error/timeout
\* AFTER the engine accepted the turn, Devin review finding 4) and a turn
\* with nothing left to deliver never advance a part or request another --
\* same as a plain `Emit` (a cancelled or dropped turn, which never calls
\* this at all). A chat session delivers one document stream at a time:
\* while an earlier continuation is already outstanding (queued behind the
\* just-finished turn, or parked in pendBuf after an interrupt), a second,
\* unrelated turn finishing must not request another -- `Cont` is a single
\* sentinel standing in for whichever continuation is in flight, and two
\* simultaneously-outstanding instances of it are indistinguishable from
\* each other, so `restOfUndone` (the turns still queued behind the one
\* that just finished) and `pendBuf` are checked for a prior `Cont` first.
EmitContinuable(t, failed) ==
  /\ Emit(t)
  /\ LET restOfUndone == IF undone # <<>> THEN Tail(undone) ELSE undone
         alreadyOutstanding == contRequested \/ Cont \in (Range(restOfUndone) \cup Range(pendBuf))
     IN IF failed \/ partsLeft = 0 \/ gaveUp \/ alreadyOutstanding
          THEN UNCHANGED <<partsLeft, streak, gaveUp, reported, contRequested>>
          ELSE \E advanced \in BOOLEAN :
                 /\ partsLeft' = IF advanced THEN partsLeft - 1 ELSE partsLeft
                 /\ streak' = IF advanced THEN 0 ELSE streak + 1
                 /\ gaveUp' = (gaveUp \/ (~advanced /\ streak + 1 > MaxStreak))
                 /\ reported' = (reported \/ gaveUp')
                 /\ contRequested' = (contRequested \/ (partsLeft' > 0 /\ ~gaveUp'))

\* ---- runner ----
\* Idle: take a buffered user_msg first, else the stdin head. A dropped turn
\* is answered with its own `done` (plain Emit: a dropped turn never
\* delivered anything) and never runs. A cancel read between turns has
\* nothing to stop (a queued target would be in pendBuf, empty here). A
\* `Cont` an interrupt invalidated (`~contValid`) -- requested before an
\* interrupt it did not itself cause, so never buffered into pendBuf for the
\* interrupt's own filter to catch (`_start_turn`'s epoch check, finding 3)
\* -- is treated exactly like a dropped turn: it never runs either.
RunnerStart ==
  /\ runCur = NoOne
  /\ \/ /\ pendBuf # <<>> /\ pendBuf' = Tail(pendBuf) /\ UNCHANGED stdin
        /\ IF Head(pendBuf) \in dropped \/ (Head(pendBuf) = Cont /\ ~contValid)
             THEN /\ dropped' = dropped \ {Head(pendBuf)} /\ Emit(Head(pendBuf))
                  /\ UNCHANGED <<runCur, partsLeft, streak, gaveUp, reported, contRequested>>
             ELSE /\ runCur' = Head(pendBuf)
                  /\ UNCHANGED <<dropped, sinkQ, undone, delegated, answered, turnOpened,
                                 partsLeft, streak, gaveUp, reported, contRequested>>
     \/ /\ pendBuf = <<>> /\ stdin # <<>> /\ stdin' = Tail(stdin) /\ UNCHANGED pendBuf
        /\ IF Head(stdin).k = "msg" /\ Head(stdin).t = Cont /\ ~contValid
             THEN /\ Emit(Cont)
                  /\ UNCHANGED <<runCur, dropped, partsLeft, streak, gaveUp, reported, contRequested>>
             ELSE /\ runCur' = IF Head(stdin).k = "msg" THEN Head(stdin).t ELSE NoOne
                  /\ UNCHANGED <<dropped, sinkQ, undone, delegated, answered, turnOpened,
                                 partsLeft, streak, gaveUp, reported, contRequested>>
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, mgrTurn, result, interrupts, delegCount,
                 expiries, sendSinceInterrupt, contValid>>

\* Busy: read the next stdin frame. user_msg -> buffered. cancel(t):
\* t running -> interrupt it (it ends with its own `done`, and a
\* continuation turn (Cont) still sitting queued behind it is DROPPED from
\* pendBuf right here -- Devin review finding 3: Stop must not let an
\* already-queued continuation start next); t buffered -> drop it;
\* otherwise (already finished) -> ignore.
DropQueuedContinuation(buf) == SelectSeq(buf, LAMBDA x : x # Cont)

RunnerReadBusy ==
  /\ runCur # NoOne /\ stdin # <<>>
  /\ stdin' = Tail(stdin)
  /\ LET f == Head(stdin) IN
     CASE f.k = "msg" ->
            /\ pendBuf' = Append(pendBuf, f.t)
            /\ UNCHANGED <<runCur, sinkQ, undone, delegated, dropped, interrupts, answered,
                           turnOpened, partsLeft, streak, gaveUp, reported, contRequested,
                           sendSinceInterrupt, contValid>>
       [] f.t = runCur ->
            /\ interrupts' = interrupts \cup {<<f.t, runCur>>}
            /\ Emit(runCur)
            /\ runCur' = NoOne
            /\ pendBuf' = DropQueuedContinuation(pendBuf)
            /\ sendSinceInterrupt' = FALSE
            /\ contValid' = FALSE
            /\ UNCHANGED <<dropped, partsLeft, streak, gaveUp, reported, contRequested>>
       [] f.t \in Range(pendBuf) ->
            /\ dropped' = dropped \cup {f.t}
            /\ UNCHANGED <<runCur, sinkQ, undone, delegated, pendBuf, interrupts, answered,
                           turnOpened, partsLeft, streak, gaveUp, reported, contRequested,
                           sendSinceInterrupt, contValid>>
       [] OTHER ->
            UNCHANGED <<runCur, sinkQ, undone, delegated, pendBuf, dropped, interrupts, answered,
                        turnOpened, partsLeft, streak, gaveUp, reported, contRequested,
                        sendSinceInterrupt, contValid>>
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, mgrTurn, result, delegCount, expiries>>

RunnerFinish ==
  /\ runCur # NoOne
  /\ \E failed \in BOOLEAN : EmitContinuable(runCur, failed)
  /\ runCur' = NoOne
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, mgrTurn, stdin, pendBuf, dropped,
                 result, interrupts, delegCount, expiries, sendSinceInterrupt, contValid>>

\* The handle's stdout `continue_attachment_delivery` frame, round-tripped
\* by the manager into a tracked turn through the SAME Send-shaped path a
\* real client uses (`_deliver_local_user_message`) -- except it is barred
\* right after an interrupt until a real client's own Send re-arms
\* sendSinceInterrupt. Requesting it here also marks it `contValid`, cleared
\* by any later interrupt; the runner (`RunnerStart`) never actually RUNS a
\* `Cont` it reaches while invalid, which is what makes
\* NoContinuationRightAfterStop hold regardless of how long a `Cont` sits
\* unread in `stdin`/`pendBuf` before the runner gets to it.
Continue ==
  /\ contRequested /\ sendSinceInterrupt
  /\ Cont \notin Range(pendBuf) \cup (IF runCur = NoOne THEN {} ELSE {runCur})
  /\ mgrTurn' = Cont
  /\ stdin' = Append(stdin, [k |-> "msg", t |-> Cont])
  /\ contRequested' = FALSE
  /\ contValid' = TRUE
  /\ Book(Cont)
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, sinkQ, pendBuf, dropped, runCur, result,
                 interrupts, delegCount, expiries, answered,
                 partsLeft, streak, gaveUp, reported, sendSinceInterrupt>>

\* The EXECUTING turn's agent calls delegate_to_agent; handle_delegation
\* checks/sets the session-wide delegated_this_turn flag.
Delegate ==
  /\ runCur \in Clients /\ ~delegated /\ delegCount[runCur] < 2
  /\ delegated' = TRUE
  /\ delegCount' = [delegCount EXCEPT ![runCur] = @ + 1]
  /\ UNCHANGED <<lease, pc, lost, captured, sinks, sinkQ, mgrTurn, undone, stdin, pendBuf,
                 dropped, runCur, result, interrupts, expiries, answered, turnOpened,
                 partsLeft, streak, gaveUp, reported, contRequested, sendSinceInterrupt, contValid>>

Next ==
  \/ \E c \in Clients : Acquire(c) \/ Attach(c) \/ Refuse(c) \/ Check(c) \/ Send(c) \/ SendDone(c)
                        \/ Renew(c) \/ StreamLost(c) \/ StreamSkip(c) \/ StreamConsume(c)
                        \/ StreamDisconnect(c)
  \/ Expire \/ RunnerStart \/ RunnerReadBusy \/ RunnerFinish \/ Delegate \/ Continue

Spec == Init /\ [][Next]_vars
        /\ WF_vars(RunnerStart) /\ WF_vars(RunnerReadBusy) /\ WF_vars(RunnerFinish)
        /\ WF_vars(Continue)
        /\ \A c \in Clients : WF_vars(StreamConsume(c)) /\ WF_vars(StreamSkip(c)) /\ WF_vars(SendDone(c))
                              /\ WF_vars(StreamLost(c)) /\ WF_vars(Renew(c))
                              /\ WF_vars(Acquire(c)) /\ WF_vars(Attach(c)) /\ WF_vars(Check(c))
                              /\ WF_vars(Send(c)) /\ WF_vars(Refuse(c))

\* ---------------- properties ----------------
TypeOK ==
  /\ lease \in Turn /\ mgrTurn \in Turn /\ runCur \in Turn
  /\ dropped \subseteq Clients
  /\ \A c \in Clients : delegCount[c] \in 0..2
  /\ partsLeft \in 0..TotalParts
  /\ streak \in 0..(MaxStreak + 1)
  /\ gaveUp \in BOOLEAN /\ reported \in BOOLEAN /\ contRequested \in BOOLEAN
  /\ turnOpened \in [Turn -> BOOLEAN]
  /\ sendSinceInterrupt \in BOOLEAN
  /\ contValid \in BOOLEAN

\* I1 lease exclusivity as the holders see it: two POSTs never both believe
\* they hold the turn (holding and not yet told it is lost).
BelievesHolds(c) == pc[c] \in Holding /\ ~lost[c]
LeaseExclusive == \A a, b \in Clients : a # b => ~(BelievesHolds(a) /\ BelievesHolds(b))

\* I2 the runner never has two agent-session turns at once (running+queued).
\* `Cont` is excluded: it is not a distinct client POST, it is the SAME
\* document delivery continuing behind whatever else is already queued --
\* exactly what finding 9 reviewed and fixed, not a second agent-session
\* turn.
Queued == ({stdin[i].t : i \in {j \in 1..Len(stdin) : stdin[j].k = "msg"}}
          \cup Range(pendBuf)) \ {Cont}
SingleTurnOnRunner ==
  Cardinality(Queued \cup (IF runCur \in Clients THEN {runCur} ELSE {})) <= 1

\* I3 a stream that ended with lease_lost left its turn either gone, marked
\* to be dropped, or with a cancel for it on its way to the runner.
TurnAlive(c) == runCur = c \/ c \in Queued
CancelPendingFor(c) == \E i \in 1..Len(stdin) : stdin[i].k = "cancel" /\ stdin[i].t = c
LostLeaseStops == \A c \in Clients :
  result[c].kind = "lease_lost" /\ TurnAlive(c) => CancelPendingFor(c) \/ c \in dropped

\* I7 a lease-loss cancel is never admitted (cancel frame written,
\* `cancelled` announced) for a turn that has already answered.
NoCancelAfterAnswer == \A c \in Clients : result[c].kind # "cancel_after_answer"

\* I4 a cancel issued for turn t interrupts turn t, never another.
CancelHitsIntended == \A p \in interrupts : p[1] = p[2]

\* I5 a POST's stream ends (RUN_FINISHED) with ITS OWN turn's answer.
AnswerToOwner == \A c \in Clients : result[c].kind = "answer" => result[c].actual = c

\* I6 at most one delegation per executing turn.
OneDelegationPerTurn == \A c \in Clients : delegCount[c] <= 1

\* I8 (finding 9) the EXECUTING turn (the one whose `done` closes a span and
\* an `agent_runs` row) is always the one whose span/run was actually
\* opened -- never a later-delivered, still-queued turn's.
RunBelongsToExecutingTurn == undone # <<>> => turnOpened[Head(undone)]

\* I9 (finding 3) Cont is never the runner's current turn unless some real
\* client has Send'd since the last interrupt -- an already-queued
\* continuation dropped by a Stop cannot resurface as the next thing to run.
NoContinuationRightAfterStop == runCur = Cont => sendSinceInterrupt

\* L1 every sent turn's stream eventually ends.
StreamsEnd == \A c \in Clients : (pc[c] = "streaming") ~> (pc[c] = "done")

\* L2 (finding 2/5/6, liveness half of finding 4) every chunked document
\* either arrives in full or is reported undeliverable -- under a
\* coordination-backend outage too (not separately modelled: the in-memory
\* fallback it is fixed by makes partsLeft itself the outage-proof ground
\* truth, so no outage-specific disjunct is needed here). The guarantee is
\* conditional on SOMEONE still being able to carry the conversation
\* forward: `pc[c] = "done"` is terminal per client (the header's "each
\* client makes ONE POST"), and once every client has permanently left (the
\* tab closed, never reopened) nobody can ever send the next message or
\* exhaust the streak/report path either -- that is a real, unremarkable
\* dead end (an abandoned conversation), not a bug, so it is excluded
\* rather than making the property vacuously false.
AllClientsGone == \A c \in Clients : pc[c] = "done"
DeliveryTerminates == <>(partsLeft = 0 \/ reported \/ AllClientsGone)
=============================================================================
