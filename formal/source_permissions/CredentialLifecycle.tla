--------------------------- MODULE CredentialLifecycle ---------------------------
(***************************************************************************)
(* Review model for PR #3150: the per-person delegated Google credential.  *)
(*                                                                         *)
(* One person, one connection key. Each Connect yields a fresh Google      *)
(* grant (a new refresh token). Requests read the row, then either use the *)
(* access token against BigQuery or refresh it at Google; both paths can   *)
(* end in a compare-and-set on the generation they read.                   *)
(*                                                                         *)
(* Action -> code (PR head fb44cc017)                                      *)
(*   Connect      app/api/source_credentials.py store_source_credential -> *)
(*                SourceUserCredentialsPgRepository.upsert: INSERT ... ON  *)
(*                CONFLICT DO UPDATE generation = generation + 1; a fresh  *)
(*                INSERT takes server_default generation = 1 (0184).       *)
(*   Disconnect   disconnect_source_credential: get, DELETE row, then      *)
(*                revoke at Google, best effort (may fail).                *)
(*   Read(r)      credentials.get_valid_access_token: row, status, the     *)
(*                per-process cooldown keyed (key, generation).            *)
(*   UseToken(r)  bigquery.run_user_query_to_arrow; a 401 ->               *)
(*                reject_credential: cooldown(gen) + mark_expired WHERE    *)
(*                generation = g.                                          *)
(*   Refresh(r)   credentials._refresh: google refresh; invalid_grant ->   *)
(*                cooldown + mark_expired WHERE generation = g; success -> *)
(*                update_tokens WHERE status='active' AND generation = g.  *)
(*                                                                         *)
(*   Lapse(r)     the access token a request holds runs out while the     *)
(*                query is still running (handed out with 60 s to spare,   *)
(*                reads may run 600 s); BigQuery answers 401 and           *)
(*                google-auth raises RefreshError (bigquery.py builds       *)
(*                Credentials(token) without refresh fields).              *)
(*                                                                         *)
(* GenResets = TRUE is the code. GenResets = FALSE is the fix: a           *)
(* generation that never repeats for (connection, user) (a sequence, or a  *)
(* per-connect credential id compared instead of the integer).             *)
(* ExpireOn401 = TRUE is the code (any 401 marks the row expired).         *)
(* ExpireOn401 = FALSE is the fix: a 401 only forces the next refresh;     *)
(* only invalid_grant from Google's token endpoint expires the row.        *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Grants, Reqs, NoGrant, GenResets, RevokeMayFail, ExpireOn401, MaxGen

ASSUME /\ NoGrant \notin Grants
       /\ GenResets \in BOOLEAN /\ RevokeMayFail \in BOOLEAN /\ ExpireOn401 \in BOOLEAN
       /\ MaxGen \in Nat

VARIABLES row, lastGen, unused, revoked, req, cooldown,
          wrongExpire, staleOverwrite, wrongRefusal, healthyExpired

vars == <<row, lastGen, unused, revoked, req, cooldown,
          wrongExpire, staleOverwrite, wrongRefusal, healthyExpired>>

Absent == [present |-> FALSE, gen |-> 0, status |-> "none", grant |-> NoGrant, tok |-> NoGrant]

Init ==
  /\ row = Absent
  /\ lastGen = 0
  /\ unused = Grants
  /\ revoked = {}
  /\ req = [r \in Reqs |-> [pc |-> "idle", gen |-> 0, grant |-> NoGrant, lapsed |-> FALSE]]
  /\ cooldown = {}
  /\ wrongExpire = FALSE /\ staleOverwrite = FALSE /\ wrongRefusal = FALSE
  /\ healthyExpired = FALSE

NextGen == IF row.present THEN row.gen + 1
           ELSE IF GenResets THEN 1 ELSE lastGen + 1

Connect ==
  \E y \in unused :
    /\ NextGen <= MaxGen
    /\ row' = [present |-> TRUE, gen |-> NextGen, status |-> "active", grant |-> y, tok |-> y]
    /\ lastGen' = NextGen
    /\ unused' = unused \ {y}
    /\ UNCHANGED <<revoked, req, cooldown, wrongExpire, staleOverwrite, wrongRefusal, healthyExpired>>

Disconnect ==
  /\ row.present
  /\ row' = Absent
  /\ \/ revoked' = revoked \cup {row.grant}
     \/ RevokeMayFail /\ revoked' = revoked
  /\ UNCHANGED <<lastGen, unused, req, cooldown, wrongExpire, staleOverwrite, wrongRefusal, healthyExpired>>

Read(r) ==
  /\ req[r].pc = "idle"
  /\ row.present /\ row.status = "active"
  /\ IF \E c \in cooldown : c[1] = row.gen
       THEN /\ wrongRefusal' = (wrongRefusal \/ \E c \in cooldown : c[1] = row.gen /\ c[2] # row.grant)
            /\ UNCHANGED req
       ELSE /\ req' = [req EXCEPT ![r] = [pc |-> "holding", gen |-> row.gen, grant |-> row.tok, lapsed |-> FALSE]]
            /\ UNCHANGED wrongRefusal
  /\ UNCHANGED <<row, lastGen, unused, revoked, cooldown, wrongExpire, staleOverwrite, healthyExpired>>

MarkExpired(r) ==
  /\ cooldown' = cooldown \cup {<<req[r].gen, req[r].grant>>}
  /\ IF row.present /\ row.gen = req[r].gen
       THEN /\ row' = [row EXCEPT !.status = "expired"]
            /\ wrongExpire' = (wrongExpire \/ row.grant # req[r].grant)
            /\ healthyExpired' = (healthyExpired \/ row.grant \notin revoked)
       ELSE UNCHANGED <<row, wrongExpire, healthyExpired>>

Lapse(r) ==
  /\ req[r].pc = "holding" /\ ~req[r].lapsed
  /\ req' = [req EXCEPT ![r].lapsed = TRUE]
  /\ UNCHANGED <<row, lastGen, unused, revoked, cooldown, wrongExpire, staleOverwrite, wrongRefusal, healthyExpired>>

UseToken(r) ==
  /\ req[r].pc = "holding"
  /\ req' = [req EXCEPT ![r].pc = "idle"]
  /\ IF req[r].grant \in revoked \/ req[r].lapsed
       THEN IF ExpireOn401 THEN MarkExpired(r)
            ELSE UNCHANGED <<row, cooldown, wrongExpire, healthyExpired>>
       ELSE UNCHANGED <<row, cooldown, wrongExpire, healthyExpired>>
  /\ UNCHANGED <<lastGen, unused, revoked, staleOverwrite, wrongRefusal>>

Refresh(r) ==
  /\ req[r].pc = "holding"
  /\ req' = [req EXCEPT ![r].pc = "idle"]
  /\ IF req[r].grant \in revoked
       THEN /\ MarkExpired(r)
            /\ UNCHANGED staleOverwrite
       ELSE IF row.present /\ row.status = "active" /\ row.gen = req[r].gen
              THEN /\ row' = [row EXCEPT !.tok = req[r].grant]
                   /\ staleOverwrite' = (staleOverwrite \/ row.grant # req[r].grant)
                   /\ UNCHANGED <<cooldown, wrongExpire, healthyExpired>>
              ELSE UNCHANGED <<row, cooldown, wrongExpire, staleOverwrite, healthyExpired>>
  /\ UNCHANGED <<lastGen, unused, revoked, wrongRefusal>>

CooldownLapses ==
  \E c \in cooldown :
    /\ cooldown' = cooldown \ {c}
    /\ UNCHANGED <<row, lastGen, unused, revoked, req, wrongExpire, staleOverwrite, wrongRefusal, healthyExpired>>

Next ==
  \/ Connect \/ Disconnect \/ CooldownLapses
  \/ \E r \in Reqs : Read(r) \/ Lapse(r) \/ UseToken(r) \/ Refresh(r)

Spec == Init /\ [][Next]_vars

TypeOK ==
  /\ row.status \in {"none", "active", "expired"}
  /\ revoked \subseteq Grants /\ unused \subseteq Grants

\* A credential stored by a later Connect is never marked expired by a
\* request that read an earlier one.
ReconnectSurvives == ~wrongExpire
\* The stored access token always comes from the grant connected last.
NoStaleToken == ~staleOverwrite
\* A fresh credential is never refused because of an older one's cooldown.
NoInheritedCooldown == ~wrongRefusal
\* A credential whose Google grant is still valid is never marked expired
\* (marking it forces the person through the consent flow again).
HealthyNeverExpired == ~healthyExpired
===============================================================================
