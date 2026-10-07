--------------------------- MODULE ArtifactSharing ---------------------------
(***************************************************************************)
(* Who an artifact's live data reaches, and who may change that, under     *)
(* concurrency: sharing PUTs by two owners, an admin ownership transfer,   *)
(* reach-changing settings writes, a reader holding a data token, the      *)
(* post-commit "you were given access" notification, and an admin          *)
(* narrowing the backing account's artifact audience.                      *)
(*                                                                         *)
(* One artifact. Direct grantees Users = {R, C, M, B}; groups G1, G2, and *)
(* G3, which owner A is NOT a member of (only an admin can add it);        *)
(* `pub` stands for every "reaches everyone" setting (visibility=public,   *)
(* or instance + instance_audience=everyone). The backing service account  *)
(* covers `aud` (targets: users, groups, "EVERYONE"). Owner A at start.    *)
(*                                                                         *)
(* Code this models:                                                        *)
(*   app/api/sharing.py put_share_state (artifact branch)  pA, pB, pD(adm) *)
(*     _require_owned (pre-lock, early answer)       -> PutAuth(p)          *)
(*       the Share dialog sends the FULL `users` list it loaded: the        *)
(*       payload is fixed here, from the state the client saw               *)
(*     _locked_validate_and_write_shares /                                   *)
(*       _artifact_reach_lock (pg_advisory_xact_lock) -> Acquire(p)         *)
(*     _validate_and_write_artifact_shares: repo.get re-read, owner         *)
(*       re-check, _resolve_share_users (drops the CURRENT owner),          *)
(*       current_share_group_ids read-modify-write for a levels-only PUT,   *)
(*       _guard_artifact_audience (widening-only rule)  -> PutCheck(p)      *)
(*     one engine.begin(): set_shares + _apply_artifact_levels +            *)
(*       replace_user_grants + bump_share_generation; then the lock's own   *)
(*       transaction ends                              -> Commit(p)         *)
(*     _after_share_commit -> BackgroundTasks ->                             *)
(*       src/artifacts/share_notify.py _notify_one:                         *)
(*       artifacts_repo().user_level re-check          -> Recheck(p)        *)
(*       _send_email / _send_chat                      -> Send(p)           *)
(*   app/api/artifacts_admin.py transfer_ownership           proc x        *)
(*     require_admin                                  -> XStart             *)
(*     repo.reach_lock                                -> Acquire(x)         *)
(*     repo.get re-read + audience_covers for the new owner -> XCheck       *)
(*     update_settings_in(owner) + remove_user_grant(new owner) +           *)
(*       bump_share_generation, one transaction        -> Commit(x)         *)
(*   src/artifacts/service.py                                               *)
(*     set_visibility("public")  (route: _require_owner)     proc sA       *)
(*       (update_settings(instance_audience=...) takes the same path with   *)
(*       _require_manage; `pub` covers both)                                *)
(*     set_data_settings(data_mode="shared") (route: _require_manage;       *)
(*       M holds a direct Editor/"manage" grant)             proc sM       *)
(*       require_artifact_level dep (pre-lock)         -> SAuth(p)          *)
(*       repo.reach_lock                               -> Acquire(p)        *)
(*       _require re-read, _reauthorize against it (ReauthUnderLock),       *)
(*       _require_reach_covered / _require_audience_covers -> SCheck(p)     *)
(*       _write_settings(bump=changed) /                                    *)
(*       repo.set_data_settings (always bumps)          -> Commit(p)        *)
(*   app/artifacts/reader_auth.py                              proc rd     *)
(*     mint_data_token (gen = share_generation of the row the reader       *)
(*       context was built from)                        -> Mint             *)
(*     verify_data_token: gen equality, reader_level, require_audience     *)
(*                                                      -> Verify           *)
(*     the data route then serves under the row verify read -> Serve       *)
(*   users_repo artifact_audience edit (admin, no artifact lock) proc nar  *)
(*   app/api/access.py create_grant, resource_type=artifact  proc ag       *)
(*   user_group_members remove_member (Admin group, no artifact lock) rv   *)
(*     -> RevokeAdmin: the admin (pD, x) stops being an Admin; the PUT's    *)
(*     `admin = is_user_admin(...)` and transfer_ownership's require_admin  *)
(*     are re-read under the reach lock (PutCheck, XCheck)                  *)
(*     refused (422 use_artifact_sharing) since PR #2969 decision 3; it    *)
(*     used to write a grant with no reach lock, no audience check and no  *)
(*     bump. Modelled as an attempt that changes nothing.                  *)
(*   Owner A may remove G3 (rmG3) though it is outside A's shareable set,  *)
(*   but not add it (addG3): PR #2969 decision 2, the `also_manage` path   *)
(*   of _validate_and_write_artifact_shares. RemovalNeverRefused checks    *)
(*   that a write by the current owner that only narrows is never refused. *)
(*                                                                         *)
(* Each Python step between DB round trips is one TLA+ step. A lock step   *)
(* and the transaction it guards commit before the lock's own transaction *)
(* ends, so Commit also releases the lock.                                  *)
(*                                                                         *)
(* Pre-fix counterexample (NoUnauthorisedWrite, cfg __no_reauth; repro:     *)
(* tests/db_pg/test_artifacts_reach_races_pg.py):                          *)
(*   1. A opens PUT /visibility; require_artifact_level: A is owner         *)
(*   2. admin transfers the artifact to B (lock, check, commit)            *)
(*   3. A's set_visibility takes the lock, re-reads the row, re-checks     *)
(*      only the audience -- never who is asking -- and makes B's artifact *)
(*      public. Same with M's data-settings write after the owner's PUT    *)
(*      revoked M's Editor grant.                                          *)
(* Fixed: the three reach writes re-derive the caller's level from the row *)
(* re-read under the lock (ArtifactsService._reauthorize), as the sharing  *)
(* PUT already did.                                                         *)
(*                                                                         *)
(* Accepted limits, each pinned by an EXPECT cfg: the notification's       *)
(* re-check-then-send window (__notify_toctou), one in-flight data request *)
(* after a revoke (__in_flight), last-writer-wins on the desired-state PUT *)
(* (__client_view), narrowing an account's audience (__narrow_audience).  *)
(* __admin_grant now checks clean: the path is closed. Losing Admin         *)
(* membership mid-request (RevokeAdmin, in ArtifactSharing.cfg and         *)
(* __shared_admin) checks clean: the PUT and the transfer re-read Admin    *)
(* under the reach lock, and the service's _reauthorize does the same for  *)
(* the settings writes (tests/db_pg/test_artifacts_reach_races_pg.py      *)
(* test_revoked_admin_...). Authority is judged at that re-check under    *)
(* the lock -- the write's linearisation point; a revoke that commits    *)
(* after it orders after the write. Not modelled: other group-membership *)
(* changes (identity layer; every data call re-derives the reader's      *)
(* level).                                                                 *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS
  Procs,            \* subset of {"pA","pB","x","sA","sM","rd","nar","ag","rv"}
  OpsA, OpsB, OpsD, \* sharing ops pA (owner A), pB (B), pD (an admin) may carry
  InitAud,          \* what the backing account covers at start
  InitMode,         \* data_mode at start: "none" | "shared"
  ReauthUnderLock,  \* settings writes re-authorise under the lock (the fix)
  UsersAsIntent     \* NoLostUpdate compares against the users each PUT
                    \* meant to add/remove, not the list it actually sent

Users  == {"R", "C", "M", "B"}
Levels == {"none", "read", "manage"}
Rank(l) == CASE l = "none" -> 0 [] l = "read" -> 1 [] l = "manage" -> 2
UserOps  == {"addR", "addC", "rmR", "rmM"}
GroupOps == {"addG2", "setG1", "addG3", "rmG3"}
\* A write that only takes access away: no group, person or level added.
\* (A users PUT built from a stale list can re-add someone — not a removal.)
Narrows(n, s) == n.groups \subseteq s.groups /\ \A u \in Users : Rank(n.ug[u]) <= Rank(s.ug[u])
Target(o) == CASE o = "addR" -> "R" [] o = "addC" -> "C" [] o = "rmR" -> "R" [] o = "rmM" -> "M"
Lvl(o)    == IF o \in {"addR", "addC"} THEN "read" ELSE "none"
Actor(p)  == CASE p = "pA" -> "A" [] p = "pB" -> "B" [] p = "pD" -> "admin"
Ops(p)    == CASE p = "pA" -> OpsA [] p = "pB" -> OpsB [] p = "pD" -> OpsD
PutProcs  == {"pA", "pB", "pD"}

VARIABLES
  st,        \* committed artifact state [owner, ug, groups, pub, mode]
  aud,       \* the backing account's artifact_audience
  gen,       \* artifacts.share_generation
  commits,   \* ghost: committed reach changes so far
  shadow,    \* ghost: the same commits applied serially, in commit order
  lock,      \* holder of the artifact-reach advisory lock
  pc, op,    \* per process
  sent,      \* users map a PUT sent (fixed at Auth)
  plan,      \* state computed under the lock, written at Commit
  tok, tokC, \* reader's token generation / commits when minted
  snap,      \* the row verify read (what the data route serves under)
  badWrite, badNotify, staleServe,
  refusedRemoval, \* ghost: the current owner's removal was refused
  adm        \* the admin (pD, x) is still a member of the Admin group

vars == <<st, aud, gen, commits, shadow, lock, pc, op, sent, plan, tok, tokC,
          snap, badWrite, badNotify, staleServe, refusedRemoval, adm>>

Owns(p, s) == (Actor(p) = "admin" /\ adm) \/ s.owner = Actor(p)
\* PR #2969 decision 2: only an admin may ADD G3 (A is not a member); anyone
\* who owns the artifact may keep or remove it.
ShareOK(p, o, s) == ~(o = "addG3" /\ ~(Actor(p) = "admin" /\ adm) /\ "G3" \notin s.groups)

Reach(s) == {s.owner} \cup {u \in Users : s.ug[u] # "none"} \cup s.groups
            \cup (IF s.pub THEN {"EVERYONE"} ELSE {})
Cov(a, t) == t \in a \/ "EVERYONE" \in a
Covers(a, s) == s.mode # "shared" \/ \A t \in Reach(s) : Cov(a, t)
CanRead(s) == s.ug["R"] # "none" \/ s.pub

S0 == [owner |-> "A",
       ug |-> [u \in Users |-> IF u = "M" THEN "manage" ELSE "none"],
       groups |-> {"G1"}, pub |-> FALSE, mode |-> InitMode]

Init ==
  /\ st = S0 /\ shadow = S0
  /\ aud = InitAud /\ gen = 0 /\ commits = 0 /\ lock = "none"
  /\ pc = [p \in Procs |-> "start"]
  /\ op = [p \in Procs |-> "none"]
  /\ sent = [p \in Procs |-> S0.ug]
  /\ plan = [p \in Procs |-> S0]
  /\ tok = 0 /\ tokC = 0 /\ snap = S0
  /\ badWrite = FALSE /\ badNotify = FALSE /\ staleServe = FALSE
  /\ refusedRemoval = FALSE
  /\ adm = TRUE

Go(p, from, to) == pc[p] = from /\ pc' = [pc EXCEPT ![p] = to]

(* ---- serial semantics of each op, for the NoLostUpdate shadow ---------- *)
\* What the server computes from state s (under the lock): a users PUT
\* writes the list it SENT, minus the current owner.
Apply(p, o, s) ==
  CASE o \in UserOps ->
         [s EXCEPT !.ug = [u \in Users |-> IF u = s.owner THEN "none" ELSE sent[p][u]]]
    [] o = "addG2" -> [s EXCEPT !.groups = @ \cup {"G2"}]
    [] o = "setG1" -> [s EXCEPT !.groups = {"G1"}]
    [] o = "addG3" -> [s EXCEPT !.groups = @ \cup {"G3"}]
    [] o = "rmG3"  -> [s EXCEPT !.groups = @ \ {"G3"}]
    [] o = "xfer"  -> [s EXCEPT !.owner = "B", !.ug["B"] = "none"]
    [] o = "public" -> [s EXCEPT !.pub = TRUE]
    [] o = "shared" -> [s EXCEPT !.mode = "shared"]

\* The shadow's serial semantics: the same, except that with UsersAsIntent a
\* users PUT means only the one change its author made in the dialog.
Serial(p, o, s) ==
  IF UsersAsIntent /\ o \in UserOps
    THEN [s EXCEPT !.ug[Target(o)] = IF Target(o) = s.owner THEN "none" ELSE Lvl(o)]
    ELSE Apply(p, o, s)

\* Who may make op[p]'s write against state s (with the current `adm`).
Authorised(p, s) ==
  CASE p \in PutProcs -> Owns(p, s)
    [] p = "x"  -> adm                        \* still an Admin
    [] p = "sA" -> s.owner = "A"
    [] p = "sM" -> s.ug["M"] = "manage"


(* ---- sharing PUT (pA, pB) ---------------------------------------------- *)
PutAuth(p) ==
  /\ p \in PutProcs /\ pc[p] = "start"
  /\ \E o \in Ops(p) :
       /\ op' = [op EXCEPT ![p] = o]
       /\ sent' = [sent EXCEPT ![p] = IF o \in UserOps
                                      THEN [st.ug EXCEPT ![Target(o)] = Lvl(o)]
                                      ELSE st.ug]
  /\ pc' = [pc EXCEPT ![p] = IF Owns(p, st) THEN "lock" ELSE "done"]
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, plan, tok, tokC, snap,
                 badWrite, badNotify, staleServe, refusedRemoval>>

Acquire(p) ==
  /\ Go(p, "lock", "check") /\ lock = "none" /\ lock' = p
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

Refuse(p) ==
  /\ pc' = [pc EXCEPT ![p] = "done"] /\ lock' = "none"
  /\ UNCHANGED plan

PutCheck(p) ==
  /\ p \in PutProcs /\ pc[p] = "check"
  /\ LET o == op[p]
         new == Apply(p, o, st)
         widened == {u \in Users : Rank(new.ug[u]) > Rank(st.ug[u])}
         okAud == IF o \in UserOps
                    THEN st.mode # "shared" \/ \A u \in widened : Cov(aud, u)
                    ELSE IF new.groups \subseteq st.groups THEN TRUE
                         ELSE Covers(aud, new)
     IN IF Owns(p, st) /\ okAud /\ ShareOK(p, o, st)
          THEN /\ plan' = [plan EXCEPT ![p] = new]
               /\ pc' = [pc EXCEPT ![p] = "commit"] /\ UNCHANGED lock
               /\ badWrite' = (badWrite \/ ~Authorised(p, st))
               /\ UNCHANGED refusedRemoval
          ELSE /\ Refuse(p)
               /\ refusedRemoval' = (refusedRemoval \/ (Owns(p, st) /\ Narrows(new, st)))
               /\ UNCHANGED badWrite
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, op, sent, tok, tokC, snap,
                 badNotify, staleServe>>

\* Write the touched fields onto the CURRENT row (what the SQL does), bump
\* the generation in the same transaction, release the lock.
Written(p, s) ==
  LET n == plan[p] IN
  CASE op[p] \in UserOps -> [s EXCEPT !.ug = n.ug]
    [] op[p] \in GroupOps -> [s EXCEPT !.groups = n.groups]
    [] op[p] = "xfer"   -> [s EXCEPT !.owner = n.owner, !.ug["B"] = "none"]
    [] op[p] = "public" -> [s EXCEPT !.pub = TRUE]
    [] op[p] = "shared" -> [s EXCEPT !.mode = "shared"]

Bumps(p) == op[p] # "public" \/ ~st.pub   \* set_visibility bumps only on change

Commit(p) ==
  /\ pc[p] = "commit"
  /\ st' = Written(p, st)
  /\ shadow' = Serial(p, op[p], shadow)
  /\ gen' = IF Bumps(p) THEN gen + 1 ELSE gen
  /\ commits' = IF Bumps(p) THEN commits + 1 ELSE commits
  /\ lock' = "none"
  /\ pc' = [pc EXCEPT ![p] = IF op[p] \in {"addR", "addC"} /\ st.ug[Target(op[p])] = "none"
                                   /\ Target(op[p]) # st.owner
                              THEN "recheck" ELSE "done"]
  /\ UNCHANGED <<adm, aud, op, sent, plan, tok, tokC, snap, badWrite, badNotify, staleServe, refusedRemoval>>

\* share_notify._notify_one: re-read the grant, then send (two round trips)
Recheck(p) ==
  /\ pc[p] = "recheck"
  /\ pc' = [pc EXCEPT ![p] = IF st.ug[Target(op[p])] = Lvl(op[p]) THEN "send" ELSE "done"]
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

Send(p) ==
  /\ Go(p, "send", "done")
  /\ badNotify' = (badNotify \/ st.ug[Target(op[p])] = "none")
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, staleServe, refusedRemoval>>

(* ---- admin transfer A -> B (x) ---------------------------------------- *)
XStart ==
  /\ "x" \in Procs /\ pc["x"] = "start" /\ op' = [op EXCEPT !["x"] = "xfer"]
  /\ pc' = [pc EXCEPT !["x"] = IF adm THEN "lock" ELSE "done"]
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

XCheck ==
  /\ "x" \in Procs /\ pc["x"] = "check"
  /\ LET new == Apply("x", "xfer", st) IN
       IF adm /\ Covers(aud, new)
         THEN /\ plan' = [plan EXCEPT !["x"] = new]
              /\ pc' = [pc EXCEPT !["x"] = "commit"] /\ UNCHANGED lock
              /\ badWrite' = (badWrite \/ ~Authorised("x", st))
         ELSE Refuse("x") /\ UNCHANGED badWrite
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, op, sent, tok, tokC, snap,
                 badNotify, staleServe, refusedRemoval>>

(* ---- reach-changing settings writes (sA: visibility, sM: data mode) ---- *)
SOp(p) == IF p = "sA" THEN "public" ELSE "shared"

SAuth(p) ==
  /\ p \in {"sA", "sM"} /\ pc[p] = "start"
  /\ op' = [op EXCEPT ![p] = SOp(p)]
  /\ pc' = [pc EXCEPT ![p] = IF Authorised(p, st) THEN "lock" ELSE "done"]
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

SCheck(p) ==
  /\ p \in {"sA", "sM"} /\ pc[p] = "check"
  /\ LET new == Apply(p, op[p], st) IN
       IF (~ReauthUnderLock \/ Authorised(p, st)) /\ Covers(aud, new)
         THEN /\ plan' = [plan EXCEPT ![p] = new]
              /\ pc' = [pc EXCEPT ![p] = "commit"] /\ UNCHANGED lock
              /\ badWrite' = (badWrite \/ ~Authorised(p, st))
         ELSE Refuse(p) /\ UNCHANGED badWrite
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, op, sent, tok, tokC, snap,
                 badNotify, staleServe, refusedRemoval>>

(* ---- reader R with a data token (rd) ---------------------------------- *)
Mint ==
  /\ "rd" \in Procs /\ Go("rd", "start", "use")
  /\ CanRead(st) /\ st.mode # "none"
  /\ tok' = gen /\ tokC' = commits
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, snap,
                 badWrite, badNotify, staleServe, refusedRemoval>>

\* a reader who cannot open it (or no live data) never gets a token
NoToken ==
  /\ "rd" \in Procs /\ Go("rd", "start", "done")
  /\ ~(CanRead(st) /\ st.mode # "none")
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

Verify ==
  /\ "rd" \in Procs /\ pc["rd"] = "use"
  /\ pc' = [pc EXCEPT !["rd"] = IF tok = gen /\ CanRead(st) /\ Covers(aud, st)
                                THEN "serve" ELSE "done"]
  /\ snap' = st
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 badWrite, badNotify, staleServe, refusedRemoval>>

Serve ==
  /\ "rd" \in Procs /\ Go("rd", "serve", "done")
  /\ staleServe' = (staleServe \/ snap # st)
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, refusedRemoval>>

(* ---- admin actions outside the artifact lock -------------------------- *)
NarrowAud ==
  /\ "nar" \in Procs /\ Go("nar", "start", "done")
  /\ aud' = aud \ {"R", "G1"}
  /\ UNCHANGED <<adm, st, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

\* POST /api/admin/grants with resource_type=artifact: refused (422
\* use_artifact_sharing, PR #2969 decision 3) — it writes nothing. It used
\* to add a group with no lock, audience check or bump (the accepted
\* AudienceHolds / TokenFresh violation __admin_grant pinned before).
AdminGrant ==
  /\ "ag" \in Procs /\ Go("ag", "start", "done")
  /\ UNCHANGED <<adm, st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

\* The admin loses Admin membership: a user_group_members write that takes
\* no artifact lock, so it can land at any point of an admin's request.
RevokeAdmin ==
  /\ "rv" \in Procs /\ Go("rv", "start", "done")
  /\ adm' = FALSE
  /\ UNCHANGED <<st, aud, gen, commits, shadow, lock, op, sent, plan, tok, tokC,
                 snap, badWrite, badNotify, staleServe, refusedRemoval>>

Next ==
  \/ \E p \in Procs :
       \/ PutAuth(p) \/ PutCheck(p) \/ SAuth(p) \/ SCheck(p)
       \/ (p \in PutProcs \cup {"x", "sA", "sM"} /\ Acquire(p))
       \/ Commit(p) \/ Recheck(p) \/ Send(p)
  \/ XStart \/ XCheck \/ Mint \/ NoToken \/ Verify \/ Serve \/ NarrowAud \/ AdminGrant
  \/ RevokeAdmin
  \/ (\A p \in Procs : pc[p] = "done") /\ UNCHANGED vars

Spec == Init /\ [][Next]_vars

(* ---- invariants ------------------------------------------------------- *)
TypeOK ==
  /\ st.owner \in {"A", "B"} /\ st.ug \in [Users -> Levels]
  /\ lock \in Procs \cup {"none"} /\ adm \in BOOLEAN

\* (1) every committed write was made by someone who held the authority
\*     for it when it was re-checked under the reach lock (the row cannot
\*     change until the commit; Admin membership can, and a revoke landing
\*     after the re-check orders after the write)
NoUnauthorisedWrite == ~badWrite

\* (2) a token minted before any committed reach change is rejected
TokenFresh == ("rd" \in Procs /\ pc["rd"] = "use" /\ tok = gen) => tokC = commits

\* (3) nobody is told about a grant they no longer hold when told
NotifyHolds == ~badNotify

\* (4) the live-data audience rule holds in every committed state
AudienceHolds == Covers(aud, st)

\* (5) concurrent writes serialise: the row equals the commits applied in order
NoLostUpdate == st = shadow

\* the data route serves under the row it just validated
ServeFresh == ~staleServe

\* (6) the current owner taking access away is never refused — not by the
\*     audience rule, not for a group outside the owner's own (PR #2969)
RemovalNeverRefused == ~refusedRemoval
=============================================================================
