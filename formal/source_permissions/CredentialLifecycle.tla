--------------------------- MODULE CredentialLifecycle ---------------------------
(***************************************************************************)
(* Review model for PR #3150: the per-person delegated Google credential.  *)
(*                                                                         *)
(* One person, one connection key. Each Connect yields a fresh Google      *)
(* grant (a new refresh token). Requests read the row, then either use the *)
(* access token against BigQuery or refresh it at Google; both paths can   *)
(* end in a compare-and-set on the generation they read.                   *)
(*                                                                         *)
(* Action -> code (post-fix; files under src/ unless noted)                  *)
(*   Connect      app/api/source_credentials.py store_source_credential ->   *)
(*                repositories/source_user_credentials_pg.py upsert: a       *)
(*                generation from source_user_credentials_generation_seq     *)
(*                on INSERT and on CONFLICT (migration 0202).                *)
(*   Disconnect   app/api/source_credentials.py                              *)
(*                disconnect_source_credential: get, delete, then revoke     *)
(*                at Google, best effort (may fail).                         *)
(*   Read(r)      source_access/credentials.py get_valid_access_token:       *)
(*                row, status, the per-process cooldown keyed (key, gen);    *)
(*                a token is handed out only with handout_lifetime_s left.   *)
(*   UseToken(r)  source_access/bigquery.py run_user_query_to_arrow; a 401   *)
(*                that survives renewal -> map_user_bigquery_error ->        *)
(*                credentials.invalidate_access_token: expires_at = now      *)
(*                WHERE generation = g AND status = 'active'.                *)
(*   Refresh(r)   credentials._refresh (also reached from the client's       *)
(*                refresh_handler via refreshed_access_token): google        *)
(*                refresh; invalid_grant -> cooldown + mark_expired WHERE    *)
(*                generation = g; success -> update_tokens WHERE             *)
(*                status = 'active' AND generation = g.                      *)
(*                                                                           *)
(*   Lapse(r)     the access token a request holds runs out while the        *)
(*                query is still running; the client's refresh_handler       *)
(*                (bigquery.py _renewing_credentials) renews it and          *)
(*                google-auth retries the same call.                         *)
(*                                                                           *)
(* GenResets = TRUE is the pre-fix code (server default 1, DELETE + INSERT). *)
(* GenResets = FALSE is the code: a sequence-backed generation.              *)
(* ExpireOn401 = TRUE is the pre-fix code (any 401 marked the row expired).  *)
(* ExpireOn401 = FALSE is the code: a 401 only forces the next refresh;      *)
(* only invalid_grant from Google's token endpoint expires the row.          *)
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
