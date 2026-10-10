----------------------------- MODULE ModeTornRead -----------------------------
(***************************************************************************)
(* A request decides a BigQuery table's mode while admins change the      *)
(* table's override and its connection's mode. Every admin write here     *)
(* passes the widen gate WITHOUT confirm_widen: no committed state ever   *)
(* moves the table from passthrough to service.                           *)
(*                                                                         *)
(* Action -> code                                                          *)
(*   SetOverride / SetConn  admin.py PUT /registry/{id},                   *)
(*                admin_source_connections.py PUT: each one commit, under  *)
(*                the enforcement lease; the gate refuses a widening one   *)
(*                (modelled: a widening write is simply not enabled)       *)
(*   ReadRow      the caller's registry row, read before the resolver     *)
(*   ReadConn     the connection list and default, read separately        *)
(*   ReadBoth     src/source_access/modes.py load_snapshot ->             *)
(*                source_enforcement_snapshot_pg.load: registry rows,      *)
(*                connections and default in one REPEATABLE READ READ ONLY *)
(*                transaction; EnforcementSnapshot.mode takes the row     *)
(*                from that snapshot, never the caller's copy              *)
(*   Decide       EnforcementSnapshot.mode: override, else the            *)
(*                connection's mode                                        *)
(*                                                                         *)
(* Snapshot = FALSE, RowFirst = TRUE: the code before the snapshot,        *)
(* ModeResolver().mode(row) on a row read earlier. RowFirst = FALSE:       *)
(* bigquery_read_posture and RegistryTargets.load read connections first.  *)
(* Snapshot = TRUE is the code now.                                       *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS RowFirst, Snapshot

VARIABLES override, conn, pc, seenOverride, seenConn, alwaysPt, verdict

vars == <<override, conn, pc, seenOverride, seenConn, alwaysPt, verdict>>

Eff(o, c) == IF o = "inherit" THEN c ELSE o

Init ==
  /\ override \in {"inherit", "passthrough", "service"}
  /\ conn \in {"passthrough", "service"}
  /\ pc = "idle"
  /\ seenOverride = "none" /\ seenConn = "none"
  /\ alwaysPt = FALSE /\ verdict = "none"

Track(o, c) == alwaysPt' = (alwaysPt /\ (pc = "idle" \/ Eff(o, c) = "passthrough"))

NotWidening(o, c) == ~(Eff(override, conn) = "passthrough" /\ Eff(o, c) = "service")

SetOverride ==
  \E o \in {"inherit", "passthrough", "service"} :
    /\ o # override /\ NotWidening(o, conn)
    /\ override' = o
    /\ IF pc = "idle" THEN UNCHANGED alwaysPt ELSE Track(o, conn)
    /\ UNCHANGED <<conn, pc, seenOverride, seenConn, verdict>>

SetConn ==
  \E c \in {"passthrough", "service"} :
    /\ c # conn /\ NotWidening(override, c)
    /\ conn' = c
    /\ IF pc = "idle" THEN UNCHANGED alwaysPt ELSE Track(override, c)
    /\ UNCHANGED <<override, pc, seenOverride, seenConn, verdict>>

Begin ==
  /\ pc = "idle"
  /\ pc' = "reading"
  /\ alwaysPt' = (Eff(override, conn) = "passthrough")
  /\ seenOverride' = "none" /\ seenConn' = "none" /\ verdict' = "none"
  /\ UNCHANGED <<override, conn>>

ReadBoth ==
  /\ Snapshot /\ pc = "reading" /\ seenOverride = "none" /\ seenConn = "none"
  /\ seenOverride' = override /\ seenConn' = conn
  /\ UNCHANGED <<override, conn, pc, alwaysPt, verdict>>

ReadRow ==
  /\ ~Snapshot /\ pc = "reading" /\ seenOverride = "none"
  /\ (RowFirst \/ seenConn # "none")
  /\ seenOverride' = override
  /\ UNCHANGED <<override, conn, pc, seenConn, alwaysPt, verdict>>

ReadConn ==
  /\ ~Snapshot /\ pc = "reading" /\ seenConn = "none"
  /\ (~RowFirst \/ seenOverride # "none")
  /\ seenConn' = conn
  /\ UNCHANGED <<override, conn, pc, seenOverride, alwaysPt, verdict>>

Decide ==
  /\ pc = "reading" /\ seenOverride # "none" /\ seenConn # "none"
  /\ verdict' = Eff(seenOverride, seenConn)
  /\ pc' = "decided"
  /\ UNCHANGED <<override, conn, seenOverride, seenConn, alwaysPt>>

Done ==
  /\ pc = "decided"
  /\ pc' = "idle"
  /\ UNCHANGED <<override, conn, seenOverride, seenConn, alwaysPt, verdict>>

Next == SetOverride \/ SetConn \/ Begin \/ ReadBoth \/ ReadRow \/ ReadConn \/ Decide \/ Done

Spec == Init /\ [][Next]_vars

\* A table that reads as passthrough in every committed state during the
\* request is never decided as service by that request.
NoTornService == (pc = "decided" /\ alwaysPt) => verdict = "passthrough"
===============================================================================
