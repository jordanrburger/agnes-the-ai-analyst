------------------------------ MODULE SessionFlow ------------------------------
(***************************************************************************)
(* Where a passthrough result goes after the read. Person s starts a chat  *)
(* session and BigQuery lets s read the rows; person p (a co-drive         *)
(* participant, an invitee, or the owner of the shared agent) is denied    *)
(* them.                                                                   *)
(*                                                                         *)
(* Action -> code (files under app/ and src/)                              *)
(*   Drive(u)    a turn submitted by u. API drive by a non-starter:        *)
(*               api/agent_sessions.py require_driving_session_principal   *)
(*               marks the origin foreign_driver; a web co-drive turn      *)
(*               (api/chat.py ws_join) does too: CoDriveEscalates. Once    *)
(*               the session is private, require_session_principal answers *)
(*               404 to anyone but the starter: Private.                   *)
(*   Join(u)     api/chat_copresence.py invite / join-ticket / ws_join.    *)
(*               invite runs session_audience.mark_shared (origin shared,  *)
(*               WHERE private_since IS NULL), refused on a private one.   *)
(*   StartRead   connectors/bigquery/delegated.py user_bq_access ->        *)
(*               session_audience.claim_private: one UPDATE ... RETURNING  *)
(*               that needs an allowed origin and no other participant,    *)
(*               and sets private_since once the token is in hand, before  *)
(*               any job starts.                                           *)
(*   FinishRead  run_user_query_to_arrow: the rows land in the transcript  *)
(*               (after the claim is asserted again).                      *)
(*   ReadTranscript(v)  GET /api/v1/sessions/{id}, /artifacts, run-history *)
(*               summaries, the conversation corpus: OwnerReadsTranscript. *)
(*               A private session is the starter's alone.                 *)
(*   Remember / NextRun(v)  agent memory notebook, put into every later    *)
(*               run of the agent: MemoryCarries. Not covered by Private;  *)
(*               an accepted limit.                                        *)
(*                                                                         *)
(*   Delegate(o) app/chat/manager.py handle_delegation: the turn hands a  *)
(*               message written from the transcript to agent o's child    *)
(*               session (delegated_from = this session). Under            *)
(*               DelegationGuard a private session delegates only to the   *)
(*               starter's own agent (session_audience.                    *)
(*               delegation_child_private) and the child is created        *)
(*               private.                                                  *)
(*   ChildRead   a delegated read in the child: the claim also needs the   *)
(*               parent private to the same starter, claiming an eligible  *)
(*               parent in the same transaction (chat_sessions_pg          *)
(*               claim_private).                                           *)
(*   Answer      handle_delegation returns the child's answer to the       *)
(*               parent, re-checked by delegated_answer_may_return.        *)
(*   ReadChild(v) the child's transcript: its starter, or the agent owner  *)
(*               o while the child is not private.                         *)
(*   ReadForeignParent  p owns the agent of a parent on someone else's     *)
(*               agent (parentForeign) and reads it while it is not        *)
(*               private: such a parent can never become private.          *)
(*                                                                         *)
(* Private = FALSE, CoDriveEscalates = FALSE is the pre-fix code;          *)
(* DelegationGuard = FALSE is the code before the delegation fix.          *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS CoDriveEscalates, OwnerReadsTranscript, MemoryCarries, Private, DelegationGuard

Users == {"s", "p"}
Allowed == [u \in Users |-> u = "s"]

VARIABLES origin, pending, inflight, transcript, memory, private, drovers, foreignRead, leak,
          parentForeign, childOwner, childPrivate, childRows

childVars == <<parentForeign, childOwner, childPrivate, childRows>>
vars == <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead, leak, childVars>>

Eligible == origin = "person" /\ (Private => drovers \subseteq {"s"} /\ ~parentForeign)

Init ==
  /\ origin = "person"
  /\ pending = "none"
  /\ inflight = FALSE
  /\ transcript = FALSE /\ memory = FALSE /\ private = FALSE
  /\ drovers = {}
  /\ foreignRead = FALSE /\ leak = FALSE
  /\ parentForeign \in BOOLEAN
  /\ childOwner = "none" /\ childPrivate = FALSE /\ childRows = FALSE

Drive(u) ==
  /\ pending = "none"
  /\ ~(private /\ u # "s")
  /\ pending' = u
  /\ drovers' = drovers \cup {u}
  /\ origin' = IF u # "s" /\ CoDriveEscalates THEN "refused" ELSE origin
  /\ UNCHANGED <<inflight, transcript, memory, private, foreignRead, leak>>
  /\ UNCHANGED childVars

Join(u) ==
  /\ u # "s"
  /\ ~private
  /\ drovers' = drovers \cup {u}
  /\ origin' = IF Private THEN "refused" ELSE origin
  /\ UNCHANGED <<pending, inflight, transcript, memory, private, foreignRead, leak>>
  /\ UNCHANGED childVars

StartRead ==
  /\ pending # "none" /\ ~inflight
  /\ IF Eligible
       THEN /\ inflight' = TRUE
            /\ private' = (private \/ Private)
            /\ foreignRead' = (foreignRead \/ pending # "s")
            /\ UNCHANGED pending
       ELSE /\ pending' = "none"
            /\ UNCHANGED <<inflight, private, foreignRead>>
  /\ UNCHANGED <<origin, transcript, memory, drovers, leak>>
  /\ UNCHANGED childVars

FinishRead ==
  /\ inflight
  /\ inflight' = FALSE
  /\ pending' = "none"
  /\ IF Private /\ ~Eligible
       THEN UNCHANGED <<transcript, leak>>
       ELSE /\ transcript' = TRUE
            /\ leak' = (leak \/ ~Allowed[pending])
  /\ UNCHANGED <<origin, memory, private, drovers, foreignRead>>
  /\ UNCHANGED childVars

ReadTranscript(v) ==
  /\ transcript
  /\ \/ v = "s"
     \/ (v \in drovers \/ OwnerReadsTranscript) /\ ~private
  /\ leak' = (leak \/ ~Allowed[v])
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead>>
  /\ UNCHANGED childVars

Remember ==
  /\ transcript /\ MemoryCarries /\ ~memory
  /\ memory' = TRUE
  /\ UNCHANGED <<origin, pending, inflight, transcript, private, drovers, foreignRead, leak>>
  /\ UNCHANGED childVars

NextRun(v) ==
  /\ memory
  /\ leak' = (leak \/ ~Allowed[v])
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead>>
  /\ UNCHANGED childVars

Delegate(o) ==
  /\ pending = "s" /\ childOwner = "none"
  /\ ~(DelegationGuard /\ private /\ o # "s")
  /\ childOwner' = o
  /\ childPrivate' = (DelegationGuard /\ private)
  /\ childRows' = transcript
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead, leak, parentForeign>>

ParentClaimable == Eligible /\ pending # "none"

ChildRead ==
  /\ childOwner = "s" /\ ~childRows
  /\ (Private => (~DelegationGuard \/ private \/ ParentClaimable))
  /\ private' = (private \/ (Private /\ DelegationGuard))
  /\ childPrivate' = (childPrivate \/ Private)
  /\ childRows' = TRUE
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, drovers, foreignRead, leak, parentForeign, childOwner>>

Answer ==
  /\ childOwner # "none" /\ childRows /\ ~transcript
  /\ ~(DelegationGuard /\ childPrivate /\ ~private)
  /\ transcript' = TRUE
  /\ UNCHANGED <<origin, pending, inflight, memory, private, drovers, foreignRead, leak, childVars>>

ReadChild(v) ==
  /\ childRows
  /\ \/ v = "s"
     \/ v = childOwner /\ ~childPrivate
  /\ leak' = (leak \/ ~Allowed[v])
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead, childVars>>

ReadForeignParent ==
  /\ transcript /\ parentForeign /\ ~private
  /\ leak' = TRUE
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead, childVars>>

Next ==
  \/ \E u \in Users : Drive(u) \/ Join(u) \/ ReadTranscript(u) \/ NextRun(u) \/ Delegate(u) \/ ReadChild(u)
  \/ StartRead \/ FinishRead \/ Remember \/ ChildRead \/ Answer \/ ReadForeignParent

Spec == Init /\ [][Next]_vars

NoForeignRequester == ~foreignRead
NoResultLeak == ~leak
===============================================================================
