---------------------------- MODULE HumanDecisions ----------------------------
(***************************************************************************)
(* The human decision protocol of the Agnes iPhone app v3 (design step,    *)
(* before code): one request that needs a person, answered from the web,   *)
(* the phone app, a lock-screen notification action or Slack, decided by   *)
(* the server, racing push delivery and retract, lost requests and lost    *)
(* responses with a person's Resend, expiry, re-ask, sign-out, a revised   *)
(* request and an optional deputy hand-off ("Pass on").                    *)
(*                                                                         *)
(* Kind = "chat": an approval card of an interactive turn. The DECIDER is  *)
(* the runner's ApprovalGate (first answer wins, then the future is gone); *)
(* the server's answer API only sees the card registry (`view`), which     *)
(* closes when the runner's resolution frame arrives.                      *)
(* Kind = "workflow": a workflow approval row. The DECIDER is the row,     *)
(* decided under FOR UPDATE in one transaction, so the API's view and the  *)
(* decider are the same state.                                             *)
(*                                                                         *)
(* Requests: 1 is the original. 2 exists only after a re-ask of an expired *)
(* 1 (switch approval_ask_again, "Try again") or after a revision that     *)
(* cancels 1 and raises 2 with a different payload (an agent re-raising a  *)
(* changed card; a workflow invocation re-requested after cancel). The     *)
(* payload is fixed per request id, so "the payload the person saw" is     *)
(* the request id plus its payload_hash, and "the current payload" is      *)
(* whatever the address a submit names resolves to now. LowRisk is the    *)
(* set of requests the server marks low-risk (1 low, 2 high in the cfgs).  *)
(*                                                                         *)
(* Variable / action  ->  code it models                                   *)
(*   st[r], view[r]   decider state / answer-API view.                     *)
(*                    chat: runner ApprovalGate future and                 *)
(*                    app/chat/manager.py:ChatManager._card_is_open;       *)
(*                    workflow: src/repositories/workflow_approvals_pg.py  *)
(*                    states pending/approved|denied(=decided)/expired/    *)
(*                    cancelled (consumed = Consume)                       *)
(*   Ingress*         the route's auth dependency, evaluated once at the   *)
(*                    start of the request: app/api/agent_sessions.py:     *)
(*                    answer_session_approval (PAT allowed) and            *)
(*                    app/api/workflow_approvals.py:decide_approval        *)
(*                    (require_session_token refuses every PAT)            *)
(*   Decide*/Write    chat: ChatManager.deliver_approval_decision /        *)
(*                    deliver_question_answer -> app/chat/card_answers.py: *)
(*                    CardAnswers.answer (first answer per card wins in the*)
(*                    manager; a later one while the card is open is not   *)
(*                    sent and reports already_answered) ->                *)
(*                    _deliver_person_decision; workflow:                  *)
(*                    approvals.decide_by_person (payload_hash compare) -> *)
(*                    WorkflowApprovalsRepo.decide (state, expires_at,     *)
(*                    _eligible under lock)                                *)
(*   FakeAck          the answer route before CardAnswers: a second answer *)
(*                    while the card was open was a no-op at the gate and  *)
(*                    still reported delivered: true (AckIsResolution FALSE)*)
(*   ResolutionSeen   the runner's approval_resolved frame closing the     *)
(*                    card registry (_record_approval_on_tool_call)        *)
(*   Expire           chat: ApprovalGate timeout, app/chat/config.py       *)
(*                    approval_timeout_seconds = 300 (question 1800);      *)
(*                    workflow: WorkflowApprovalsRepo.expire_due, 72 h     *)
(*                    (src/workflows/approvals.py DEFAULT_APPROVAL_TTL_HOURS)*)
(*   AskAgainStep     app/chat/approval_timeout.py (switch                 *)
(*                    approval_ask_again): the timed-out card is kept with *)
(*                    "Try again"; the retry is a NEW request              *)
(*   Revise           a pending request replaced by a changed one          *)
(*   PushDeliver      src/push/service.py:enqueue + src/push/delivery.py:  *)
(*                    run_push_deliver; one collapse slot per item, so a   *)
(*                    newer push replaces the older notification           *)
(*   Retract          src/push/service.py:card_resolved -> enqueue_retract *)
(*                    (a silent push to every device whose card alert was  *)
(*                    sent; delivery.py:run_push_deliver enqueues it too   *)
(*                    when the card resolved while its alert was in flight);*)
(*                    _preflight skips presence and pending for a retract  *)
(*   SignOut          clients/ios AppModel.signOut -> DELETE               *)
(*                    /auth/tokens/{id}; delivery.py:_preflight disables a *)
(*                    binding whose token is revoked (no more pushes,      *)
(*                    retracts included)                                   *)
(*   Send/Retry       the client submit; Retry is the person's explicit    *)
(*                    Resend (clients/ios README: an uncertain answer is   *)
(*                    never retried on its own), same Idempotency-Key header:*)
(*                    chat CardAnswers (in memory, per card), workflow     *)
(*                    idempotency_key/idempotency_fingerprint on the       *)
(*                    workflow_approvals / workflow_human_tasks row        *)
(*   LoseReq/LoseResp network loss of a request or of its response         *)
(*   PassOn           v3 "Pass on": hand one workflow approval to the      *)
(*                    owner's active deputy (workflow_deputies, _eligible) *)
(*   Extend           v3 D3: the phone asks for more time                  *)
(*   Consume          the agent / engine receives the outcome (chat: the   *)
(*                    tool call continues or is refused; workflow:         *)
(*                    consume_in)                                          *)
(*                                                                         *)
(* Open design choices (constants):                                        *)
(*   LockScreenApprove   D1 "none" | "deny_only" | "low_risk_with_unlock"  *)
(*   PhoneMayDecideWorkflow  D2; TRUE assumes a per-decision proof bound   *)
(*                       to person + item + payload (a phone submit is     *)
(*                       then Bound and token-checked like any phone call) *)
(*   ExtendExpiryWithPhone   D3                                            *)
(* Rules the builder must implement (TRUE in the passing cfgs; each        *)
(* FALSE/TRUE flip in an EXPECT cfg shows why it exists):                  *)
(*   AtomicDecide, AckIsResolution, IdempotencyKey, LockSendsHash,         *)
(*   ServerEnforcesLockPolicy, RetractOnResolve, TokenCheckedAtDecide,     *)
(*   PassOnSetsAssignee, EligibilityAtMint (FALSE is the rule),            *)
(*   ExtendInDecider.                                                      *)
(*                                                                         *)
(* Not modelled: a modified client lying about what it showed (the        *)
(* server cannot know what was on a screen; it can only bind the submit    *)
(* to an id + hash), device unlock itself (iOS authenticationRequired),    *)
(* a sign-out whose DELETE fails (the device wipes its copy anyway, the    *)
(* token stays live server-side until it expires), server crash.           *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS
  Kind, Surfaces, LowRisk,
  LockScreenApprove, PhoneMayDecideWorkflow, ExtendExpiryWithPhone,
  AllowPassOn, AllowRevise, AskAgain, AllowSignOut,
  MaxLoss, MaxRetry, MaxClock,
  AtomicDecide, AckIsResolution, IdempotencyKey, LockSendsHash,
  ServerEnforcesLockPolicy, RetractOnResolve, TokenCheckedAtDecide,
  PassOnSetsAssignee, EligibilityAtMint, ExtendInDecider

Reqs == {1, 2}
TokSurf == {"phone", "lock"}
Outs == {"allow", "deny"}
Actor(s) == IF s = "dweb" THEN "deputy" ELSE "owner"

VARIABLES
  st, cur, view, deadline, shown, ext, assignee, passed, consumed,
  tok, clock, lockN, retractQ,
  seen, seenElig, msg, cs, result,
  net, proc, chk, resp, losses, retries,
  dec

reqv == <<st, cur, view, deadline, shown, ext, assignee, passed, consumed>>
envv == <<tok, clock, lockN, retractQ>>
clientv == <<seen, seenElig, msg, cs, result>>
netv == <<net, proc, chk, resp, losses, retries>>
vars == <<reqv, envv, clientv, netv, dec>>

NoMsg == [s |-> "none", r |-> 0, out |-> "none", elig |-> FALSE, copy |-> 0]

Init ==
  /\ st = [r \in Reqs |-> IF r = 1 THEN "pending" ELSE "none"]
  /\ cur = 1
  /\ view = [r \in Reqs |-> "open"]
  /\ deadline = [r \in Reqs |-> 1]
  /\ shown = [r \in Reqs |-> 1]
  /\ ext = 0
  /\ assignee = [r \in Reqs |-> "pool"]
  /\ passed = [r \in Reqs |-> FALSE]
  /\ consumed = [r \in Reqs |-> FALSE]
  /\ tok = TRUE
  /\ clock = 0
  /\ lockN = 0
  /\ retractQ = FALSE
  /\ seen = [s \in Surfaces |-> 0]
  /\ seenElig = [s \in Surfaces |-> FALSE]
  /\ msg = [s \in Surfaces |-> NoMsg]
  /\ cs = [s \in Surfaces |-> "idle"]
  /\ result = [s \in Surfaces |-> "none"]
  /\ net = {} /\ proc = {} /\ chk = {} /\ resp = {}
  /\ losses = 0 /\ retries = 0
  /\ dec = {}

Eligible(s, r) ==
  IF Kind = "chat" THEN Actor(s) = "owner"
  ELSE IF Actor(s) = "owner" THEN assignee[r] = "pool"
  ELSE assignee[r] \in {"pool", "deputy"}

Visible(s) ==
  CASE s = "slack" -> Kind = "chat"
    [] s = "dweb" -> Kind = "workflow"
    [] OTHER -> TRUE

ClientMay(s) ==
  CASE s \in TokSurf -> Kind = "chat" \/ PhoneMayDecideWorkflow
    [] OTHER -> Visible(s)

Offered(s, r) ==
  IF s # "lock" THEN Outs
  ELSE CASE LockScreenApprove = "none" -> {}
         [] LockScreenApprove = "deny_only" -> {"deny"}
         [] OTHER -> {"deny"} \cup (IF r \in LowRisk THEN {"allow"} ELSE {})

SurfacePolicy(s, o, t) ==
  /\ Visible(s)
  /\ s \in TokSurf => (Kind = "chat" \/ PhoneMayDecideWorkflow)
  /\ (s = "lock" /\ ServerEnforcesLockPolicy) => o \in Offered("lock", t)

Bound(s) == IF s = "lock" THEN LockSendsHash ELSE TRUE
Target(m) == IF Bound(m.s) THEN m.r ELSE cur

CloseQ(r) == retractQ \/ (RetractOnResolve /\ lockN = r)

Reply(s, res, copy) == resp' = resp \cup {[s |-> s, res |-> res, copy |-> copy]}

-----------------------------------------------------------------------------
(* Time, expiry, re-ask, revision *)

Tick ==
  /\ clock < MaxClock
  /\ clock' = clock + 1
  /\ UNCHANGED <<reqv, tok, lockN, retractQ, clientv, netv, dec>>

Expire(r) ==
  /\ st[r] = "pending"
  /\ clock >= deadline[r]
  /\ st' = [st EXCEPT ![r] = "expired"]
  /\ retractQ' = CloseQ(r)
  /\ UNCHANGED <<cur, view, deadline, shown, ext, assignee, passed, consumed,
                 tok, clock, lockN, clientv, netv, dec>>

NewRequest2 ==
  /\ cur' = 2
  /\ deadline' = [deadline EXCEPT ![2] = clock + 1]
  /\ shown' = [shown EXCEPT ![2] = clock + 1]

AskAgainStep ==
  /\ AskAgain
  /\ cur = 1 /\ st[1] = "expired"
  /\ st' = [st EXCEPT ![2] = "pending"]
  /\ NewRequest2
  /\ UNCHANGED <<view, ext, assignee, passed, consumed, envv, clientv, netv, dec>>

Revise ==
  /\ AllowRevise
  /\ cur = 1 /\ st[1] = "pending"
  /\ st' = [st EXCEPT ![1] = "cancelled", ![2] = "pending"]
  /\ NewRequest2
  /\ retractQ' = CloseQ(1)
  /\ UNCHANGED <<view, ext, assignee, passed, consumed, tok, clock, lockN,
                 clientv, netv, dec>>

ResolutionSeen(r) ==
  /\ Kind = "chat"
  /\ view[r] = "open"
  /\ st[r] \in {"decided", "expired", "cancelled"}
  /\ view' = [view EXCEPT ![r] = "closed"]
  /\ UNCHANGED <<st, cur, deadline, shown, ext, assignee, passed, consumed,
                 envv, clientv, netv, dec>>

Extend ==
  /\ ExtendExpiryWithPhone
  /\ "phone" \in Surfaces
  /\ tok
  /\ ext < 1
  /\ st[cur] = "pending"
  /\ ext' = ext + 1
  /\ shown' = [shown EXCEPT ![cur] = @ + 1]
  /\ deadline' = IF ExtendInDecider \/ Kind = "workflow"
                   THEN [deadline EXCEPT ![cur] = @ + 1] ELSE deadline
  /\ UNCHANGED <<st, cur, view, assignee, passed, consumed, envv, clientv, netv, dec>>

PassOn ==
  /\ AllowPassOn
  /\ Kind = "workflow"
  /\ st[cur] = "pending"
  /\ ~passed[cur]
  /\ passed' = [passed EXCEPT ![cur] = TRUE]
  /\ assignee' = [assignee EXCEPT ![cur] = IF PassOnSetsAssignee THEN "deputy" ELSE "pool"]
  /\ UNCHANGED <<st, cur, view, deadline, shown, ext, consumed, envv, clientv, netv, dec>>

Consume(r) ==
  /\ st[r] = "decided"
  /\ ~consumed[r]
  /\ consumed' = [consumed EXCEPT ![r] = TRUE]
  /\ UNCHANGED <<st, cur, view, deadline, shown, ext, assignee, passed,
                 envv, clientv, netv, dec>>

-----------------------------------------------------------------------------
(* Push, retract, sign-out *)

PushDeliver ==
  /\ "lock" \in Surfaces
  /\ tok
  /\ st[cur] = "pending"
  /\ lockN # cur
  /\ lockN' = cur
  /\ retractQ' = FALSE
  /\ seenElig' = [seenElig EXCEPT !["lock"] = Eligible("lock", cur)]
  /\ UNCHANGED <<reqv, tok, clock, seen, msg, cs, result, netv, dec>>

Retract ==
  /\ retractQ
  /\ tok
  /\ lockN' = 0
  /\ retractQ' = FALSE
  /\ UNCHANGED <<reqv, tok, clock, clientv, netv, dec>>

SignOut ==
  /\ AllowSignOut
  /\ tok
  /\ tok' = FALSE
  /\ UNCHANGED <<reqv, clock, lockN, retractQ, clientv, netv, dec>>

-----------------------------------------------------------------------------
(* Clients *)

View(s) ==
  /\ s # "lock"
  /\ Visible(s)
  /\ cs[s] = "idle"
  /\ s \in TokSurf => tok
  /\ st[cur] = "pending"
  /\ seen[s] # cur
  /\ seen' = [seen EXCEPT ![s] = cur]
  /\ seenElig' = [seenElig EXCEPT ![s] = Eligible(s, cur)]
  /\ UNCHANGED <<reqv, envv, msg, cs, result, netv, dec>>

Send(s, o) ==
  /\ cs[s] = "idle"
  /\ s \in TokSurf => tok
  /\ ClientMay(s)
  /\ LET r == IF s = "lock" THEN lockN ELSE seen[s]
         m == [s |-> s, r |-> r, out |-> o, elig |-> seenElig[s], copy |-> 1]
     IN /\ r # 0
        /\ o \in Offered(s, r)
        /\ msg' = [msg EXCEPT ![s] = m]
        /\ seen' = [seen EXCEPT ![s] = r]
        /\ net' = net \cup {m}
  /\ cs' = [cs EXCEPT ![s] = "waiting"]
  /\ UNCHANGED <<reqv, envv, seenElig, result, proc, chk, resp, losses, retries, dec>>

Retry(s) ==
  /\ cs[s] = "waiting"
  /\ retries < MaxRetry
  /\ s \in TokSurf => tok
  /\ net' = net \cup {[msg[s] EXCEPT !.copy = 2]}
  /\ retries' = retries + 1
  /\ UNCHANGED <<reqv, envv, clientv, proc, chk, resp, losses, dec>>

Receive(y) ==
  /\ y \in resp
  /\ resp' = resp \ {y}
  /\ IF cs[y.s] = "waiting"
       THEN /\ cs' = [cs EXCEPT ![y.s] = "done"]
            /\ result' = [result EXCEPT ![y.s] = y.res]
       ELSE UNCHANGED <<cs, result>>
  /\ UNCHANGED <<reqv, envv, seen, seenElig, msg, net, proc, chk, losses, retries, dec>>

LoseReq(x) ==
  /\ x \in net /\ losses < MaxLoss
  /\ net' = net \ {x} /\ losses' = losses + 1
  /\ UNCHANGED <<reqv, envv, clientv, proc, chk, resp, retries, dec>>

LoseResp(y) ==
  /\ y \in resp /\ losses < MaxLoss
  /\ resp' = resp \ {y} /\ losses' = losses + 1
  /\ UNCHANGED <<reqv, envv, clientv, net, proc, chk, retries, dec>>

-----------------------------------------------------------------------------
(* Server *)

IngressRefuse(x) ==
  /\ x \in net
  /\ x.s \in TokSurf /\ ~tok
  /\ net' = net \ {x}
  /\ Reply(x.s, "unauthorized", x.copy)
  /\ UNCHANGED <<reqv, envv, clientv, proc, chk, losses, retries, dec>>

IngressOk(x) ==
  /\ x \in net
  /\ x.s \in TokSurf => tok
  /\ net' = net \ {x}
  /\ proc' = proc \cup {[m |-> x, auth |-> (x.s \notin TokSurf \/ tok)]}
  /\ UNCHANGED <<reqv, envv, clientv, chk, resp, losses, retries, dec>>

HasPrior(s) == \E d \in dec : d.key = s

TokOK(p) == p.m.s \notin TokSurf \/ (p.auth /\ (TokenCheckedAtDecide => tok))

Checks(p) ==
  LET m == p.m
      t == Target(m)
      eligOK == IF EligibilityAtMint /\ m.s \in TokSurf /\ Kind = "workflow"
                  THEN m.elig ELSE Eligible(m.s, t)
  IN TokOK(p) /\ eligOK /\ SurfacePolicy(m.s, m.out, t)

Ok(p) == Checks(p) /\ st[Target(p.m)] = "pending"

FakeAck(p) ==
  /\ Kind = "chat" /\ ~AckIsResolution
  /\ Checks(p)
  /\ view[Target(p.m)] = "open"
  /\ st[Target(p.m)] = "decided"

Replay(p) == IdempotencyKey /\ HasPrior(p.m.s)

Record(m, t) ==
  [key |-> m.s, r |-> t, seen |-> m.r, seenSt |-> st[m.r], by |-> Actor(m.s),
   out |-> m.out, rev |-> (m.s \in TokSurf /\ ~tok), passed |-> passed[t],
   low |-> (t \in LowRisk)]

AcceptCore(m, t) ==
  /\ st' = [st EXCEPT ![t] = "decided"]
  /\ dec' = dec \cup {Record(m, t)}
  /\ retractQ' = CloseQ(t)
  /\ Reply(m.s, "accepted", m.copy)

DecideReplay(p) ==
  /\ p \in proc /\ Replay(p)
  /\ proc' = proc \ {p}
  /\ Reply(p.m.s, "accepted", p.m.copy)
  /\ UNCHANGED <<reqv, envv, clientv, net, chk, losses, retries, dec>>

DecideRefuse(p) ==
  /\ p \in proc /\ ~Replay(p) /\ ~Ok(p)
  /\ proc' = proc \ {p}
  /\ Reply(p.m.s, CASE FakeAck(p) -> "accepted"
                    [] ~TokOK(p) -> "unauthorized"
                    [] OTHER -> "refused", p.m.copy)
  /\ UNCHANGED <<reqv, envv, clientv, net, chk, losses, retries, dec>>

DecideAccept(p) ==
  /\ p \in proc /\ ~Replay(p) /\ Ok(p) /\ AtomicDecide
  /\ proc' = proc \ {p}
  /\ AcceptCore(p.m, Target(p.m))
  /\ UNCHANGED <<cur, view, deadline, shown, ext, assignee, passed, consumed,
                 tok, clock, lockN, clientv, net, chk, losses, retries>>

DecideCheck(p) ==
  /\ p \in proc /\ ~Replay(p) /\ Ok(p) /\ ~AtomicDecide
  /\ proc' = proc \ {p}
  /\ chk' = chk \cup {[m |-> p.m, t |-> Target(p.m)]}
  /\ UNCHANGED <<reqv, envv, clientv, net, resp, losses, retries, dec>>

Write(c) ==
  /\ c \in chk
  /\ chk' = chk \ {c}
  /\ AcceptCore(c.m, c.t)
  /\ UNCHANGED <<cur, view, deadline, shown, ext, assignee, passed, consumed,
                 tok, clock, lockN, clientv, net, proc, losses, retries>>

-----------------------------------------------------------------------------

Next ==
  \/ Tick \/ AskAgainStep \/ Revise \/ Extend \/ PassOn
  \/ PushDeliver \/ Retract \/ SignOut
  \/ \E r \in Reqs : Expire(r) \/ ResolutionSeen(r) \/ Consume(r)
  \/ \E s \in Surfaces : View(s) \/ Retry(s) \/ \E o \in Outs : Send(s, o)
  \/ \E x \in net : LoseReq(x) \/ IngressRefuse(x) \/ IngressOk(x)
  \/ \E y \in resp : Receive(y) \/ LoseResp(y)
  \/ \E p \in proc : DecideReplay(p) \/ DecideRefuse(p) \/ DecideAccept(p) \/ DecideCheck(p)
  \/ \E c \in chk : Write(c)

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ \A r \in Reqs : WF_vars(Consume(r))

-----------------------------------------------------------------------------
(* Properties *)

TypeOK ==
  /\ st \in [Reqs -> {"none", "pending", "decided", "expired", "cancelled"}]
  /\ cur \in Reqs
  /\ view \in [Reqs -> {"open", "closed"}]
  /\ assignee \in [Reqs -> {"pool", "deputy"}]
  /\ tok \in BOOLEAN
  /\ lockN \in {0} \cup Reqs
  /\ cs \in [Surfaces -> {"idle", "waiting", "done"}]
  /\ result \in [Surfaces -> {"none", "accepted", "refused", "unauthorized"}]

\* A request is decided at most once, whatever surfaces and retries race.
AtMostOneDecision == \A r \in Reqs : Cardinality({d \in dec : d.r = r}) <= 1

\* Nothing runs from an expired card: a decision taken on an expired card is
\* never applied (to it or to the request that re-asked it).
NoActionAfterExpiry == \A d \in dec : d.seenSt # "expired"

\* A decision applies only to the request (id + payload) the person saw.
DecidedWhatWasShown == \A d \in dec : d.r = d.seen

\* After sign-out no phone-originated decision is accepted, in flight or not.
NoDecisionAfterRevoke == \A d \in dec : ~d.rev

\* A resent submit never makes a second decision, and is never reported as
\* refused when its first copy was accepted. ("unauthorized" after a
\* sign-out says nothing about the decision; the client must show the
\* outcome as unknown, never as "not done".)
RetryIsIdempotent ==
  \A s \in Surfaces :
    /\ Cardinality({d \in dec : d.key = s}) <= 1
    /\ result[s] = "refused" => ~HasPrior(s)

\* "Accepted" is only ever said to a surface whose own decision was applied.
ReportedOutcomeTrue == \A s \in Surfaces : result[s] = "accepted" => HasPrior(s)

\* A notification still on the lock screen for a resolved request has a
\* retract on its way, or no push can reach the device any more (signed
\* out), in which case the server refuses its action (NoDecisionAfterRevoke).
ResolvedCardsRetracted ==
  (lockN # 0 /\ st[lockN] # "pending") => (retractQ \/ ~tok)

\* A passed-on item is decided only by the deputy.
DeputyNotBypass == \A d \in dec : d.passed => d.by = "deputy"

\* A lock-screen Approve applies only to a request the server marks low-risk.
LockApproveOnlyLowRisk == \A d \in dec : (d.key = "lock" /\ d.out = "allow") => d.low

\* The phone never shows more time than the decider will actually wait.
ShownDeadlineHonest == \A r \in Reqs : shown[r] <= deadline[r]

\* An answered request reaches the agent (the server stays up).
AnsweredReachesAgent == \A r \in Reqs : (st[r] = "decided") ~> consumed[r]

=============================================================================
