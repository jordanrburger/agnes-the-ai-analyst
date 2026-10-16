---------------------------- MODULE PersonalAgent ----------------------------
(***************************************************************************)
(* The personal artifact agent: artifact events -> per-person batches ->   *)
(* wakes (one LLM loop each) -> staged intents -> finalize -> outbox ->    *)
(* inbox / digest. Models main today plus the pending changes:             *)
(*   Budget = "d2"      budget admission before a wake, 15-minute budget   *)
(*                      retry, once-per-month notice                       *)
(*                      (branch feat/personal-agent-budget-fix)            *)
(*   Retention = "d2"   event purge spares waiting work (same branch)      *)
(*   Audience = TRUE    D1 eligibility by groups, undelivered messages     *)
(*                      dropped while excluded                             *)
(*                      (branch feat/personal-agent-audience)              *)
(*   D5 = TRUE          one notice per (recipient, mention/share), written *)
(*                      with the event only while the recipient's agent is *)
(*                      live and within budget; no notice = the standard   *)
(*                      path owns it and the agent never sees it; else the *)
(*                      agent message or the 5-minute fallback claims it;  *)
(*                      D5Mixed = "deliver": a message that also covers    *)
(*                      unnotified events is sent, so it may repeat a      *)
(*                      mention ("skip" would lose the other events)       *)
(* Fixes this model proposes are switches too: StaleIntents = "drop",      *)
(* AtomicDelivery = TRUE, Undecided = "bounded".                          *)
(*                                                                         *)
(* Abstractions. Events are 1..N in position order (write + sequencer is   *)
(* one step); one artifact, so access is one revoked[p] flag and following *)
(* is one following[p] flag. Time: Tick makes every "soon" retry due (the  *)
(* 10/15-minute retries, batch window, fallback delay), NewDay resets the  *)
(* daily wake count and the digest date, NewMonth resets spend. One model  *)
(* call costs one budget unit and its reservation is never released (an    *)
(* unknown or stale reservation stays outstanding for the month, as in the *)
(* code), so spent = settled + outstanding. The LLM is nondeterministic:   *)
(* each call stages one message (any non-empty subset of the events it was *)
(* given) or one digest item, or ends the loop. History variables (hist,   *)
(* pollStart, badPurge) record a bad step when it happens.                 *)
(*                                                                         *)
(* Action -> code                                                          *)
(*   Emit           src/artifacts/events.py::record_event, build_event     *)
(*                  (MentionEvents and ShareEvents are the recipient-      *)
(*                  audience events: one MentionTarget each; D5 writes     *)
(*                  their notice in the same step, D5: only when the       *)
(*                  recipient's agent is live and admits a call:           *)
(*                  src/personal_agent/notices.py::open_notice),           *)
(*                  (nothing recorded while the switch is off), mention    *)
(*                  rows src/repositories/artifact_comments_pg.py::        *)
(*                  _write_events, share rows events.py::                  *)
(*                  record_share_events; positions: src/repositories/      *)
(*                  artifact_events_pg.py::assign_positions                *)
(*   Claim(p)       src/personal_agent/batches.py::sweep -> _claim_for:    *)
(*                  open_for_user, _wake_allowed (_under_daily_cap),       *)
(*                  src/artifacts/feed.py::authorized_feed over            *)
(*                  artifact_events_pg.py::candidates_for_user (follow /   *)
(*                  recipient in SQL; access, own-action and thread        *)
(*                  visibility in Python; scanned-but-hidden events are    *)
(*                  passed by next_after), D5: notices.py::agent_events    *)
(*                  drops recipient events without an open notice,         *)
(*                  advance_checkpoint_direct when                         *)
(*                  nothing is visible, src/repositories/                  *)
(*                  personal_agent_batches_pg.py::claim. d2: spend.admits  *)
(*                  refused -> the batch is inserted deferred "budget"     *)
(*                  (retry +15 min) and spend.notify_exhausted             *)
(*   WakeStart(p)   src/personal_agent/wake.py::run_wake: take_over,       *)
(*                  record_wake_start, live_reason (not live -> finalize   *)
(*                  with every member unfinished), _load_events (members   *)
(*                  missing from the feed become "inaccessible").          *)
(*                  StaleIntents = "drop" is the proposed fix: take_over   *)
(*                  drops intents staged by an earlier wake                *)
(*   Reserve(p)     wake.py::_model_loop: live_reason, then                *)
(*                  src/personal_agent/spend.py::reserve (locked           *)
(*                  settled+outstanding+bound <= cap). Refused: main defers*)
(*                  "budget" to batches.next_period_start, d2 to +15 min   *)
(*                  and spend.notify_exhausted                             *)
(*   ModelStep(p)   wake.py::_model_loop call_messages + _dispatch:        *)
(*                  _message_owner / _digest_add -> _stage ->              *)
(*                  personal_agent_batches_pg.py::stage_intent (upsert on  *)
(*                  (batch_id, kind, semantic_key); message key = artifact *)
(*                  + event-id set, digest key = event id); no tool use -> *)
(*                  complete; max_model_calls reached after intents ->     *)
(*                  complete; call failure -> spend.mark_unknown + model   *)
(*                  error deferral (+10 min); Undecided: the next call's   *)
(*                  input bound exceeds max_input_tokens (_Stop(None)) or  *)
(*                  max_model_calls ends on read-only tools, so every      *)
(*                  fitted event stays unfinished and finalize defers      *)
(*                  "caps" (+batch_window). Undecided = "bounded" is the   *)
(*                  proposed fix: the second undecided wake of a batch     *)
(*                  disposes of the rest instead of deferring again        *)
(*   FinalizeWith   src/personal_agent/batches.py::finalize: staged ->     *)
(*                  final/dropped (live_reason + owner_reads.py::          *)
(*                  deps_still_valid), dispositions, insert_outbox /       *)
(*                  insert_digest_item, finish, advance_checkpoint, one tx *)
(*                  (D5: notices.py::hasten_on makes the notice of every   *)
(*                  member not "messaged" due at once)                     *)
(*   Crash(p)       the wake's worker dies; intents already staged stay    *)
(*   Strand(p)      batches.py::sweep -> personal_agent_batches_pg.py::    *)
(*                  stranded + defer(reason="wake_failed", +15 min)        *)
(*   Reopen(p)      batches.py::sweep deferred_ready loop: live_reason,    *)
(*                  _under_daily_cap, (d2) spend.admits else postpone +    *)
(*                  notify_exhausted, reopen, enqueue_wake                 *)
(*   DClaim/DStore  src/personal_agent/delivery.py::deliver: _gate ->      *)
(*                  _blocked (live_reason, deps_still_valid), _claim_inbox *)
(*                  (main: claim_inbox_within_limit; d2: claim_destination;*)
(*                  the daily message cap itself is not modelled), then    *)
(*                  _store_inbox in a later round trip with no recheck.    *)
(*                  AtomicDelivery = TRUE: _deliver_message_inbox, the     *)
(*                  outbox claim, notices.py::claim_for_message and the    *)
(*                  inbox row in one transaction (D5)                      *)
(*   DRegate        deliver() retried on an "uncertain" row not yet in the *)
(*                  inbox: _gate refuses -> _skip_unsent                   *)
(*   DigestClaim    src/personal_agent/digest.py::enqueue_due/due_users,   *)
(*                  run_digest_job -> personal_agent_digests_pg.py::claim  *)
(*                  (one digest per (user, local date))                    *)
(*   DigestDeliver  delivery.py::deliver digest branch -> mark_delivered   *)
(*   DigestRelease  delivery.py::_gate -> _release_digest ->               *)
(*                  personal_agent_digests_pg.py::release                  *)
(*   StdNotify      today: mentions app/worker/kinds_artifact_mentions.py::*)
(*                  run_mention_delivery; shares app/api/sharing.py ->     *)
(*                  src/artifacts/share_notify.py::notify_new_grantees.    *)
(*                  Both send regardless of the agent. D5: they skip the   *)
(*                  inbox and chat when a notice exists (mention_owned,    *)
(*                  share_owned), so they send only for no notice          *)
(*   Fallback       D5 only: notices.py::run_fallback from batches.py::    *)
(*                  sweep before its switch guard; claims open -> fallback *)
(*                  with the inbox row; no access -> cancelled             *)
(*   Purge(e)       src/artifacts/follows.py::run_maintenance_job ->       *)
(*                  artifact_events_pg.py::purge_older_than (main: age     *)
(*                  only; d2: spares positions after the checkpoint of an  *)
(*                  agent with an open batch, or paused with an active     *)
(*                  account; the 365-day ceiling is not modelled). Age is  *)
(*                  abstracted away: any event may become old              *)
(*   Pause/Resume   app/api/artifact_follows.py::_set_pause ->             *)
(*                  personal_agents_pg.set_state                           *)
(*   Exclude/Readmit D1 src/personal_agent/audience.py::audience_decision, *)
(*                  enforced in owner_reads.py::_live_owner                *)
(*   SwitchOff/On   app/switches.py personal_artifact_agent                *)
(*   Revoke         artifact access removed (deps / feed recheck)          *)
(*   Unfollow       src/artifacts/follows.py::unfollow (suppressed)        *)
(*   RaiseBudget    admin raises personal_agent.autonomous_budget_usd      *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
  People, N, MentionEvents, ShareEvents, MentionTarget, OwnEvents, OwnActor, InitBound,
  Budget, Retention, Audience, D5, D5Mixed, StaleIntents, LlmOverlap,
  AtomicDelivery, CapInit, CapRaised, MaxWakes, MaxCalls, MaxCrashes,
  MaxModelErrors, MaxEnv, MaxMonths, AllowPause, AllowSwitch, AllowExclude,
  AllowRevoke, AllowUnfollow, AllowPurge, Undecided

Events == 1..N
Dispositions == {"messaged", "digest", "unimportant", "inaccessible", "skipped"}

VARIABLES
  nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
  binding, excluded, following, revoked, rel,
  checkpoint, fate, bstate, bmem, bto, bdue, loaded,
  wk, calls, staged,
  ob, dItems, dState, dSent,
  spent, wakeStarts, notice,
  oldSent, obl, oblDue,
  hist, pollStart, badPurge, undec

vars == << nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
           binding, excluded, following, revoked, rel,
           checkpoint, fate, bstate, bmem, bto, bdue, loaded,
           wk, calls, staged,
           ob, dItems, dState, dSent,
           spent, wakeStarts, notice,
           oldSent, obl, oblDue,
           hist, pollStart, badPurge, undec >>

RecipientEvents == MentionEvents \cup ShareEvents
IsRecipient(e) == e \in RecipientEvents
Emitted == 1..nEmitted
Max(S) == CHOOSE x \in S : \A y \in S : y <= x

Candidate(p, e) == IF IsRecipient(e) THEN p = MentionTarget ELSE following[p]
Own(p, e) == e \in OwnEvents /\ p = OwnActor
Scanned(p, e) == e \in Emitted /\ e \notin unrec /\ e \notin purged /\ Candidate(p, e)
Visible(p, e) == Scanned(p, e) /\ ~revoked[p] /\ ~Own(p, e)

LiveReason(p) ==
  IF ~switchOn THEN "feature_off"
  ELSE IF binding[p] # "active" THEN "paused"
  ELSE IF Audience /\ excluded[p] THEN "audience"
  ELSE "none"
Live(p) == LiveReason(p) = "none"
AgentSees(p, e) == ~D5 \/ ~IsRecipient(e) \/ obl[p][e] = "open"
Admits(p) == spent[p] + 1 <= cap
Waiting(p) == bstate[p] # "none" \/ binding[p] = "paused" \/ (Audience /\ excluded[p])

GateVerdict(p) ==
  LET r == LiveReason(p) IN
  IF r \in {"paused", "audience"} THEN "dropped"
  ELSE IF r = "feature_off" THEN "deferred"
  ELSE IF revoked[p] THEN "dropped"
  ELSE "ok"

Todo(p) == {e \in loaded[p] : fate[p][e] = "none"}
MineCovered(p) == UNION {i.s : i \in {j \in staged[p] : j.mine}}

SentCover(p, e) == Cardinality({S \in SUBSET Events : ob[p][S] = "sent" /\ e \in S})
Notif(p, e) == oldSent[p][e] + (IF obl[p][e] = "fallback" THEN 1 ELSE 0) + SentCover(p, e)

-----------------------------------------------------------------------------
Init ==
  /\ nEmitted = 0 /\ unrec = {} /\ purged = {} /\ switchOn = TRUE
  /\ cap = CapInit /\ months = 0 /\ env = 0 /\ crashes = 0 /\ mErrors = 0
  /\ binding = [p \in People |-> IF p \in InitBound THEN "active" ELSE "none"]
  /\ excluded = [p \in People |-> FALSE]
  /\ following = [p \in People |-> TRUE]
  /\ revoked = [p \in People |-> FALSE]
  /\ rel = [p \in People |-> [e \in Events |-> FALSE]]
  /\ checkpoint = [p \in People |-> 0]
  /\ fate = [p \in People |-> [e \in Events |-> "none"]]
  /\ bstate = [p \in People |-> "none"]
  /\ bmem = [p \in People |-> {}]
  /\ bto = [p \in People |-> 0]
  /\ bdue = [p \in People |-> "now"]
  /\ loaded = [p \in People |-> {}]
  /\ wk = [p \in People |-> "none"]
  /\ calls = [p \in People |-> 0]
  /\ staged = [p \in People |-> {}]
  /\ ob = [p \in People |-> [S \in SUBSET Events |-> "absent"]]
  /\ dItems = [p \in People |-> {}]
  /\ dState = [p \in People |-> "none"]
  /\ dSent = [p \in People |-> 0]
  /\ spent = [p \in People |-> 0]
  /\ wakeStarts = [p \in People |-> 0]
  /\ notice = [p \in People |-> 0]
  /\ oldSent = [p \in People |-> [e \in Events |-> 0]]
  /\ obl = [p \in People |-> [e \in Events |-> "none"]]
  /\ oblDue = [p \in People |-> [e \in Events |-> FALSE]]
  /\ hist = {}
  /\ pollStart = FALSE
  /\ badPurge = FALSE
  /\ undec = [p \in People |-> 0]

-----------------------------------------------------------------------------
Emit ==
  /\ nEmitted < N
  /\ LET e == nEmitted + 1 IN
     /\ nEmitted' = e
     /\ unrec' = IF switchOn THEN unrec ELSE unrec \cup {e}
     /\ rel' = [p \in People |-> [rel[p] EXCEPT ![e] =
                  switchOn /\ binding[p] # "none" /\ Candidate(p, e) /\ ~Own(p, e) /\ ~revoked[p]]]
     /\ obl' = IF D5 /\ IsRecipient(e) /\ Live(MentionTarget) /\ Admits(MentionTarget)
                  /\ ~Own(MentionTarget, e)
               THEN [obl EXCEPT ![MentionTarget][e] = "open"] ELSE obl
  /\ UNCHANGED << purged, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked,
                  checkpoint, fate, bstate, bmem, bto, bdue, loaded, wk, calls, staged,
                  ob, dItems, dState, dSent, spent, wakeStarts, notice, oldSent, oblDue,
                  hist, pollStart, badPurge , undec >>

Claim(p) ==
  /\ Live(p) /\ bstate[p] = "none" /\ wk[p] = "none"
  /\ wakeStarts[p] < MaxWakes
  /\ LET C == {e \in Emitted : e > checkpoint[p] /\ Scanned(p, e)}
         V == {e \in C : Visible(p, e) /\ AgentSees(p, e)}
         admitted == Budget = "main" \/ Admits(p)
     IN
     /\ C # {}
     /\ fate' = [fate EXCEPT ![p] = [e \in Events |->
                   IF e \in C \ V THEN "skipped" ELSE fate[p][e]]]
     /\ IF V = {}
        THEN /\ checkpoint' = [checkpoint EXCEPT ![p] = Max(C)]
             /\ UNCHANGED << bstate, bmem, bto, bdue, notice >>
        ELSE /\ bstate' = [bstate EXCEPT ![p] = IF admitted THEN "claimed" ELSE "deferred"]
             /\ bmem' = [bmem EXCEPT ![p] = V]
             /\ bto' = [bto EXCEPT ![p] = Max(C)]
             /\ bdue' = [bdue EXCEPT ![p] = IF admitted THEN "now" ELSE "soon"]
             /\ notice' = [notice EXCEPT ![p] = IF admitted THEN @ ELSE 1]
             /\ UNCHANGED checkpoint
  /\ UNCHANGED << nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, loaded, wk, calls, staged,
                  ob, dItems, dState, dSent, spent, wakeStarts, oldSent, obl, oblDue,
                  hist, pollStart, badPurge , undec >>

Hasten(p, E) == [oblDue EXCEPT ![p] = [e \in Events |-> oblDue[p][e] \/ (e \in E /\ obl[p][e] = "open")]]

FinalizeWithU(p, st, complete, reason, due, undecided) ==
  LET inactive == ~Live(p)
      fin == {i \in st : ~inactive /\ ~revoked[p]}
      drop == st \ fin
      msgs == {i.s : i \in {j \in fin : j.k = "message"}}
      msgCov == UNION msgs
      digCov == UNION {i.s : i \in {j \in fin : j.k = "digest"}}
      dropCov == IF inactive THEN {} ELSE UNION {i.s : i \in drop}
      newFate == [e \in Events |->
        IF e \notin bmem[p] \/ fate[p][e] # "none" THEN fate[p][e]
        ELSE IF e \in msgCov THEN "messaged"
        ELSE IF e \in digCov THEN "digest"
        ELSE IF e \in dropCov THEN "inaccessible"
        ELSE IF e \notin loaded[p] THEN "inaccessible"
        ELSE IF complete THEN "unimportant"
        ELSE "none"]
      unfinished == \E e \in bmem[p] : newFate[e] = "none"
  IN
  /\ fate' = [fate EXCEPT ![p] = newFate]
  /\ ob' = [ob EXCEPT ![p] = [S \in SUBSET Events |->
              IF S \in msgs /\ ob[p][S] = "absent" THEN "pending" ELSE ob[p][S]]]
  /\ dItems' = [dItems EXCEPT ![p] = @ \cup digCov]
  /\ staged' = [staged EXCEPT ![p] = {}]
  /\ wk' = [wk EXCEPT ![p] = "none"]
  /\ calls' = [calls EXCEPT ![p] = 0]
  /\ IF unfinished
     THEN /\ bstate' = [bstate EXCEPT ![p] = "deferred"]
          /\ bdue' = [bdue EXCEPT ![p] = IF reason = "none" THEN "soon" ELSE due]
          /\ UNCHANGED << checkpoint, bmem, bto, loaded >>
     ELSE /\ bstate' = [bstate EXCEPT ![p] = "none"]
          /\ checkpoint' = [checkpoint EXCEPT ![p] = IF bto[p] > @ THEN bto[p] ELSE @]
          /\ bmem' = [bmem EXCEPT ![p] = {}]
          /\ loaded' = [loaded EXCEPT ![p] = {}]
          /\ bdue' = [bdue EXCEPT ![p] = "now"]
          /\ UNCHANGED bto
  /\ undec' = [undec EXCEPT ![p] = IF unfinished THEN (IF undecided THEN 1 ELSE undec[p]) ELSE 0]
  /\ oblDue' = Hasten(p, {e \in bmem[p] : newFate[e] # "messaged"})

FinalizeWith(p, st, complete, reason, due) == FinalizeWithU(p, st, complete, reason, due, FALSE)

LiveDue(r) == IF r \in {"feature_off", "paused", "audience"} THEN "now" ELSE "soon"
BudgetDue == IF Budget = "main" THEN "month" ELSE "soon"

WakeStart(p) ==
  /\ bstate[p] = "claimed" /\ wk[p] = "none"
  /\ wakeStarts' = [wakeStarts EXCEPT ![p] = @ + 1]
  /\ pollStart' = (pollStart \/ ~Admits(p))
  /\ IF ~Live(p)
     THEN /\ bstate' = [bstate EXCEPT ![p] = "deferred"]
          /\ bdue' = [bdue EXCEPT ![p] = LiveDue(LiveReason(p))]
          /\ staged' = [staged EXCEPT ![p] = {}]
          /\ oblDue' = Hasten(p, bmem[p])
          /\ UNCHANGED << loaded, wk >>
     ELSE /\ bstate' = [bstate EXCEPT ![p] = "running"]
          /\ wk' = [wk EXCEPT ![p] = "loop"]
          /\ loaded' = [loaded EXCEPT ![p] = {e \in bmem[p] : Visible(p, e)}]
          /\ staged' = [staged EXCEPT ![p] =
                IF StaleIntents = "drop" THEN {} ELSE {[i EXCEPT !.mine = FALSE] : i \in @}]
          /\ UNCHANGED << bdue, oblDue >>
  /\ UNCHANGED << nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, checkpoint, fate, bmem, bto,
                  calls, ob, dItems, dState, dSent, spent, notice, oldSent, obl,
                  hist, badPurge , undec >>

LoopCommon == << nEmitted, unrec, purged, switchOn, cap, months, env,
                 binding, excluded, following, revoked, rel, dState, dSent,
                 wakeStarts, oldSent, obl, hist, pollStart, badPurge >>
Common == << LoopCommon, oblDue >>

Reserve(p) ==
  /\ wk[p] = "loop"
  /\ \/ /\ ~Live(p)
        /\ FinalizeWith(p, staged[p], FALSE, LiveReason(p), LiveDue(LiveReason(p)))
        /\ UNCHANGED << spent, notice, crashes, mErrors >>
     \/ /\ Live(p) /\ ~Admits(p)
        /\ FinalizeWith(p, staged[p], FALSE, "budget", BudgetDue)
        /\ notice' = [notice EXCEPT ![p] = IF Budget = "d2" THEN 1 ELSE @]
        /\ UNCHANGED << spent, crashes, mErrors >>
     \/ /\ Live(p) /\ Admits(p)
        /\ spent' = [spent EXCEPT ![p] = @ + 1]
        /\ wk' = [wk EXCEPT ![p] = "call"]
        /\ UNCHANGED << checkpoint, fate, bstate, bmem, bto, bdue, loaded, calls, staged,
                        ob, dItems, notice, crashes, mErrors, undec, oblDue >>
  /\ UNCHANGED LoopCommon

StageOk(p, S) == S # {} /\ (LlmOverlap \/ S \cap MineCovered(p) = {})

AfterStage(p, i) ==
  LET st == {j \in staged[p] : ~(j.k = i.k /\ j.s = i.s)} \cup {i} IN
  IF calls[p] + 1 >= MaxCalls
  THEN FinalizeWith(p, st, TRUE, "none", "now")
  ELSE /\ staged' = [staged EXCEPT ![p] = st]
       /\ wk' = [wk EXCEPT ![p] = "loop"]
       /\ calls' = [calls EXCEPT ![p] = @ + 1]
       /\ UNCHANGED << checkpoint, fate, bstate, bmem, bto, bdue, loaded, ob, dItems, undec, oblDue >>

ModelStep(p) ==
  /\ wk[p] = "call"
  /\ \/ \E S \in SUBSET Todo(p) :
          /\ StageOk(p, S)
          /\ AfterStage(p, [k |-> "message", s |-> S, mine |-> TRUE])
          /\ UNCHANGED mErrors
     \/ \E e \in Todo(p) :
          /\ StageOk(p, {e})
          /\ AfterStage(p, [k |-> "digest", s |-> {e}, mine |-> TRUE])
          /\ UNCHANGED mErrors
     \/ /\ FinalizeWith(p, staged[p], TRUE, "none", "now")
        /\ UNCHANGED mErrors
     \/ /\ mErrors < MaxModelErrors
        /\ mErrors' = mErrors + 1
        /\ FinalizeWith(p, staged[p], FALSE, "model_error", "soon")
     \/ /\ Undecided # "none"
        /\ FinalizeWithU(p, staged[p], Undecided = "bounded" /\ undec[p] >= 1, "none", "soon", TRUE)
        /\ UNCHANGED mErrors
  /\ UNCHANGED << spent, notice, crashes >>
  /\ UNCHANGED LoopCommon

Crash(p) ==
  /\ wk[p] # "none" /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ wk' = [wk EXCEPT ![p] = "none"]
  /\ calls' = [calls EXCEPT ![p] = 0]
  /\ UNCHANGED << checkpoint, fate, bstate, bmem, bto, bdue, loaded, staged, ob, dItems,
                  spent, notice, mErrors, undec >>
  /\ UNCHANGED Common

Strand(p) ==
  /\ bstate[p] = "running" /\ wk[p] = "none"
  /\ bstate' = [bstate EXCEPT ![p] = "deferred"]
  /\ bdue' = [bdue EXCEPT ![p] = "soon"]
  /\ UNCHANGED << checkpoint, fate, bmem, bto, loaded, wk, calls, staged, ob, dItems,
                  spent, notice, crashes, mErrors, undec >>
  /\ UNCHANGED Common

Reopen(p) ==
  /\ bstate[p] = "deferred" /\ bdue[p] = "now" /\ wk[p] = "none"
  /\ Live(p) /\ wakeStarts[p] < MaxWakes
  /\ IF Budget = "d2" /\ ~Admits(p)
     THEN /\ bdue' = [bdue EXCEPT ![p] = "soon"]
          /\ notice' = [notice EXCEPT ![p] = 1]
          /\ UNCHANGED bstate
     ELSE /\ bstate' = [bstate EXCEPT ![p] = "claimed"]
          /\ UNCHANGED << bdue, notice >>
  /\ UNCHANGED << checkpoint, fate, bmem, bto, loaded, wk, calls, staged, ob, dItems,
                  spent, crashes, mErrors, undec >>
  /\ UNCHANGED Common

-----------------------------------------------------------------------------
MentionsIn(p, S) == {e \in S : IsRecipient(e) /\ obl[p][e] # "none"}

DeliverEnv == << nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
                 binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                 bmem, bto, bdue, loaded, wk, calls, staged, spent, wakeStarts,
                 notice, oldSent, oblDue, pollStart, badPurge , undec >>

BadNow(p) ==
  { x \in {"switch_off", "paused", "excluded", "revoked"} :
      \/ x = "switch_off" /\ ~switchOn
      \/ x = "paused" /\ binding[p] = "paused"
      \/ x = "excluded" /\ Audience /\ excluded[p]
      \/ x = "revoked" /\ revoked[p] }

DClaim(p, S) ==
  /\ ob[p][S] = "pending"
  /\ GateVerdict(p) # "deferred"
  /\ IF GateVerdict(p) = "dropped"
     THEN /\ ob' = [ob EXCEPT ![p][S] = "skipped"]
          /\ UNCHANGED obl
     ELSE LET M == MentionsIn(p, S)
              taken == \E e \in M : obl[p][e] # "open"
              settled == \A e \in S : IsRecipient(e) /\ obl[p][e] # "open"
              next == IF AtomicDelivery THEN "sent" ELSE "uncertain"
          IN
          IF D5 /\ (settled \/ (taken /\ D5Mixed = "skip"))
          THEN /\ ob' = [ob EXCEPT ![p][S] = "skipped"]
               /\ UNCHANGED obl
          ELSE /\ ob' = [ob EXCEPT ![p][S] = next]
               /\ obl' = IF D5 THEN [obl EXCEPT ![p] = [e \in Events |->
                            IF e \in M /\ obl[p][e] = "open" THEN "agent" ELSE obl[p][e]]]
                         ELSE obl
  /\ UNCHANGED << dItems, dState, dSent, hist >>
  /\ UNCHANGED DeliverEnv

DStore(p, S) ==
  /\ ob[p][S] = "uncertain"
  /\ ob' = [ob EXCEPT ![p][S] = "sent"]
  /\ hist' = hist \cup BadNow(p)
  /\ UNCHANGED << obl, dItems, dState, dSent >>
  /\ UNCHANGED DeliverEnv

DRegate(p, S) ==
  /\ ob[p][S] = "uncertain"
  /\ GateVerdict(p) = "dropped"
  /\ ob' = [ob EXCEPT ![p][S] = "skipped"]
  /\ UNCHANGED << obl, dItems, dState, dSent, hist >>
  /\ UNCHANGED DeliverEnv

DigestClaim(p) ==
  /\ Live(p) /\ dState[p] = "none" /\ dItems[p] # {}
  /\ dState' = [dState EXCEPT ![p] = "ready"]
  /\ UNCHANGED << ob, dItems, dSent, obl, hist >>
  /\ UNCHANGED DeliverEnv

DigestDeliver(p) ==
  /\ dState[p] = "ready" /\ Live(p)
  /\ dState' = [dState EXCEPT ![p] = "delivered"]
  /\ dSent' = [dSent EXCEPT ![p] = @ + 1]
  /\ dItems' = [dItems EXCEPT ![p] = {}]
  /\ hist' = hist \cup (BadNow(p) \ {"revoked"})
  /\ UNCHANGED << ob, obl >>
  /\ UNCHANGED DeliverEnv

DigestRelease(p) ==
  /\ dState[p] = "ready" /\ LiveReason(p) \in {"paused", "audience"}
  /\ dState' = [dState EXCEPT ![p] = "none"]
  /\ UNCHANGED << ob, dItems, dSent, obl, hist >>
  /\ UNCHANGED DeliverEnv

StdNotify(p, e) ==
  /\ IsRecipient(e) /\ p = MentionTarget /\ e \in Emitted /\ ~revoked[p]
  /\ (D5 => obl[p][e] = "none")
  /\ oldSent[p][e] = 0
  /\ oldSent' = [oldSent EXCEPT ![p][e] = 1]
  /\ UNCHANGED << obl, nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                  bmem, bto, bdue, loaded, wk, calls, staged, ob, dItems, dState, dSent,
                  spent, wakeStarts, notice, oblDue, hist, pollStart, badPurge , undec >>

Fallback(p, e) ==
  /\ D5 /\ obl[p][e] = "open" /\ oblDue[p][e]
  /\ obl' = [obl EXCEPT ![p][e] = IF revoked[p] THEN "cancelled" ELSE "fallback"]
  /\ UNCHANGED << nEmitted, unrec, purged, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                  bmem, bto, bdue, loaded, wk, calls, staged, ob, dItems, dState, dSent,
                  spent, wakeStarts, notice, oldSent, oblDue, hist, pollStart, badPurge , undec >>

-----------------------------------------------------------------------------
Protects(p, e) ==
  e > checkpoint[p] /\ (bstate[p] # "none" \/ binding[p] = "paused")
PurgeAllowed(e) == IF Retention = "main" THEN TRUE ELSE \A p \in People : ~Protects(p, e)
PendingFor(p, e) ==
  /\ e > checkpoint[p] /\ fate[p][e] = "none" /\ Candidate(p, e) /\ ~Own(p, e)
  /\ binding[p] # "none" /\ Waiting(p)

Purge(e) ==
  /\ AllowPurge /\ e \in Emitted /\ e \notin purged /\ PurgeAllowed(e)
  /\ purged' = purged \cup {e}
  /\ badPurge' = (badPurge \/ \E p \in People : PendingFor(p, e))
  /\ UNCHANGED << nEmitted, unrec, switchOn, cap, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                  bmem, bto, bdue, loaded, wk, calls, staged, ob, dItems, dState, dSent,
                  spent, wakeStarts, notice, oldSent, obl, oblDue, hist, pollStart , undec >>

-----------------------------------------------------------------------------
EnvUnchanged == << nEmitted, unrec, purged, cap, months, crashes, mErrors, rel,
                   checkpoint, fate, bstate, bmem, bto, bdue, loaded, wk, calls, staged,
                   ob, dItems, dState, dSent, spent, wakeStarts, notice, oldSent, obl,
                   oblDue, hist, pollStart, badPurge , undec >>

Pause(p) ==
  /\ AllowPause /\ env < MaxEnv /\ binding[p] = "active"
  /\ binding' = [binding EXCEPT ![p] = "paused"] /\ env' = env + 1
  /\ UNCHANGED << switchOn, excluded, following, revoked >> /\ UNCHANGED EnvUnchanged
Resume(p) ==
  /\ binding[p] = "paused"
  /\ binding' = [binding EXCEPT ![p] = "active"]
  /\ UNCHANGED << env, switchOn, excluded, following, revoked >> /\ UNCHANGED EnvUnchanged
SwitchOff ==
  /\ AllowSwitch /\ env < MaxEnv /\ switchOn
  /\ switchOn' = FALSE /\ env' = env + 1
  /\ UNCHANGED << binding, excluded, following, revoked >> /\ UNCHANGED EnvUnchanged
SwitchOn ==
  /\ ~switchOn /\ switchOn' = TRUE
  /\ UNCHANGED << env, binding, excluded, following, revoked >> /\ UNCHANGED EnvUnchanged
Exclude(p) ==
  /\ Audience /\ AllowExclude /\ env < MaxEnv /\ ~excluded[p]
  /\ excluded' = [excluded EXCEPT ![p] = TRUE] /\ env' = env + 1
  /\ UNCHANGED << switchOn, binding, following, revoked >> /\ UNCHANGED EnvUnchanged
Readmit(p) ==
  /\ excluded[p] /\ excluded' = [excluded EXCEPT ![p] = FALSE]
  /\ UNCHANGED << env, switchOn, binding, following, revoked >> /\ UNCHANGED EnvUnchanged
Revoke(p) ==
  /\ AllowRevoke /\ env < MaxEnv /\ ~revoked[p]
  /\ revoked' = [revoked EXCEPT ![p] = TRUE] /\ env' = env + 1
  /\ UNCHANGED << switchOn, binding, excluded, following >> /\ UNCHANGED EnvUnchanged
Unfollow(p) ==
  /\ AllowUnfollow /\ env < MaxEnv /\ following[p]
  /\ following' = [following EXCEPT ![p] = FALSE] /\ env' = env + 1
  /\ UNCHANGED << switchOn, binding, excluded, revoked >> /\ UNCHANGED EnvUnchanged

RaiseBudget ==
  /\ cap < CapRaised /\ cap' = CapRaised
  /\ UNCHANGED << nEmitted, unrec, purged, switchOn, months, env, crashes, mErrors,
                  binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                  bmem, bto, bdue, loaded, wk, calls, staged, ob, dItems, dState, dSent,
                  spent, wakeStarts, notice, oldSent, obl, oblDue, hist, pollStart, badPurge , undec >>

TimeUnchanged == << nEmitted, unrec, purged, switchOn, cap, env, crashes, mErrors,
                    binding, excluded, following, revoked, rel, checkpoint, fate, bstate,
                    bmem, bto, loaded, wk, calls, staged, ob, dItems, oldSent, obl,
                    hist, pollStart, badPurge , undec >>

Tick ==
  /\ \/ \E p \in People : bdue[p] = "soon"
     \/ \E p \in People, e \in Events : obl[p][e] = "open" /\ ~oblDue[p][e]
  /\ bdue' = [p \in People |-> IF bdue[p] = "soon" THEN "now" ELSE bdue[p]]
  /\ oblDue' = [p \in People |-> [e \in Events |-> oblDue[p][e] \/ obl[p][e] = "open"]]
  /\ UNCHANGED << months, dState, dSent, spent, wakeStarts, notice >>
  /\ UNCHANGED TimeUnchanged

NewDay ==
  /\ \E p \in People : wakeStarts[p] > 0 \/ dState[p] = "delivered" \/ dSent[p] > 0
  /\ wakeStarts' = [p \in People |-> 0]
  /\ dState' = [p \in People |-> IF dState[p] = "delivered" THEN "none" ELSE dState[p]]
  /\ dSent' = [p \in People |-> 0]
  /\ UNCHANGED << months, bdue, oblDue, spent, notice >>
  /\ UNCHANGED TimeUnchanged

NewMonth ==
  /\ months < MaxMonths
  /\ months' = months + 1
  /\ spent' = [p \in People |-> 0]
  /\ notice' = [p \in People |-> 0]
  /\ bdue' = [p \in People |-> IF bdue[p] = "month" THEN "now" ELSE bdue[p]]
  /\ UNCHANGED << dState, dSent, wakeStarts, oblDue >>
  /\ UNCHANGED TimeUnchanged

-----------------------------------------------------------------------------
System ==
  \/ Emit
  \/ \E p \in People :
       \/ Claim(p) \/ WakeStart(p) \/ Reserve(p) \/ ModelStep(p) \/ Strand(p)
       \/ Reopen(p) \/ DigestClaim(p) \/ DigestDeliver(p) \/ DigestRelease(p)
       \/ \E S \in SUBSET Events : DClaim(p, S) \/ DStore(p, S) \/ DRegate(p, S)
       \/ \E e \in Events : StdNotify(p, e) \/ Fallback(p, e)
  \/ Tick \/ NewDay

Undo == SwitchOn \/ \E p \in People : Resume(p) \/ Readmit(p)

Faults ==
  \/ \E p \in People : Crash(p) \/ Pause(p) \/ Exclude(p) \/ Revoke(p) \/ Unfollow(p)
  \/ \E e \in Events : Purge(e)
  \/ SwitchOff \/ NewMonth \/ RaiseBudget

Next == System \/ Undo \/ Faults

Spec == Init /\ [][Next]_vars

FairSpec ==
  /\ Spec
  /\ WF_vars(Emit)
  /\ \A p \in People :
       /\ WF_vars(Claim(p)) /\ WF_vars(WakeStart(p)) /\ WF_vars(Reserve(p))
       /\ WF_vars(ModelStep(p)) /\ WF_vars(Strand(p)) /\ SF_vars(Reopen(p))
       /\ WF_vars(DigestClaim(p)) /\ WF_vars(DigestDeliver(p)) /\ WF_vars(DigestRelease(p))
       /\ WF_vars(Resume(p)) /\ WF_vars(Readmit(p))
       /\ \A S \in SUBSET Events : WF_vars(DClaim(p, S)) /\ WF_vars(DStore(p, S))
       /\ \A e \in Events : WF_vars(StdNotify(p, e)) /\ WF_vars(Fallback(p, e))
  /\ WF_vars(SwitchOn) /\ WF_vars(Tick) /\ WF_vars(NewDay)

-----------------------------------------------------------------------------
TypeOK ==
  /\ nEmitted \in 0..N
  /\ \A p \in People :
       /\ bstate[p] \in {"none", "claimed", "running", "deferred"}
       /\ wk[p] \in {"none", "loop", "call"}
       /\ \A e \in Events : fate[p][e] \in Dispositions \cup {"none"}

NoDuplicateMessage == \A p \in People, e \in Events : SentCover(p, e) <= 1

NoDeliveryAfterRevocation == "revoked" \notin hist
NoDeliveryWhileExcludedOrPaused == hist \cap {"paused", "excluded"} = {}
NoDeliveryWhenSwitchOff == "switch_off" \notin hist

DigestOncePerLocalDate == \A p \in People : dSent[p] <= 1

BudgetNeverExceeded == \A p \in People : spent[p] <= cap

WakeCountExcludesBudgetPolling == ~pollStart

BudgetNoticeOncePerMonth == \A p \in People : notice[p] <= 1

MentionShareExactlyOnce ==
  \A p \in People, e \in RecipientEvents : Notif(p, e) <= 1

OneStandardNotice ==
  \A p \in People, e \in RecipientEvents :
    oldSent[p][e] + (IF obl[p][e] = "fallback" THEN 1 ELSE 0) <= 1

MentionRepeatsOnlyInMixedMessage ==
  \A p \in People, e \in RecipientEvents :
    Notif(p, e) <= 1
    \/ /\ Notif(p, e) = 2
       /\ \E S \in SUBSET Events : ob[p][S] = "sent" /\ e \in S /\ Cardinality(S) > 1

BudgetRaiseUnblocks ==
  ~(\E p \in People :
      /\ bstate[p] = "deferred" /\ bdue[p] = "month" /\ Admits(p) /\ Live(p))

RetentionDoesNotDropPending == ~badPurge

IdleAgentsDoNotPin ==
  \A e \in Emitted \ purged :
    (\A p \in People : bstate[p] = "none" /\ binding[p] # "paused") => PurgeAllowed(e)

Done(p, e) == fate[p][e] # "none" \/ ~Candidate(p, e)

NoLostEvent ==
  \A p \in People, e \in Events : (e \in Emitted /\ rel[p][e]) ~> Done(p, e)

NoBudgetStall ==
  \A p \in People, e \in Events :
    (cap = CapRaised /\ e \in Emitted /\ rel[p][e]) ~> Done(p, e)

MentionNeverZero ==
  \A e \in RecipientEvents :
    (e \in Emitted) ~> (Notif(MentionTarget, e) >= 1 \/ revoked[MentionTarget])
=============================================================================
