------------------------------ MODULE SourceAccess ------------------------------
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

TypeOK ==
  /\ pc \in [Users -> {"idle", "armed", "done"}]
  /\ slot \in [Users -> Users \cup {NoUser}]
  /\ allowed \in [Users -> BOOLEAN] /\ mirror \in [Users -> BOOLEAN]
  /\ age \in 0..(Limit + 1) /\ since \in [Users -> 0..(Limit + 1)]

NoCrossUser == ~crossUser
BoundedStaleness == ~staleServe
NoServiceFallback == ~fallback
LabelsCheckedAtRead == ~labelLeak
NoCorpusLeak == ~corpusLeak
===============================================================================
