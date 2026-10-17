------------------------- MODULE AgentConversations -------------------------
(***************************************************************************)
(* Agent conversations (phase 1) and agent topics (phase 2): one main      *)
(* conversation per (person, agent), topics with an open-topic limit, the  *)
(* posting service with durable receipts, interactive turns with the       *)
(* unseen-post cursor, unread sequence numbers, and personal-agent         *)
(* delivery into the main conversation with the D5 fallback racing it.     *)
(*                                                                         *)
(* The main cfgs check the code of PR #4731 after GPT Astra's review. The  *)
(* review's races are switches whose old value is kept as EXPECT           *)
(* documentation (the __pre_fix_ cfgs):                                    *)
(*   Producer = "latest"   old: producer identity = newest persisted user  *)
(*                         turn (latest_user_turn, removed); "executing" = *)
(*                         the open agent_runs row or the executing turn   *)
(*   Admission = "split"   old: send checked "topic open" without the lock *)
(*                         close takes; "locked" = the user-message insert *)
(*                         locks the topic row and re-checks closed        *)
(*   CreateLock = FALSE    count-then-insert without the per-(person,      *)
(*                         agent) advisory lock (r1 design finding)        *)
(*   MaxSkew > 0           old: a post's created_at came from the app      *)
(*                         clock, so it could land before posts already    *)
(*                         committed; now clock_timestamp() under the row  *)
(*                         lock (MaxSkew = 0)                              *)
(* Further switches: MainIndex = FALSE drops the partial unique index on   *)
(* main conversations, Identity = "owner" posts a delegated child into the *)
(* agent owner's conversation instead of the caller's, NoticeAtomic =      *)
(* FALSE claims the D5 notice outside the delivery transaction. Accepted   *)
(* limits the code has, each an EXPECT variant: PAGate = "before_tx" (the  *)
(* code; an in-transaction re-check was tried and reverted in #4731: it    *)
(* deadlocked the pool and shares no lock with a revocation, so it does    *)
(* not close the window), RunnerLag = TRUE (the runner starts a queued     *)
(* turn before the gateway processed the previous turn's done frame, so    *)
(* executing_turn_id briefly names the previous turn).                     *)
(*                                                                         *)
(* Abstractions. One person p talks to agents a (p's personal agent, the   *)
(* agent topics are opened with) and b (owned by o, reached by a delegated *)
(* child session that p's turn spawned). Threads are slots 1..MaxThreads. *)
(* A database transaction is one step; a crash before commit is a step     *)
(* that never happened and a crash after commit is a commit whose reply    *)
(* was lost, so both appear as "the same call may be made again" (every    *)
(* Post may be a retry). The model's posts are the agent posts the cursor  *)
(* covers (prefixes agent_post: and personal_agent); interactive answers   *)
(* only matter for the closed check and the away-reply unread count.       *)
(* Injection snapshot and cursor consume are one step (the code consumes   *)
(* after the stdin write; a failed write only re-injects, never skips).    *)
(* Topic creation also ensures the main conversation, not modelled there   *)
(* (EnsureRead/EnsureInsert model ensure-main concurrency). Rename changes *)
(* only the title, which no property reads. Topic archive = Close and      *)
(* restore = Reopen (app/api/chat.py); delete and bulk-archive skip agent  *)
(* threads in SQL, so no action removes a thread (ThreadsKept).            *)
(*                                                                         *)
(* Action -> code                                                          *)
(*   EnsureRead/    src/repositories/agent_conversations_pg.py::           *)
(*   EnsureInsert   ensure_main (INSERT ... ON CONFLICT (user_email,       *)
(*                  agent_id) WHERE agent_thread='main' DO NOTHING, then   *)
(*                  SELECT); app/api/agent_conversations.py::              *)
(*                  ensure_agent_conversation                              *)
(*   PersonCreate / app/api/agent_topics.py::create_agent_topic ->         *)
(*   CreateCount /  agent_conversations_pg.py::create_topic: _lock_pair    *)
(*   CreateInsert   (pg_advisory_xact_lock), _create_topic_on              *)
(*                  (_count_open_topics, INSERT)                           *)
(*   Close(t)       agent_topics.py::update_agent_thread / close_topic_for *)
(*                  -> update_topic_for -> agent_conversations_pg.py::     *)
(*                  update_topic (FOR UPDATE on the topic row, then        *)
(*                  turn_in_flight from app/api/chat.py::turn_status);     *)
(*                  archive of a topic in app/api/chat.py delegates here   *)
(*   Reopen(t)      the same update_topic with closed=False (_lock_pair,   *)
(*                  FOR UPDATE, count excluding itself)                    *)
(*   Send           app/chat/manager.py::send_user_message ->              *)
(*                  refuse_revoked_main_conversation (agent_conversations  *)
(*                  .py::main_conversation_runnable: agent access, topics  *)
(*                  switch for a topic), then the user-message insert      *)
(*                  src/repositories/chat_messages_pg.py::_insert_message  *)
(*                  -> _refuse_closed_topic (FOR UPDATE on the topic row,  *)
(*                  closed re-check, TopicClosedOnAdmission); the insert   *)
(*                  serializes with update_topic, so close either sees the *)
(*                  persisted message as a turn in flight or the insert    *)
(*                  sees the topic closed. Then _with_agent_posts_note     *)
(*                  (agent_conversations_pg.py::unseen_agent_posts, 10     *)
(*                  posts) and _consume_agent_posts (consume_agent_posts,  *)
(*                  monotonic (created_at, id) cursor); the forwarded path *)
(*                  shares refuse_revoked_main_conversation and the insert *)
(*   SendCheck /    the old protocol: the open check outside any lock,     *)
(*   SendAdmit      the persist later with no re-check                     *)
(*   RunnerDone     app/chat/runner.py main loop: _emit({"type": "done"})  *)
(*                  then the next queued stdin frame starts the next turn  *)
(*   TurnFinish     manager.py _pump_frames on done: turns_undone.popleft, *)
(*                  app/chat/session_status.py::publish_executing_turn,    *)
(*                  the answer persisted; away = no sink attached          *)
(*   NoteAway       manager.py::_note_away_reply -> note_away_reply        *)
(*                  (thread_agent_post_seq + 1, own transaction)           *)
(*   Post           app/api/agent_topics.py::create_agent_post ->          *)
(*                  require_posting_session -> app/chat/agent_posting.py:: *)
(*                  post_to_agent_thread (topics switch, single driver,    *)
(*                  session person = caller, main_conversation_runnable,   *)
(*                  CHAT access, execution_identity: agent_runs_pg.py::    *)
(*                  open_run_id_for_session, else manager.py::             *)
(*                  executing_turn_id = turns_undone[0], or session_status *)
(*                  .py::read_executing_turn on a process without the live *)
(*                  session; a call without a key gets a fresh uuid key,   *)
(*                  so only keyed calls are modelled) -> agent_            *)
(*                  conversations_pg.py::post_to_thread: _lock_pair,       *)
(*                  receipt lookup (same fingerprint -> the stored         *)
(*                  response, else OperationKeyConflict), per-producer     *)
(*                  rate limit, destination (main via _ensure_main_on,     *)
(*                  topic id FOR UPDATE, new topic via _create_topic_on),  *)
(*                  OwnThread, append_agent_post (FOR UPDATE, TopicClosed, *)
(*                  created_at = clock_timestamp(), insert,                *)
(*                  advance_agent_post_seq), receipt insert                *)
(*   MarkRead       agent_topics.py::mark_agent_thread_read and agent_     *)
(*                  conversations.py::mark_agent_conversation_read ->      *)
(*                  mark_read (GREATEST(read, LEAST(seq, post_seq)))       *)
(*   DTarget        src/personal_agent/delivery.py::_target_for -> _gate,  *)
(*                  _choose_target (src/personal_agent/conversation.py::   *)
(*                  resolve_main = ensure_main, then personal_agent_       *)
(*                  batches_pg.py::set_conversation_target CAS)            *)
(*   DDrop          delivery.py::_gate -> _blocked "dropped" ->            *)
(*                  _skip_unsent                                           *)
(*   DGate          delivery.py::_conversation_step: _gate,                *)
(*                  conversation.py::still_bound; inbox path               *)
(*                  _deliver_message_inbox: _gate                          *)
(*   DWrite         the one transaction: claim_destination_on (inbox       *)
(*                  pending -> sent), src/personal_agent/notices.py::      *)
(*                  claim_for_message, conversation.py::post               *)
(*                  (append_agent_post) or notifications_inbox_repo.add_on *)
(*   Fallback       notices.py::run_fallback -> deliver_fallback ->        *)
(*                  _fallback_into_conversation (resolve_main, claim_on    *)
(*                  "fallback" + post in one transaction) or the inbox     *)
(*   SwitchConv /   app/switches.py agent_conversations, agent_topics      *)
(*   SwitchTopics   (agent_conversations.py::topics_enabled),              *)
(*   SwitchPA       personal_artifact_agent (owner_reads.py::_live_owner)  *)
(*   Revoke(g)      p loses the right to run agent g                       *)
(*                  (agents_repo.get_runnable_by_slug, assert_email_may_use)*)
(* Not mapped to an action: chat_sessions_pg.py::archive_session,          *)
(* hard_delete_session and archive_empty_user_sessions exclude agent       *)
(* threads in SQL (ThreadsKept); manager.py::renew_conversation_segment    *)
(* and the attach re-check (evict_main_conversation_sinks) change no state *)
(* a property reads.                                                       *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
  MaxThreads, TopicLimit, MaxSends, MaxPostAttempts, MaxPerRun, InjectLimit,
  MaxEnv, MaxSkew, Keys, Vals, Ensurers, Creators, Deliverers,
  Producer, Admission, CreateLock, MainIndex, Identity, NoticeAtomic, PAGate,
  AllowChild, AllowPA, AllowSwitch, AllowRevoke, AllowAway, AllowMarkRead, InitMain, RunnerLag

Caller == "p"
Owner == "o"
PA == "a"
Delegate == "b"
Tids == 1..MaxThreads
Child == 0
MainT == MaxThreads + 1
NewT == MaxThreads + 2
NoThread == [kind |-> "none", person |-> "none", agent |-> "none", closed |-> FALSE,
             postSeq |-> 0, readSeq |-> 0, cursor |-> 0]

VARIABLES
  th, posts, undone, latest, turnCount, pendingSend, injected, awayPending,
  awaySeqs, ran, postLog, attempts, uid, skews, convOn, topicsOn, paOn, revoked, env,
  epc, eSaw, cpc, inbox, ptarget, notice, dpc, dSaw, dDest, paLog, hist

vars == << th, posts, undone, latest, turnCount, pendingSend, injected, awayPending,
           awaySeqs, ran, postLog, attempts, uid, skews, convOn, topicsOn, paOn, revoked, env,
           epc, eSaw, cpc, inbox, ptarget, notice, dpc, dSaw, dDest, paLog, hist >>
paVars == << inbox, ptarget, notice, dpc, dSaw, dDest, paLog >>
envVars == << convOn, topicsOn, paOn, revoked, env >>
turnVars == << undone, latest, turnCount, pendingSend, awayPending, awaySeqs, ran >>

Used(t) == th[t].kind # "none"
MainOf(pe, g) == {t \in Tids : th[t].kind = "main" /\ th[t].person = pe /\ th[t].agent = g}
OpenTopics(pe, g) ==
  {t \in Tids : th[t].kind = "topic" /\ th[t].person = pe /\ th[t].agent = g /\ ~th[t].closed}
Free == {t \in Tids : ~Used(t)}
NextId == CHOOSE t \in Free : \A u \in Free : t <= u
NewThread(k, pe, g) ==
  [kind |-> k, person |-> pe, agent |-> g, closed |-> FALSE, postSeq |-> 0, readSeq |-> 0, cursor |-> 0]
TopicsOn == convOn /\ topicsOn
Runnable(g) == g \notin revoked
PALive == paOn /\ Runnable(PA)
Min(x, y) == IF x < y THEN x ELSE y
Max(x, y) == IF x > y THEN x ELSE y
SeqSet(s) == {s[i] : i \in DOMAIN s}

PosOf(t, u) == IF u = 0 THEN 0 ELSE CHOOSE i \in 1..Len(posts[t]) : posts[t][i].uid = u

InsertAt(s, j, x) == SubSeq(s, 1, j - 1) \o << x >> \o SubSeq(s, j, Len(s))
Slots(t) == IF skews < MaxSkew THEN 1..(Len(posts[t]) + 1) ELSE {Len(posts[t]) + 1}

-----------------------------------------------------------------------------
Init ==
  /\ th = [t \in Tids |-> IF InitMain /\ t = 1 THEN NewThread("main", Caller, PA) ELSE NoThread]
  /\ posts = [t \in Tids |-> << >>]
  /\ undone = [t \in Tids |-> << >>]
  /\ latest = [t \in Tids |-> 0]
  /\ turnCount = 0
  /\ pendingSend = [t \in Tids |-> FALSE]
  /\ injected = [t \in Tids |-> {}]
  /\ awayPending = [t \in Tids |-> 0]
  /\ awaySeqs = [t \in Tids |-> {}]
  /\ ran = [t \in Tids |-> 0]
  /\ postLog = {}
  /\ attempts = 0
  /\ uid = 0
  /\ skews = 0
  /\ convOn = TRUE /\ topicsOn = TRUE /\ paOn = TRUE /\ revoked = {} /\ env = 0
  /\ epc = [e \in Ensurers |-> "idle"]
  /\ eSaw = [e \in Ensurers |-> FALSE]
  /\ cpc = [c \in Creators |-> "idle"]
  /\ inbox = IF AllowPA THEN "pending" ELSE "skipped"
  /\ ptarget = 0
  /\ notice = IF AllowPA THEN "open" ELSE "cancelled"
  /\ dpc = [d \in Deliverers |-> "idle"]
  /\ dSaw = [d \in Deliverers |-> FALSE]
  /\ dDest = [d \in Deliverers |-> 0]
  /\ paLog = {}
  /\ hist = {}

-----------------------------------------------------------------------------
(* Ensure main: insert-if-absent. With the unique index the insert re-checks *)
(* atomically; without it the insert trusts the earlier read.               *)
EnsureRead(e) ==
  /\ epc[e] = "idle"
  /\ epc' = [epc EXCEPT ![e] = "read"]
  /\ eSaw' = [eSaw EXCEPT ![e] = MainOf(Caller, PA) = {}]
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

EnsureInsert(e) ==
  /\ epc[e] = "read"
  /\ epc' = [epc EXCEPT ![e] = "done"]
  /\ IF (IF MainIndex THEN MainOf(Caller, PA) = {} ELSE eSaw[e]) /\ Free # {}
       THEN th' = [th EXCEPT ![NextId] = NewThread("main", Caller, PA)]
       ELSE UNCHANGED th
  /\ UNCHANGED << eSaw, posts, injected, postLog, attempts, uid, skews, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

(* The person opens a topic with agent a.                                   *)
CreateAllowed == TopicsOn /\ Runnable(PA)

PersonCreate(c) ==
  /\ CreateLock
  /\ cpc[c] = "idle"
  /\ CreateAllowed
  /\ cpc' = [cpc EXCEPT ![c] = "done"]
  /\ IF Cardinality(OpenTopics(Caller, PA)) < TopicLimit /\ Free # {}
       THEN th' = [th EXCEPT ![NextId] = NewThread("topic", Caller, PA)]
       ELSE UNCHANGED th
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

CreateCount(c) ==
  /\ ~CreateLock
  /\ cpc[c] = "idle"
  /\ CreateAllowed
  /\ cpc' = [cpc EXCEPT ![c] = IF Cardinality(OpenTopics(Caller, PA)) < TopicLimit
                                 THEN "counted" ELSE "done"]
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

CreateInsert(c) ==
  /\ cpc[c] = "counted"
  /\ Free # {}
  /\ cpc' = [cpc EXCEPT ![c] = "done"]
  /\ th' = [th EXCEPT ![NextId] = NewThread("topic", Caller, PA)]
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

Close(t) ==
  /\ th[t].kind = "topic" /\ ~th[t].closed
  /\ TopicsOn /\ Runnable(th[t].agent)
  /\ undone[t] = << >>
  /\ th' = [th EXCEPT ![t].closed = TRUE]
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

Reopen(t) ==
  /\ th[t].kind = "topic" /\ th[t].closed
  /\ TopicsOn /\ Runnable(th[t].agent)
  /\ Cardinality(OpenTopics(th[t].person, th[t].agent)) < TopicLimit
  /\ th' = [th EXCEPT ![t].closed = FALSE]
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

-----------------------------------------------------------------------------
(* Interactive turns.                                                       *)
SendAllowed(t) ==
  /\ Used(t)
  /\ Runnable(th[t].agent)
  /\ th[t].kind = "topic" => (TopicsOn /\ ~th[t].closed)

AdmitHist(t) ==
  hist \cup (IF th[t].closed THEN {"closed_append"} ELSE {})
       \cup (IF ~Runnable(th[t].agent) THEN {"turn_revoked"} ELSE {})
       \cup (IF th[t].kind = "topic" /\ ~TopicsOn THEN {"turn_switch_off"} ELSE {})

(* Persist the user message, inject the first InjectLimit unseen posts and  *)
(* move the cursor to the last of them.                                     *)
Admit(t) ==
  LET pos == PosOf(t, th[t].cursor)
      unseen == SubSeq(posts[t], pos + 1, Len(posts[t]))
      take == SubSeq(unseen, 1, Min(InjectLimit, Len(unseen)))
  IN /\ turnCount' = turnCount + 1
     /\ undone' = [undone EXCEPT ![t] = Append(@, turnCount + 1)]
     /\ latest' = [latest EXCEPT ![t] = turnCount + 1]
     /\ injected' = [injected EXCEPT ![t] = @ \cup {take[i].uid : i \in DOMAIN take}]
     /\ th' = IF take = << >> THEN th ELSE [th EXCEPT ![t].cursor = take[Len(take)].uid]
     /\ hist' = AdmitHist(t)

Send(t) ==
  /\ Admission = "locked"
  /\ turnCount < MaxSends
  /\ SendAllowed(t)
  /\ Admit(t)
  /\ UNCHANGED << pendingSend, awayPending, awaySeqs, ran >>
  /\ UNCHANGED << posts, postLog, attempts, uid, skews, epc, eSaw, cpc >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

SendCheck(t) ==
  /\ Admission = "split"
  /\ turnCount < MaxSends
  /\ ~pendingSend[t]
  /\ SendAllowed(t)
  /\ pendingSend' = [pendingSend EXCEPT ![t] = TRUE]
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED << undone, latest, turnCount, awayPending, awaySeqs, ran >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

SendAdmit(t) ==
  /\ pendingSend[t]
  /\ turnCount < MaxSends
  /\ pendingSend' = [pendingSend EXCEPT ![t] = FALSE]
  /\ Admit(t)
  /\ UNCHANGED << awayPending, awaySeqs, ran >>
  /\ UNCHANGED << posts, postLog, attempts, uid, skews, epc, eSaw, cpc >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

(* With RunnerLag the runner emits the turn's done frame and starts the    *)
(* next queued turn (RunnerDone) before the gateway's frame pump pops      *)
(* turns_undone and publishes the executing turn (TurnFinish).             *)
RunnerDone(t) ==
  /\ RunnerLag
  /\ ran[t] < Len(undone[t])
  /\ ran' = [ran EXCEPT ![t] = @ + 1]
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED << undone, latest, turnCount, pendingSend, awayPending, awaySeqs >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

TurnFinish(t, away) ==
  /\ undone[t] # << >>
  /\ RunnerLag => ran[t] > 0
  /\ away => AllowAway
  /\ undone' = [undone EXCEPT ![t] = Tail(@)]
  /\ ran' = [ran EXCEPT ![t] = IF RunnerLag THEN @ - 1 ELSE @]
  /\ awayPending' = [awayPending EXCEPT ![t] = @ + (IF away THEN 1 ELSE 0)]
  /\ hist' = hist \cup (IF th[t].closed THEN {"closed_append"} ELSE {})
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc >>
  /\ UNCHANGED << latest, turnCount, pendingSend, awaySeqs >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

NoteAway(t) ==
  /\ awayPending[t] > 0
  /\ awayPending' = [awayPending EXCEPT ![t] = @ - 1]
  /\ awaySeqs' = [awaySeqs EXCEPT ![t] = @ \cup {th[t].postSeq + 1}]
  /\ th' = [th EXCEPT ![t].postSeq = @ + 1]
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED << undone, latest, turnCount, pendingSend, ran >>
  /\ UNCHANGED envVars /\ UNCHANGED paVars

MarkRead(t, s) ==
  /\ AllowMarkRead
  /\ Used(t)
  /\ th' = [th EXCEPT ![t].readSeq = Max(@, Min(s, th[t].postSeq))]
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

-----------------------------------------------------------------------------
(* The posting service. A producer session is a thread whose turn is        *)
(* running, or the delegated child (agent b, run by the caller p).          *)
Sessions ==
  {t \in Tids : Len(undone[t]) > ran[t]} \cup (IF AllowChild THEN {Child} ELSE {})
SessPerson(s) == IF s = Child THEN (IF Identity = "caller" THEN Caller ELSE Owner) ELSE th[s].person
TruePair(s) == IF s = Child THEN << Caller, Delegate >> ELSE << th[s].person, th[s].agent >>
SessAgent(s) == IF s = Child THEN Delegate ELSE th[s].agent
TrueProd(s) == IF s = Child THEN << "run", 0 >> ELSE << "turn", undone[s][ran[s] + 1] >>
ProdId(s) ==
  CASE s = Child -> << "run", 0 >>
    [] Producer = "executing" -> << "turn", Head(undone[s]) >>
    [] OTHER -> << "turn", latest[s] >>
SessRunnable(s) ==
  /\ Runnable(SessAgent(s))
  /\ s # Child => (th[s].kind = "topic" => TopicsOn)
Targets == {MainT, NewT} \cup {t \in Tids : th[t].kind = "topic"}

(* The destination this call resolves to, 0 when it is refused.            *)
Dest(s, g) ==
  LET pe == SessPerson(s)
      ag == SessAgent(s)
  IN CASE g = MainT ->
            IF MainOf(pe, ag) # {} THEN CHOOSE t \in MainOf(pe, ag) : TRUE
            ELSE IF Free # {} THEN NextId ELSE 0
       [] g = NewT ->
            IF Cardinality(OpenTopics(pe, ag)) < TopicLimit /\ Free # {} THEN NextId ELSE 0
       [] OTHER ->
            IF th[g].kind = "topic" /\ th[g].person = pe /\ th[g].agent = ag /\ ~th[g].closed
            THEN g ELSE 0

Refuse ==
  /\ attempts' = attempts + 1
  /\ UNCHANGED << th, posts, injected, postLog, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

Post(s, k, v, g) ==
  /\ attempts < MaxPostAttempts
  /\ LET pid == ProdId(s)
         receipt == {m \in postLog : m.prod = pid /\ m.key = k}
         d == Dest(s, g)
         ag == SessAgent(s)
         pe == SessPerson(s)
     IN IF TopicsOn /\ SessRunnable(s) /\ receipt # {}
        THEN /\ attempts' = attempts + 1
             /\ hist' = hist \cup (IF \E m \in receipt : m.tprod # TrueProd(s) THEN {"swallowed"} ELSE {})
             /\ UNCHANGED << th, posts, injected, postLog, uid, skews, epc, eSaw, cpc >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars
        ELSE IF ~TopicsOn \/ ~SessRunnable(s)
             \/ Cardinality({m \in postLog : m.prod = pid}) >= MaxPerRun
             \/ d = 0 \/ d = s
        THEN Refuse
        ELSE
          LET th1 == IF Used(d) THEN th
                     ELSE [th EXCEPT ![d] = NewThread(IF g = NewT THEN "topic" ELSE "main", pe, ag)]
          IN \E j \in Slots(d) :
               /\ attempts' = attempts + 1
               /\ uid' = uid + 1
               /\ skews' = skews + (IF j <= Len(posts[d]) THEN 1 ELSE 0)
               /\ th' = [th1 EXCEPT ![d].postSeq = @ + 1]
               /\ posts' = [posts EXCEPT ![d] = InsertAt(@, j, [uid |-> uid + 1, seq |-> th1[d].postSeq + 1])]
               /\ postLog' = postLog \cup
                    {[uid |-> uid + 1, prod |-> pid, tprod |-> TrueProd(s), key |-> k, val |-> v,
                      target |-> g, dest |-> d, pair |-> TruePair(s)]}
               /\ hist' = hist \cup (IF th1[d].closed THEN {"closed_append"} ELSE {})
               /\ UNCHANGED << injected, epc, eSaw, cpc >>
               /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

-----------------------------------------------------------------------------
(* Personal-agent delivery of one agent message covering one mention whose *)
(* D5 notice is open, into p's main conversation with agent a (or the      *)
(* inbox while agent_conversations is off and no target is persisted).     *)
EnsuredMain == IF MainOf(Caller, PA) # {} THEN CHOOSE t \in MainOf(Caller, PA) : TRUE ELSE NextId
CanEnsure == MainOf(Caller, PA) # {} \/ Free # {}
EnsureTh == IF MainOf(Caller, PA) # {} THEN th ELSE [th EXCEPT ![NextId] = NewThread("main", Caller, PA)]
Bound(t) == Runnable(PA) /\ t \in MainOf(Caller, PA)

DTarget(d) ==
  /\ dpc[d] = "idle" /\ ptarget = 0 /\ inbox = "pending" /\ convOn
  /\ PALive /\ CanEnsure
  /\ th' = EnsureTh
  /\ ptarget' = EnsuredMain
  /\ UNCHANGED << inbox, notice, dpc, dSaw, dDest, paLog >>
  /\ UNCHANGED << posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars

DDrop(d) ==
  /\ dpc[d] = "idle" /\ inbox = "pending" /\ ~Runnable(PA)
  /\ inbox' = "skipped"
  /\ dpc' = [dpc EXCEPT ![d] = "done"]
  /\ UNCHANGED << ptarget, notice, dSaw, dDest, paLog >>
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars

DGate(d) ==
  /\ dpc[d] = "idle" /\ inbox = "pending" /\ PALive
  /\ IF ptarget # 0 THEN Bound(ptarget) ELSE ~convOn
  /\ dpc' = [dpc EXCEPT ![d] = "gated"]
  /\ dSaw' = [dSaw EXCEPT ![d] = notice = "open"]
  /\ dDest' = [dDest EXCEPT ![d] = ptarget]
  /\ UNCHANGED << inbox, ptarget, notice, paLog >>
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars

PAWriteHist ==
  hist \cup (IF ~paOn THEN {"pa_switch_off"} ELSE {})
       \cup (IF ~Runnable(PA) THEN {"pa_revoked"} ELSE {})

DWrite(d) ==
  /\ dpc[d] = "gated"
  /\ LET t == dDest[d]
         gateOk == PAGate = "before_tx" \/ (PALive /\ (t # 0 => Bound(t)))
         free == IF NoticeAtomic THEN notice = "open" ELSE dSaw[d]
     IN IF inbox # "pending"
        THEN /\ dpc' = [dpc EXCEPT ![d] = "done"]
             /\ UNCHANGED << inbox, ptarget, notice, dSaw, dDest, paLog >>
             /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars
        ELSE IF ~gateOk
        THEN /\ dpc' = [dpc EXCEPT ![d] = "idle"]
             /\ UNCHANGED << inbox, ptarget, notice, dSaw, dDest, paLog >>
             /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars
        ELSE IF ~free
        THEN /\ inbox' = "skipped"
             /\ dpc' = [dpc EXCEPT ![d] = "done"]
             /\ UNCHANGED << ptarget, notice, dSaw, dDest, paLog >>
             /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars
        ELSE /\ inbox' = "sent"
             /\ dpc' = [dpc EXCEPT ![d] = "done"]
             /\ notice' = IF notice = "open" THEN "agent" ELSE notice
             /\ paLog' = paLog \cup {[src |-> "message", dest |-> t]}
             /\ hist' = PAWriteHist \cup (IF t # 0 /\ th[t].closed THEN {"closed_append"} ELSE {})
             /\ IF t # 0
                  THEN \E j \in Slots(t) :
                         /\ uid' = uid + 1
                         /\ skews' = skews + (IF j <= Len(posts[t]) THEN 1 ELSE 0)
                         /\ th' = [th EXCEPT ![t].postSeq = @ + 1]
                         /\ posts' = [posts EXCEPT ![t] = InsertAt(@, j, [uid |-> uid + 1, seq |-> th[t].postSeq + 1])]
                  ELSE UNCHANGED << uid, skews, th, posts >>
             /\ UNCHANGED << ptarget, dSaw, dDest >>
             /\ UNCHANGED << injected, postLog, attempts, epc, eSaw, cpc >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars

Fallback ==
  /\ AllowPA /\ notice = "open"
  /\ LET intoConv == convOn /\ Runnable(PA) /\ CanEnsure
         t == IF intoConv THEN EnsuredMain ELSE 0
         th1 == IF intoConv THEN EnsureTh ELSE th
     IN /\ notice' = "fallback"
        /\ paLog' = paLog \cup {[src |-> "notice", dest |-> t]}
        /\ hist' = hist \cup (IF t # 0 /\ th1[t].closed THEN {"closed_append"} ELSE {})
        /\ IF t # 0
             THEN \E j \in Slots(t) :
                    /\ uid' = uid + 1
                    /\ skews' = skews + (IF j <= Len(posts[t]) THEN 1 ELSE 0)
                    /\ th' = [th1 EXCEPT ![t].postSeq = @ + 1]
                    /\ posts' = [posts EXCEPT ![t] = InsertAt(@, j, [uid |-> uid + 1, seq |-> th1[t].postSeq + 1])]
             ELSE UNCHANGED << uid, skews, th, posts >>
  /\ UNCHANGED << inbox, ptarget, dpc, dSaw, dDest >>
  /\ UNCHANGED << injected, postLog, attempts, epc, eSaw, cpc >>
  /\ UNCHANGED turnVars /\ UNCHANGED envVars

-----------------------------------------------------------------------------
EnvStep ==
  /\ env < MaxEnv
  /\ env' = env + 1
  /\ \/ /\ AllowSwitch
        /\ \/ convOn' = ~convOn /\ UNCHANGED << topicsOn, paOn, revoked >>
           \/ topicsOn' = ~topicsOn /\ UNCHANGED << convOn, paOn, revoked >>
           \/ paOn' = ~paOn /\ UNCHANGED << convOn, topicsOn, revoked >>
     \/ /\ AllowRevoke
        /\ \E g \in {PA, Delegate} \ revoked : revoked' = revoked \cup {g}
        /\ UNCHANGED << convOn, topicsOn, paOn >>
  /\ UNCHANGED << th, posts, injected, postLog, attempts, uid, skews, epc, eSaw, cpc, hist >>
  /\ UNCHANGED turnVars /\ UNCHANGED paVars

Next ==
  \/ \E e \in Ensurers : EnsureRead(e) \/ EnsureInsert(e)
  \/ \E c \in Creators : PersonCreate(c) \/ CreateCount(c) \/ CreateInsert(c)
  \/ \E t \in Tids :
       \/ Close(t) \/ Reopen(t) \/ Send(t) \/ SendCheck(t) \/ SendAdmit(t) \/ NoteAway(t)
       \/ RunnerDone(t)
       \/ \E away \in BOOLEAN : TurnFinish(t, away)
       \/ \E s \in 0..(th[t].postSeq + 1) : MarkRead(t, s)
  \/ \E s \in Sessions, k \in Keys, v \in Vals, g \in Targets : Post(s, k, v, g)
  \/ AllowPA /\ \E d \in Deliverers : DTarget(d) \/ DDrop(d) \/ DGate(d) \/ DWrite(d)
  \/ Fallback
  \/ EnvStep

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
TypeOK ==
  /\ \A t \in Tids : th[t].kind \in {"none", "main", "topic"}
  /\ inbox \in {"pending", "sent", "skipped"}
  /\ notice \in {"open", "agent", "fallback", "cancelled"}
  /\ \A d \in Deliverers : dpc[d] \in {"idle", "gated", "done"}

OneMainPerPair ==
  \A pe \in {Caller, Owner}, g \in {PA, Delegate} : Cardinality(MainOf(pe, g)) <= 1

OpenTopicsWithinLimit ==
  \A pe \in {Caller, Owner}, g \in {PA, Delegate} : Cardinality(OpenTopics(pe, g)) <= TopicLimit

NoAppendToClosed == "closed_append" \notin hist

AtMostOnePostPerOperation ==
  \A m1, m2 \in postLog : (m1.tprod = m2.tprod /\ m1.key = m2.key) => m1.uid = m2.uid

ChangedPayloadRefused ==
  \A m1, m2 \in postLog :
    (m1.prod = m2.prod /\ m1.key = m2.key) => (m1.val = m2.val /\ m1.target = m2.target)

NoSwallowedPost == "swallowed" \notin hist

RateLimitHeld ==
  \A m \in postLog : Cardinality({x \in postLog : x.tprod = m.tprod}) <= MaxPerRun

NoSkippedPost ==
  \A t \in Tids : \A i \in 1..PosOf(t, th[t].cursor) : posts[t][i].uid \in injected[t]

ReadNotAheadOfPosts == \A t \in Tids : th[t].readSeq <= th[t].postSeq

UnreadIffUnseen ==
  \A t \in Tids :
    (th[t].postSeq > th[t].readSeq) <=>
      (\E n \in {posts[t][i].seq : i \in DOMAIN posts[t]} \cup awaySeqs[t] : n > th[t].readSeq)

MentionExactlyOnce ==
  /\ Cardinality(paLog) <= 1
  /\ (notice \in {"agent", "fallback"}) <=> (Cardinality(paLog) = 1)

PostsIntoProducerPair ==
  \A m \in postLog : << th[m.dest].person, th[m.dest].agent >> = m.pair

PADeliveryIntoOwnMain ==
  \A x \in paLog : x.dest = 0 \/ (th[x.dest].kind = "main" /\ th[x.dest].person = Caller /\ th[x.dest].agent = PA)

NoTurnAfterRevocation == "turn_revoked" \notin hist
NoTopicTurnWhenSwitchOff == "turn_switch_off" \notin hist
NoPADeliveryAfterRevocation == "pa_revoked" \notin hist
NoPADeliveryWhenSwitchOff == "pa_switch_off" \notin hist

SeqMonotonic ==
  [][\A t \in Tids : th'[t].readSeq >= th[t].readSeq /\ th'[t].postSeq >= th[t].postSeq]_vars

ThreadsKept ==
  [][\A t \in Tids : Used(t) =>
       /\ th'[t].kind = th[t].kind
       /\ th'[t].person = th[t].person
       /\ th'[t].agent = th[t].agent]_vars
=============================================================================
