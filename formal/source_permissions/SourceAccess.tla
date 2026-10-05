------------------------------ MODULE SourceAccess ------------------------------
(***************************************************************************)
(* Source-native permissions: the concurrency and time properties of the   *)
(* data-access gateway (map: docs/superpowers/maps/source-permissions,     *)
(* ticket 07). Passthrough is implemented for BigQuery (Phase 1); mirror   *)
(* mode, derived-artifact labels and session uploads are still design.     *)
(*                                                                         *)
(* One protected source object. Each user issues reads (one in flight at a *)
(* time). The source's CURRENT verdict for u is allowed[u].                *)
(*                                                                         *)
(* Variable / action  ->  code (BigQuery passthrough, Phase 1)             *)
(*   slot[u]      identity whose credential u's read executes with. Code   *)
(*                is the SharedConn = FALSE branch: a per-request          *)
(*                UserBqAccess client; nothing user-scoped reaches the     *)
(*                analytics connection, DuckLake reader, BigQuery DuckDB   *)
(*                pool or process token cache. src/db.py                   *)
(*                _reattach_remote_extensions withholds the service        *)
(*                ATTACH; tests/source_access/                             *)
(*                test_no_service_bq_transport_guard.py fails a new        *)
(*                service-identity transport.                              *)
(*   Arm(u)       src/source_access/bigquery.py user_bq_access: resolve    *)
(*                the person (principal.py resolve_passthrough_human),     *)
(*                fetch u's own token, build a fresh client                *)
(*   Execute(u)   app/api/query.py run_catalog_query ->                    *)
(*                _passthrough_bq_or_none, _run_passthrough_select ->      *)
(*                bigquery.py run_user_query_to_arrow (jobs.query); the    *)
(*                source decides for slot[u]. Mirror: Phase 3, not built   *)
(*   Expire(u)    src/source_access/credentials.py get_valid_access_token: *)
(*                invalid_grant marks the row expired and refuses          *)
(*                credential_expired. AllowFallback models the forbidden   *)
(*                "run as the service identity instead" (ticket 15         *)
(*                section 2); no code path retries as the service          *)
(*   Revoke(u)    the source revokes u (IAM, policy tags, row access       *)
(*                policies; BigQuery evaluates them on every jobs.query)   *)
(*   Tick / Sync  time passes / an ACL sync succeeds (mirror mode only;    *)
(*                not built)                                               *)
(*   Build / ReadArtifact(v)  a derived artifact (digest, fact, chunk) is  *)
(*                built, later read by v; FrozenLabels = the label taken   *)
(*                at build time is trusted (rejected, ticket 13)           *)
(*   SessionUpload(u) / ReadCorpus(v)  `agnes push` of a transcript that   *)
(*                holds u's protected result, later read by v -- the       *)
(*                accepted limit of ticket 12 section 4                    *)
(*                                                                         *)
(* Pre-design counterexample, measured on the BigQuery sandbox (ticket 11):*)
(*   1. Arm(analyst)  -- shared secret := analyst token                    *)
(*   2. Arm(hr)       -- shared secret := hr token                         *)
(*   3. Execute(analyst) -- analyst gets HR's 8 rows instead of 1          *)
(* SourceAccess__shared_conn.cfg pins exactly this (NoCrossUser).          *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Users, NoUser, SharedConn, Mode, Limit, AllowFallback, FrozenLabels, AllowSessionUpload

ASSUME /\ NoUser \notin Users
       /\ Mode \in {"passthrough", "mirror"}
       /\ Limit \in Nat
       /\ SharedConn \in BOOLEAN /\ AllowFallback \in BOOLEAN
       /\ FrozenLabels \in BOOLEAN /\ AllowSessionUpload \in BOOLEAN

VARIABLES pc, slot, served, allowed, since, token, mirror, age,
          built, frozen, corpus,
          crossUser, staleServe, fallback, labelLeak, corpusLeak

vars == <<pc, slot, served, allowed, since, token, mirror, age,
          built, frozen, corpus,
          crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Cap(n) == IF n > Limit + 1 THEN Limit + 1 ELSE n

Init ==
  /\ pc = [u \in Users |-> "idle"]
  /\ slot = [u \in Users |-> NoUser]
  /\ served = [u \in Users |-> FALSE]
  /\ allowed = [u \in Users |-> TRUE]
  /\ since = [u \in Users |-> 0]
  /\ token = [u \in Users |-> "valid"]
  /\ mirror = [u \in Users |-> TRUE]
  /\ age = 0
  /\ built = FALSE
  /\ frozen = [u \in Users |-> FALSE]
  /\ corpus = {}
  /\ crossUser = FALSE /\ staleServe = FALSE /\ fallback = FALSE
  /\ labelLeak = FALSE /\ corpusLeak = FALSE


Arm(u) ==
  /\ pc[u] = "idle"
  /\ pc' = [pc EXCEPT ![u] = "armed"]
  /\ slot' = IF SharedConn THEN [x \in Users |-> u] ELSE [slot EXCEPT ![u] = u]
  /\ UNCHANGED <<served, allowed, since, token, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Execute(u) ==
  /\ pc[u] = "armed"
  /\ LET id == slot[u]
         viaFallback == Mode = "passthrough" /\ token[u] = "expired" /\ AllowFallback
         grant == IF Mode = "mirror" THEN mirror[u] /\ age <= Limit
                  ELSE IF token[u] = "valid" THEN allowed[id]
                  ELSE viaFallback
     IN /\ pc' = [pc EXCEPT ![u] = "done"]
        /\ served' = [served EXCEPT ![u] = grant]
        /\ crossUser' = (crossUser \/ (Mode = "passthrough" /\ token[u] = "valid" /\ id # u))
        /\ fallback' = (fallback \/ viaFallback)
        /\ staleServe' = (staleServe \/ (grant /\ ~allowed[u] /\ (Mode = "passthrough" \/ since[u] > Limit)))
  /\ UNCHANGED <<slot, allowed, since, token, mirror, age, built, frozen, corpus,
                 labelLeak, corpusLeak>>

Reset(u) ==
  /\ pc[u] = "done"
  /\ pc' = [pc EXCEPT ![u] = "idle"]
  /\ UNCHANGED <<slot, served, allowed, since, token, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Expire(u) ==
  /\ token[u] = "valid"
  /\ token' = [token EXCEPT ![u] = "expired"]
  /\ UNCHANGED <<pc, slot, served, allowed, since, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Revoke(u) ==
  /\ allowed[u]
  /\ allowed' = [allowed EXCEPT ![u] = FALSE]
  /\ since' = [since EXCEPT ![u] = 0]
  /\ UNCHANGED <<pc, slot, served, token, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Tick ==
  /\ Mode = "mirror"
  /\ age' = Cap(age + 1)
  /\ since' = [u \in Users |-> IF allowed[u] THEN 0 ELSE Cap(since[u] + 1)]
  /\ UNCHANGED <<pc, slot, served, allowed, token, mirror, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Sync ==
  /\ Mode = "mirror"
  /\ mirror' = allowed
  /\ age' = 0
  /\ UNCHANGED <<pc, slot, served, allowed, since, token, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

Build ==
  /\ ~built
  /\ built' = TRUE
  /\ frozen' = allowed
  /\ UNCHANGED <<pc, slot, served, allowed, since, token, mirror, age, corpus,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

ReadArtifact(v) ==
  /\ built
  /\ IF FrozenLabels THEN frozen[v] ELSE allowed[v]
  /\ labelLeak' = (labelLeak \/ ~allowed[v])
  /\ UNCHANGED <<pc, slot, served, allowed, since, token, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, corpusLeak>>

SessionUpload(u) ==
  /\ AllowSessionUpload
  /\ served[u]
  /\ u \notin corpus
  /\ corpus' = corpus \cup {u}
  /\ UNCHANGED <<pc, slot, served, allowed, since, token, mirror, age, built, frozen,
                 crossUser, staleServe, fallback, labelLeak, corpusLeak>>

ReadCorpus(v) ==
  /\ corpus # {}
  /\ corpusLeak' = (corpusLeak \/ ~allowed[v])
  /\ UNCHANGED <<pc, slot, served, allowed, since, token, mirror, age, built, frozen, corpus,
                 crossUser, staleServe, fallback, labelLeak>>

Next ==
  \/ \E u \in Users : Arm(u) \/ Execute(u) \/ Reset(u) \/ Expire(u) \/ Revoke(u)
                      \/ ReadArtifact(u) \/ SessionUpload(u) \/ ReadCorpus(u)
  \/ Tick \/ Sync \/ Build

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* Invariants                                                              *)
(***************************************************************************)
TypeOK ==
  /\ pc \in [Users -> {"idle", "armed", "done"}]
  /\ slot \in [Users -> Users \cup {NoUser}]
  /\ allowed \in [Users -> BOOLEAN] /\ mirror \in [Users -> BOOLEAN]
  /\ age \in 0..(Limit + 1) /\ since \in [Users -> 0..(Limit + 1)]

\* A read never executes under another user's credential (ticket 11).
NoCrossUser == ~crossUser
\* Passthrough serves only on the live verdict; mirror mode serves a revoked
\* user at most Limit ticks after the revocation (tickets 17, 04).
BoundedStaleness == ~staleServe
\* An expired/missing delegated token never silently becomes the service
\* identity (ticket 15 section 2).
NoServiceFallback == ~fallback
\* A derived artifact is shown only to a reader the source allows NOW
\* (ticket 13; Lean build_time_label_unsound).
LabelsCheckedAtRead == ~labelLeak
\* Uploaded session transcripts carry nobody else's protected results --
\* NOT guaranteed: accepted limit, ticket 12 section 4.
NoCorpusLeak == ~corpusLeak
===============================================================================
