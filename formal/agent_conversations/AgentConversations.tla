------------------------- MODULE AgentConversations -------------------------
(*
  Action -> code (narrative: README.md in this directory)
  EnsureRead, EnsureInsert
      src/repositories/agent_conversations_pg.py::ensure_main;
      app/api/agent_conversations.py::ensure_agent_conversation
  PersonCreate, CreateCount, CreateInsert
      app/api/agent_topics.py::create_agent_topic;
      agent_conversations_pg.py::create_topic, _lock_pair, _create_topic_on,
      _count_open_topics
  Close, Reopen
      app/api/agent_topics.py::update_agent_thread, update_topic_for;
      agent_conversations_pg.py::update_topic; app/api/chat.py::turn_status
  Send, SendCheck, SendAdmit
      app/chat/manager.py::send_user_message,
      refuse_revoked_main_conversation, _with_agent_posts_note,
      _consume_agent_posts;
      app/chat/agent_conversations.py::main_conversation_runnable;
      src/repositories/chat_messages_pg.py::_insert_message,
      _refuse_closed_topic; agent_conversations_pg.py::unseen_agent_posts,
      consume_agent_posts
  RunnerDone
      app/chat/runner.py main loop (done frame, next queued stdin frame)
  TurnFinish
      app/chat/manager.py::_pump_frames;
      app/chat/session_status.py::publish_executing_turn
  NoteAway
      app/chat/manager.py::_note_away_reply;
      agent_conversations_pg.py::note_away_reply
  MarkRead
      app/api/agent_topics.py::mark_agent_thread_read;
      app/api/agent_conversations.py::mark_agent_conversation_read;
      agent_conversations_pg.py::mark_read
  Post
      app/api/agent_topics.py::create_agent_post, require_posting_session;
      app/chat/agent_posting.py::post_to_agent_thread, execution_identity;
      src/repositories/agent_runs_pg.py::open_run_id_for_session;
      app/chat/manager.py::executing_turn_id;
      app/chat/session_status.py::read_executing_turn;
      agent_conversations_pg.py::post_to_thread, append_agent_post,
      advance_agent_post_seq
  DTarget
      src/personal_agent/delivery.py::_target_for, _choose_target;
      src/personal_agent/conversation.py::resolve_main;
      src/repositories/personal_agent_batches_pg.py::set_conversation_target
  DDrop
      delivery.py::_gate, _blocked, _skip_unsent
  DGate
      delivery.py::_conversation_step, _deliver_message_inbox, _gate;
      conversation.py::still_bound
  DWrite
      personal_agent_batches_pg.py::claim_destination_on;
      src/personal_agent/notices.py::claim_for_message; conversation.py::post;
      notifications_inbox_repo.add_on
  Fallback
      notices.py::run_fallback, deliver_fallback, _fallback_into_conversation
  EnvStep
      app/switches.py agent_conversations, agent_topics,
      personal_artifact_agent; src/personal_agent/owner_reads.py::_live_owner;
      src/repositories/agents_pg.py::get_runnable_by_slug;
      src/voice/instructions.py::assert_email_may_use
  ThreadsKept
      src/repositories/chat_sessions_pg.py::archive_session,
      hard_delete_session, archive_empty_user_sessions
*)
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
  MaxThreads, TopicLimit, MaxSends, MaxPostAttempts, MaxPerRun, InjectLimit,
  MaxEnv, MaxSkew, Keys, Vals, Ensurers, Creators, Deliverers,
  Producer, Admission, CreateLock, MainIndex, Identity, NoticeAtomic, PAGate,
  AllowChild, AllowPA, AllowSwitch, AllowRevoke, AllowAway, AllowMarkRead, InitMain, RunnerLag,
  FingerprintCheck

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
Posts == {m \in postLog : m.kind = "post"}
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
SendAllowed(t) ==
  /\ Used(t)
  /\ Runnable(th[t].agent)
  /\ th[t].kind = "topic" => (TopicsOn /\ ~th[t].closed)

AdmitHist(t) ==
  hist \cup (IF th[t].closed THEN {"closed_append"} ELSE {})
       \cup (IF ~Runnable(th[t].agent) THEN {"turn_revoked"} ELSE {})
       \cup (IF th[t].kind = "topic" /\ ~TopicsOn THEN {"turn_switch_off"} ELSE {})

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
         receipt == {m \in Posts : m.prod = pid /\ m.key = k}
         d == Dest(s, g)
         ag == SessAgent(s)
         pe == SessPerson(s)
     IN IF TopicsOn /\ SessRunnable(s) /\ receipt # {}
        THEN LET same == \E m \in receipt : m.val = v /\ m.target = g
                 outcome == IF same THEN "replay" ELSE IF FingerprintCheck THEN "refused" ELSE "changed_replay"
             IN /\ attempts' = attempts + 1
                /\ postLog' = IF outcome = "changed_replay" THEN postLog \cup
                     {[kind |-> outcome, uid |-> 0, prod |-> pid, tprod |-> TrueProd(s), key |-> k, val |-> v,
                       target |-> g, dest |-> 0, pair |-> TruePair(s)]} ELSE postLog
                /\ hist' = hist \cup (IF outcome # "refused" /\ \E m \in receipt : m.tprod # TrueProd(s)
                                      THEN {"swallowed"} ELSE {})
                                \cup (IF outcome = "refused" THEN {"conflict_refused"} ELSE {})
             /\ UNCHANGED << th, posts, injected, uid, skews, epc, eSaw, cpc >>
             /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars
        ELSE IF ~TopicsOn \/ ~SessRunnable(s)
             \/ Cardinality({m \in Posts : m.prod = pid}) >= MaxPerRun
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
                    {[kind |-> "post", uid |-> uid + 1, prod |-> pid, tprod |-> TrueProd(s), key |-> k, val |-> v,
                      target |-> g, dest |-> d, pair |-> TruePair(s)]}
               /\ hist' = hist \cup (IF th1[d].closed THEN {"closed_append"} ELSE {})
               /\ UNCHANGED << injected, epc, eSaw, cpc >>
               /\ UNCHANGED turnVars /\ UNCHANGED envVars /\ UNCHANGED paVars

-----------------------------------------------------------------------------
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
  \A m1, m2 \in Posts : (m1.tprod = m2.tprod /\ m1.key = m2.key) => m1.uid = m2.uid

ChangedPayloadRefused ==
  /\ \A m1, m2 \in Posts :
       (m1.prod = m2.prod /\ m1.key = m2.key) => (m1.val = m2.val /\ m1.target = m2.target)
  /\ \A r \in postLog : r.kind = "changed_replay" =>
       \E m \in Posts : m.prod = r.prod /\ m.key = r.key /\ m.val = r.val /\ m.target = r.target

NoSwallowedPost == "swallowed" \notin hist

RateLimitHeld ==
  \A m \in Posts : Cardinality({x \in Posts : x.tprod = m.tprod}) <= MaxPerRun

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
  \A m \in Posts : << th[m.dest].person, th[m.dest].agent >> = m.pair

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
