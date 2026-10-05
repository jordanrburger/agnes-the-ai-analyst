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
(*   StartRead   source_access/bigquery.py user_bq_access ->               *)
(*               session_audience.claim_private: one UPDATE ... RETURNING  *)
(*               that needs an allowed origin and no other participant,    *)
(*               and sets private_since before the token is fetched.       *)
(*   FinishRead  run_user_query_to_arrow: the rows land in the transcript  *)
(*               (after the claim is asserted again).                      *)
(*   ReadTranscript(v)  GET /api/v1/sessions/{id}, /artifacts, run-history *)
(*               summaries, the conversation corpus: OwnerReadsTranscript. *)
(*               A private session is the starter's alone.                 *)
(*   Remember / NextRun(v)  agent memory notebook, put into every later    *)
(*               run of the agent: MemoryCarries. Not covered by Private;  *)
(*               an accepted limit.                                        *)
(*                                                                         *)
(* Private = FALSE, CoDriveEscalates = FALSE is the pre-fix code.          *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS CoDriveEscalates, OwnerReadsTranscript, MemoryCarries, Private

Users == {"s", "p"}
Allowed == [u \in Users |-> u = "s"]

VARIABLES origin, pending, inflight, transcript, memory, private, drovers, foreignRead, leak

vars == <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead, leak>>

Eligible == origin = "person" /\ (Private => drovers \subseteq {"s"})

Init ==
  /\ origin = "person"
  /\ pending = "none"
  /\ inflight = FALSE
  /\ transcript = FALSE /\ memory = FALSE /\ private = FALSE
  /\ drovers = {}
  /\ foreignRead = FALSE /\ leak = FALSE

Drive(u) ==
  /\ pending = "none"
  /\ ~(private /\ u # "s")
  /\ pending' = u
  /\ drovers' = drovers \cup {u}
  /\ origin' = IF u # "s" /\ CoDriveEscalates THEN "refused" ELSE origin
  /\ UNCHANGED <<inflight, transcript, memory, private, foreignRead, leak>>

Join(u) ==
  /\ u # "s"
  /\ ~private
  /\ drovers' = drovers \cup {u}
  /\ origin' = IF Private THEN "refused" ELSE origin
  /\ UNCHANGED <<pending, inflight, transcript, memory, private, foreignRead, leak>>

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

FinishRead ==
  /\ inflight
  /\ inflight' = FALSE
  /\ pending' = "none"
  /\ IF Private /\ ~Eligible
       THEN UNCHANGED <<transcript, leak>>
       ELSE /\ transcript' = TRUE
            /\ leak' = (leak \/ ~Allowed[pending])
  /\ UNCHANGED <<origin, memory, private, drovers, foreignRead>>

ReadTranscript(v) ==
  /\ transcript
  /\ \/ v = "s"
     \/ (v \in drovers \/ OwnerReadsTranscript) /\ ~private
  /\ leak' = (leak \/ ~Allowed[v])
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead>>

Remember ==
  /\ transcript /\ MemoryCarries /\ ~memory
  /\ memory' = TRUE
  /\ UNCHANGED <<origin, pending, inflight, transcript, private, drovers, foreignRead, leak>>

NextRun(v) ==
  /\ memory
  /\ leak' = (leak \/ ~Allowed[v])
  /\ UNCHANGED <<origin, pending, inflight, transcript, memory, private, drovers, foreignRead>>

Next ==
  \/ \E u \in Users : Drive(u) \/ Join(u) \/ ReadTranscript(u) \/ NextRun(u)
  \/ StartRead \/ FinishRead \/ Remember

Spec == Init /\ [][Next]_vars

NoForeignRequester == ~foreignRead
NoResultLeak == ~leak
===============================================================================
