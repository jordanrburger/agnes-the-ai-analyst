------------------------------ MODULE SessionFlow ------------------------------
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
