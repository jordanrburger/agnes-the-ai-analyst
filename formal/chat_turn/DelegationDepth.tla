---------------------------- MODULE DelegationDepth ----------------------------
(***************************************************************************)
(* The depth-1 delegation guard across the life of a child session.        *)
(*                                                                         *)
(* Variable / action  ->  code it models (app/chat/manager.py)             *)
(*   exists[s]     a chat_sessions row                                     *)
(*   agentApi[s]   the row is an agent-API session (surface=api AND        *)
(*                 agent_id set) -- the only kind handle_delegation makes  *)
(*   rowDepth[s]   chat_sessions.delegation_depth (migration 0167);        *)
(*                 Unknown = NULL: a pre-0167 agent-API row (backfill), or *)
(*                 every row on the frozen DuckDB app-state backend        *)
(*   memo[s]       ChatManager._unpersisted_delegation_depth: the depth    *)
(*                 this PROCESS recorded at create_session when the row    *)
(*                 reads back None (DuckDB) and the fail-closed fallback   *)
(*                 would differ -- in practice an agent-API session at     *)
(*                 depth 0; lost on restart                                *)
(*   live[s]       an entry in ChatManager._live                           *)
(*   depth[s]      LiveSession.delegation_depth                            *)
(*   parent[s]     which session delegated to s (ground truth)             *)
(*   DepthOf(s)    _delegation_depth_of: row value, else memo, else        *)
(*                 MaxDepth for an agent-API session, else 0               *)
(*   Delegate(s,c) handle_delegation: depth guard, then create_session(    *)
(*                 surface=API, agent_id=..., delegation_depth=depth+1),   *)
(*                 attach -> _spawn_live(DepthOf)                          *)
(*   Evict(s)      the LiveSession leaves _live: reaper GC, pause,         *)
(*                 takeover by another gateway                             *)
(*   Restart       process restart / deploy: _live and memo are gone       *)
(*   Revive(s)     a later message/attach rebuilds it: _resume_from_row,   *)
(*                 _takeover_foreign_session, _spawn_live -- all DepthOf    *)
(*                                                                         *)
(* Pre-fix counterexample (DepthAtMostOne): depth lived only in memory,    *)
(* set once by the delegating gateway's first _spawn_live.                 *)
(*   1. s0 (depth 0) delegates to s1: s1 spawned with depth 1              *)
(*   2. s1 is evicted (restart / reaper / takeover)                        *)
(*   3. a later message revives s1 with the default depth 0                *)
(*   4. s1 delegates to s2 -> a two-hop chain s0 -> s1 -> s2               *)
(* Fixed by #2946: the depth is written on the child's row at creation and *)
(* every rebuild reads it back; unknown depth is MaxDepth for an agent-API *)
(* session (fail closed) and 0 otherwise.                                  *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Sessions, Root, None, Unknown, MaxDepth, Backend   \* "pg" | "duckdb"

VARIABLES exists, agentApi, rowDepth, memo, live, depth, parent
vars == <<exists, agentApi, rowDepth, memo, live, depth, parent>>

DepthOf(s) == IF rowDepth[s] # Unknown THEN rowDepth[s]
              ELSE IF memo[s] # Unknown THEN memo[s]
              ELSE IF agentApi[s] THEN MaxDepth ELSE 0

\* The root row: any surface; on Postgres an agent-API row may predate 0167.
RootRowDepths(api) == IF Backend = "duckdb" THEN {Unknown}
                      ELSE IF api THEN {0, Unknown} ELSE {0}

Init ==
  /\ exists = [s \in Sessions |-> s = Root]
  /\ agentApi \in {f \in [Sessions -> BOOLEAN] : \A s \in Sessions : s # Root => ~f[s]}
  /\ rowDepth \in {f \in [Sessions -> {0, Unknown}] :
                     /\ f[Root] \in RootRowDepths(agentApi[Root])
                     /\ \A s \in Sessions : s # Root => f[s] = Unknown}
  \* A DuckDB agent-API root this process created itself is recorded at 0.
  /\ memo \in {f \in [Sessions -> {0, Unknown}] :
                 /\ f[Root] \in (IF Backend = "duckdb" /\ agentApi[Root] THEN {0, Unknown} ELSE {Unknown})
                 /\ \A s \in Sessions : s # Root => f[s] = Unknown}
  /\ live = [s \in Sessions |-> s = Root]
  /\ depth = [s \in Sessions |-> IF s = Root THEN DepthOf(Root) ELSE 0]
  /\ parent = [s \in Sessions |-> None]

Delegate(s, c) ==
  /\ live[s] /\ ~exists[c] /\ depth[s] < MaxDepth
  /\ exists' = [exists EXCEPT ![c] = TRUE]
  /\ agentApi' = [agentApi EXCEPT ![c] = TRUE]
  /\ rowDepth' = [rowDepth EXCEPT ![c] = IF Backend = "pg" THEN depth[s] + 1 ELSE Unknown]
  \* create_session records in-process only when the row reads back None
  \* AND the fail-closed fallback (MaxDepth for an agent-API row) differs.
  /\ memo' = [memo EXCEPT ![c] = IF Backend = "duckdb" /\ MaxDepth # depth[s] + 1
                                   THEN depth[s] + 1 ELSE @]
  /\ live' = [live EXCEPT ![c] = TRUE]
  /\ depth' = [depth EXCEPT ![c] = depth[s] + 1]      \* = DepthOf(c) after create
  /\ parent' = [parent EXCEPT ![c] = s]

Evict(s) == live[s] /\ live' = [live EXCEPT ![s] = FALSE]
            /\ UNCHANGED <<exists, agentApi, rowDepth, memo, depth, parent>>

Restart == /\ live' = [s \in Sessions |-> FALSE]
           /\ memo' = [s \in Sessions |-> Unknown]
           /\ UNCHANGED <<exists, agentApi, rowDepth, depth, parent>>

Revive(s) ==
  /\ exists[s] /\ ~live[s]
  /\ live' = [live EXCEPT ![s] = TRUE]
  /\ depth' = [depth EXCEPT ![s] = DepthOf(s)]
  /\ UNCHANGED <<exists, agentApi, rowDepth, memo, parent>>

Next == Restart \/ \E s, c \in Sessions : Delegate(s, c) \/ Evict(s) \/ Revive(s)
Spec == Init /\ [][Next]_vars

\* No delegation chain is ever longer than one hop.
DepthAtMostOne == \A s \in Sessions : parent[s] # None => parent[parent[s]] = None
=============================================================================
