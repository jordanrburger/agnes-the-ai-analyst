------------------------- MODULE ChatPdfConversion -------------------------
(***************************************************************************)
(* The Office-to-PDF fallback of PR #3691: one chat_upload_conversions row *)
(* per upload, the chat-upload-pdf-convert job that fills it, the lazy     *)
(* lost-job reaper, the per-user pending cap and upload supersede.         *)
(*                                                                         *)
(* Code this models (PR head a2f5ccc53):                                   *)
(*   app/chat/pdf_conversion.py                                            *)
(*     UploadConversions._resolve -> ResBegin / ResRead / ResEnterReady /   *)
(*                                   ResEnterUnavailable / ResRecCheck /    *)
(*                                   ResRecCas / ResTryStart / ResEnqueue   *)
(*                                   (one chat turn, r)                     *)
(*     reconcile_row (from conversion_statuses = GET /api/chat/uploads,    *)
(*       polled by the badge)     -> ReapCheck / ReapCas                    *)
(*   src/repositories/chat_upload_conversions_pg.py                        *)
(*     enter_pending    -> ResEnterReady / ResEnterUnavailable: advisory   *)
(*                         xact lock, count pending, UPDATE .. WHERE       *)
(*                         status = :expected                              *)
(*     try_start        -> ResTryStart: advisory xact lock, count pending, *)
(*                         INSERT .. ON CONFLICT DO NOTHING RETURNING;     *)
(*                         an existing row counts only when pending        *)
(*     finish / fail_if_pending -> CasFail / HFinish: WHERE status='pending'*)
(*     delete           -> SupRow                                          *)
(*   app/worker/kinds_chat_pdf_convert.py run_chat_upload_pdf_convert       *)
(*     -> HCheck / HConvert / HRecheck / HInstallOpen / HInstallReplace /  *)
(*        HFinish / HDone                                                  *)
(*     _install_derived: per-attempt .part name, O_EXCL create, copy,      *)
(*        replace -> HInstallOpen and HInstallReplace; the copy between    *)
(*        them is where a second handler can interleave, on its own file   *)
(*   src/repositories/jobs_pg.py + app/worker/runtime.py                   *)
(*     enqueue (dedup on queued|running only), claim_next (queued, or      *)
(*     running with an expired lease and attempts left), complete fenced  *)
(*     by lease token, reap_exhausted, heartbeat loss leaves the handler   *)
(*     running -> Claim / Expire / ReapExhausted / Crash / HDone           *)
(*   app/api/chat_uploads.py chat_upload supersede                         *)
(*     -> SupStorage (remove_upload_storage, rmtree of the upload dir)     *)
(*        then SupRow (conversion row delete)                              *)
(*                                                                         *)
(* Abstractions:                                                           *)
(*   - One user. Time is abstract: fresh[u] = "updated_at within the 2 min *)
(*     grace"; Tick(u) ends the grace.                                     *)
(*   - check_source refusals are not modelled (an atomic start+finish into *)
(*     a terminal state, same shape as the soffice-missing branch, which   *)
(*     IS modelled as "unavailable").                                      *)
(*   - The PDF file is a ghost per upload: absent / complete / partial.  *)
(*     Each attempt copies into its own partial file, so the published    *)
(*     file is only ever a finished one.                                  *)
(*   - reconcile_pending before try_start / enter_pending is the lazy     *)
(*     reaper below, run at its own pace rather than inline.              *)
(*   - Size/mtime in the idempotency key never change (uploads immutable). *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Uploads, Handlers, Resolvers, MaxPending, MaxAttempts, MaxCrashes,
          AllowSofficeInstall, AllowEnqueueFailure, AllowLeaseLoss

NoH == "noH"

VARIABLES
  row,        \* chat_upload_conversions.status ("none" = no row)
  fresh,      \* updated_at within RECONCILE_GRACE
  job,        \* status of the live-or-last job for this upload's key
  attempts,   \* jobs.attempts of that job
  leaseLive,  \* jobs.lease_expires_at > now
  holder,     \* handler holding the current lease token (complete() fence)
  pdf,        \* <name>.pdf beside the upload: "absent" | "complete" | "partial"
  stored,     \* upload storage (directory) exists
  supStage,   \* 0 live, 1 storage removed, 2 conversion row deleted
  soffice,    \* shutil.which("soffice") is not None
  hpc, hup,   \* handler program counter / upload
  rpc, rup, rsnap, \* resolver program counter / upload / job-live snapshot
  epc, eup, esnap, \* reaper (GET /api/chat/uploads) pc / upload / snapshot
  crashes,
  lied,       \* ghost: a turn told the agent "being converted" while the row was terminal
  everFailed  \* ghost: the row was "failed" at some point

vars == <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
          soffice, hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied, everFailed>>

Live(u) == job[u] \in {"queued", "running"}
Pending == {u \in Uploads : row[u] = "pending"}
CasFail(u) == row' = [row EXCEPT ![u] = IF @ = "pending" THEN "failed" ELSE @]

TypeOK ==
  /\ row \in [Uploads -> {"none", "pending", "ready", "failed", "unavailable"}]
  /\ job \in [Uploads -> {"none", "queued", "running", "done", "failed"}]
  /\ pdf \in [Uploads -> {"absent", "complete", "partial"}]
  /\ hpc \in [Handlers -> {"idle", "check", "convert", "recheck", "open", "replace", "finish", "done"}]
  /\ rpc \in [Resolvers -> {"idle", "read", "enter_ready", "enter_unavailable", "rec_check", "rec_cas", "try_start", "enqueue"}]

Init ==
  /\ row = [u \in Uploads |-> "none"]
  /\ fresh = [u \in Uploads |-> FALSE]
  /\ job = [u \in Uploads |-> "none"]
  /\ attempts = [u \in Uploads |-> 0]
  /\ leaseLive = [u \in Uploads |-> FALSE]
  /\ holder = [u \in Uploads |-> NoH]
  /\ pdf = [u \in Uploads |-> "absent"]
  /\ stored = [u \in Uploads |-> TRUE]
  /\ supStage = [u \in Uploads |-> 0]
  /\ soffice = ~AllowSofficeInstall
  /\ hpc = [h \in Handlers |-> "idle"]
  /\ hup = [h \in Handlers |-> CHOOSE u \in Uploads : TRUE]
  /\ rpc = [r \in Resolvers |-> "idle"]
  /\ rup = [r \in Resolvers |-> CHOOSE u \in Uploads : TRUE]
  /\ rsnap = [r \in Resolvers |-> FALSE]
  /\ epc = "idle"
  /\ eup = CHOOSE u \in Uploads : TRUE
  /\ esnap = FALSE
  /\ crashes = 0
  /\ lied = FALSE
  /\ everFailed = [u \in Uploads |-> FALSE]

-----------------------------------------------------------------------------
(* Chat turn: UploadConversions.resolve for one too-big upload.            *)

ResBegin(r, u) ==
  /\ rpc[r] = "idle" /\ stored[u]
  /\ rpc' = [rpc EXCEPT ![r] = "read"]
  /\ rup' = [rup EXCEPT ![r] = u]
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rsnap, epc, eup, esnap, crashes, lied>>

\* row = repo.get(upload_id) and the branch it selects.
ResRead(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "read"
  /\ CASE row[u] = "ready" /\ pdf[u] # "absent" ->
            /\ rpc' = [rpc EXCEPT ![r] = "idle"] /\ UNCHANGED row
       [] row[u] = "ready" ->
            /\ rpc' = [rpc EXCEPT ![r] = "enter_ready"] /\ UNCHANGED row
       [] row[u] = "unavailable" /\ soffice ->
            /\ rpc' = [rpc EXCEPT ![r] = "enter_unavailable"] /\ UNCHANGED row
       [] row[u] = "pending" ->
            /\ rpc' = [rpc EXCEPT ![r] = "rec_check"] /\ UNCHANGED row
       [] row[u] = "none" /\ ~soffice ->
            /\ row' = [row EXCEPT ![u] = "unavailable"]
            /\ rpc' = [rpc EXCEPT ![r] = "idle"]
       [] row[u] = "none" ->
            /\ rpc' = [rpc EXCEPT ![r] = "try_start"] /\ UNCHANGED row
       [] OTHER ->
            /\ rpc' = [rpc EXCEPT ![r] = "idle"] /\ UNCHANGED row
  /\ UNCHANGED <<fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, rsnap, epc, eup, esnap, crashes, lied>>

\* repo.enter_pending(expected_status): one transaction under
\* pg_advisory_xact_lock(owner); False (DEFERRED) at the cap or when the row is
\* no longer in the expected status.
EnterPending(r, expected) ==
  LET u == rup[r] IN
  /\ IF Cardinality(Pending) < MaxPending /\ row[u] = expected
       THEN /\ row' = [row EXCEPT ![u] = "pending"]
            /\ fresh' = [fresh EXCEPT ![u] = TRUE]
            /\ rpc' = [rpc EXCEPT ![r] = "rec_check"]
       ELSE /\ UNCHANGED <<row, fresh>>
            /\ rpc' = [rpc EXCEPT ![r] = "idle"]
  /\ UNCHANGED <<job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, rsnap, epc, eup, esnap, crashes, lied>>

ResEnterReady(r) == rpc[r] = "enter_ready" /\ EnterPending(r, "ready")

ResEnterUnavailable(r) == rpc[r] = "enter_unavailable" /\ EnterPending(r, "unavailable")

\* reconcile_row: grace check, then _job_is_live (a separate SELECT).
ResRecCheck(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "rec_check"
  /\ IF fresh[u]
       THEN /\ rpc' = [rpc EXCEPT ![r] = "enqueue"] /\ UNCHANGED rsnap
       ELSE /\ rsnap' = [rsnap EXCEPT ![r] = Live(u)]
            /\ rpc' = [rpc EXCEPT ![r] = "rec_cas"]
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, epc, eup, esnap, crashes, lied>>

\* fail_if_pending; a lost CAS falls through to _enqueue and returns PENDING.
ResRecCas(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "rec_cas"
  /\ IF ~rsnap[r] /\ row[u] = "pending"
       THEN /\ CasFail(u) /\ rpc' = [rpc EXCEPT ![r] = "idle"]
       ELSE /\ UNCHANGED row /\ rpc' = [rpc EXCEPT ![r] = "enqueue"]
  /\ lied' = (lied \/ (~rsnap[r] /\ stored[u] /\ row[u] \in {"failed", "unavailable"}))
  /\ UNCHANGED <<fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, rsnap, epc, eup, esnap, crashes>>

\* try_start: one transaction under pg_advisory_xact_lock(owner); True for a
\* fresh insert or an existing pending row, False for any other existing row.
ResTryStart(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "try_start"
  /\ IF Cardinality(Pending) >= MaxPending \/ row[u] \notin {"none", "pending"}
       THEN /\ rpc' = [rpc EXCEPT ![r] = "idle"] /\ UNCHANGED <<row, fresh>>
       ELSE /\ row' = [row EXCEPT ![u] = IF @ = "none" THEN "pending" ELSE @]
            /\ fresh' = [fresh EXCEPT ![u] = IF row[u] = "none" THEN TRUE ELSE @]
            /\ rpc' = [rpc EXCEPT ![r] = "enqueue"]
  /\ UNCHANGED <<job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, rsnap, epc, eup, esnap, crashes, lied>>

\* _enqueue (exceptions swallowed) and `return PENDING`: the turn tells the
\* agent the file "is being converted".
ResEnqueue(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "enqueue"
  /\ \/ /\ IF Live(u)
             THEN UNCHANGED <<job, attempts, holder>>
             ELSE /\ job' = [job EXCEPT ![u] = "queued"]
                  /\ attempts' = [attempts EXCEPT ![u] = 0]
                  /\ holder' = [holder EXCEPT ![u] = NoH]
     \/ /\ AllowEnqueueFailure
        /\ UNCHANGED <<job, attempts, holder>>
  /\ rpc' = [rpc EXCEPT ![r] = "idle"]
  /\ UNCHANGED <<row, fresh, leaseLive, pdf, stored, supStage, soffice,
                 hpc, hup, rup, rsnap, epc, eup, esnap, crashes, lied>>

-----------------------------------------------------------------------------
(* Lazy reaper: conversion_statuses -> reconcile_pending -> reconcile_row.  *)

ReapCheck(u) ==
  /\ epc = "idle" /\ row[u] = "pending" /\ ~fresh[u]
  /\ epc' = "cas" /\ eup' = u /\ esnap' = Live(u)
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, crashes, lied>>

ReapCas ==
  /\ epc = "cas"
  /\ IF ~esnap THEN CasFail(eup) ELSE UNCHANGED row
  /\ epc' = "idle"
  /\ UNCHANGED <<fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, eup, esnap, crashes, lied>>

\* The 2 min grace never elapses inside one turn's back-to-back calls
\* (try_start/enter_pending -> _enqueue): those are milliseconds apart.
Tick(u) ==
  /\ fresh[u]
  /\ ~\E r \in Resolvers : rup[r] = u /\ rpc[r] \in {"rec_check", "enqueue"}
  /\ fresh' = [fresh EXCEPT ![u] = FALSE]
  /\ UNCHANGED <<row, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

-----------------------------------------------------------------------------
(* Job queue and the worker lane slots.                                     *)

Claim(h, u) ==
  /\ hpc[h] = "idle"
  /\ \/ job[u] = "queued"
     \/ job[u] = "running" /\ ~leaseLive[u] /\ attempts[u] < MaxAttempts
  /\ job' = [job EXCEPT ![u] = "running"]
  /\ attempts' = [attempts EXCEPT ![u] = @ + 1]
  /\ leaseLive' = [leaseLive EXCEPT ![u] = TRUE]
  /\ holder' = [holder EXCEPT ![u] = h]
  /\ hpc' = [hpc EXCEPT ![h] = "check"]
  /\ hup' = [hup EXCEPT ![h] = u]
  /\ UNCHANGED <<row, fresh, pdf, stored, supStage, soffice,
                 rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

HolderGone(u) == ~\E h \in Handlers : hpc[h] # "idle" /\ hup[h] = u /\ holder[u] = h

\* Lease expiry while the holder still runs = heartbeat lost (unfair);
\* expiry after the holder crashed is what crash recovery relies on (fair).
Expire(u) ==
  /\ job[u] = "running" /\ leaseLive[u]
  /\ AllowLeaseLoss \/ HolderGone(u)
  /\ leaseLive' = [leaseLive EXCEPT ![u] = FALSE]
  /\ UNCHANGED <<row, fresh, job, attempts, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

ReapExhausted(u) ==
  /\ job[u] = "running" /\ ~leaseLive[u] /\ attempts[u] >= MaxAttempts
  /\ job' = [job EXCEPT ![u] = "failed"]
  /\ UNCHANGED <<row, fresh, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

\* Process death mid-handler: files stay as they are (no finally runs).
Crash(h) ==
  /\ hpc[h] # "idle" /\ crashes < MaxCrashes
  /\ hpc' = [hpc EXCEPT ![h] = "idle"]
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hup, rpc, rup, rsnap, epc, eup, esnap, lied>>

Go(h, next) == hpc' = [hpc EXCEPT ![h] = next]
HUnchanged == UNCHANGED <<fresh, job, attempts, leaseLive, holder, stored, supStage, soffice,
                          hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

\* row = repo.get; source = contained_upload_path; refusal checks.
HCheck(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "check"
  /\ CASE row[u] # "pending" -> Go(h, "done") /\ UNCHANGED row
       [] ~stored[u]         -> Go(h, "done") /\ CasFail(u)
       [] OTHER              -> Go(h, "convert") /\ UNCHANGED row
  /\ UNCHANGED <<pdf>> /\ HUnchanged

\* convert_office_to_pdf: success, or a ConversionError (timeout, crash of
\* soffice, output_too_large) finished as failed.
HConvert(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "convert"
  /\ \/ Go(h, "recheck") /\ UNCHANGED row
     \/ Go(h, "done") /\ CasFail(u)
  /\ UNCHANGED <<pdf>> /\ HUnchanged

\* latest = repo.get; current = contained_upload_path.
HRecheck(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "recheck"
  /\ CASE row[u] # "pending" -> Go(h, "done") /\ UNCHANGED row
       [] ~stored[u]         -> Go(h, "done") /\ CasFail(u)
       [] OTHER              -> Go(h, "open") /\ UNCHANGED row
  /\ UNCHANGED <<pdf>> /\ HUnchanged

\* _install_derived: open dir (fails if rmtree'd), O_EXCL-create this
\* attempt's own .part, copy, then os.replace(.part -> name) of that same file.
HInstallOpen(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "open"
  /\ IF stored[u]
       THEN Go(h, "replace") /\ UNCHANGED row
       ELSE Go(h, "done") /\ CasFail(u)
  /\ UNCHANGED <<pdf>> /\ HUnchanged

HInstallReplace(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "replace"
  /\ IF stored[u]
       THEN /\ pdf' = [pdf EXCEPT ![u] = "complete"]
            /\ Go(h, "finish") /\ UNCHANGED row
       ELSE /\ UNCHANGED pdf /\ Go(h, "done") /\ CasFail(u)
  /\ HUnchanged

HFinish(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "finish"
  /\ row' = [row EXCEPT ![u] = IF @ = "pending" THEN "ready" ELSE @]
  /\ Go(h, "done")
  /\ UNCHANGED <<pdf>> /\ HUnchanged

HDone(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "done"
  /\ job' = [job EXCEPT ![u] = IF holder[u] = h /\ @ = "running" THEN "done" ELSE @]
  /\ hpc' = [hpc EXCEPT ![h] = "idle"]
  /\ UNCHANGED <<row, fresh, attempts, leaseLive, holder, pdf, stored, supStage, soffice,
                 hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

-----------------------------------------------------------------------------
(* Supersede (re-upload under the same name) and the environment.           *)

SupStorage(u) ==
  /\ supStage[u] = 0
  /\ stored' = [stored EXCEPT ![u] = FALSE]
  /\ pdf' = [pdf EXCEPT ![u] = "absent"]
  /\ supStage' = [supStage EXCEPT ![u] = 1]
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, soffice,
                 hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

SupRow(u) ==
  /\ supStage[u] = 1
  /\ row' = [row EXCEPT ![u] = "none"]
  /\ supStage' = [supStage EXCEPT ![u] = 2]
  /\ UNCHANGED <<fresh, job, attempts, leaseLive, holder, pdf, stored, soffice,
                 hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

InstallSoffice ==
  /\ AllowSofficeInstall /\ ~soffice
  /\ soffice' = TRUE
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

-----------------------------------------------------------------------------

Core ==
  \/ \E r \in Resolvers, u \in Uploads : ResBegin(r, u)
  \/ \E r \in Resolvers :
       ResRead(r) \/ ResEnterReady(r) \/ ResEnterUnavailable(r) \/ ResRecCheck(r) \/ ResRecCas(r) \/ ResTryStart(r) \/ ResEnqueue(r)
  \/ \E u \in Uploads : ReapCheck(u) \/ Tick(u) \/ Expire(u) \/ ReapExhausted(u) \/ SupStorage(u) \/ SupRow(u)
  \/ ReapCas
  \/ \E h \in Handlers, u \in Uploads : Claim(h, u)
  \/ \E h \in Handlers :
       Crash(h) \/ HCheck(h) \/ HConvert(h) \/ HRecheck(h) \/ HInstallOpen(h)
       \/ HInstallReplace(h) \/ HFinish(h) \/ HDone(h)
  \/ InstallSoffice

UpdEF == everFailed' = [u \in Uploads |-> everFailed[u] \/ row'[u] = "failed"]

Next == Core /\ UpdEF

Fairness ==
  /\ \A r \in Resolvers :
       WF_vars((ResRead(r) \/ ResEnterReady(r) \/ ResEnterUnavailable(r) \/ ResRecCheck(r) \/ ResRecCas(r) \/ ResTryStart(r) \/ ResEnqueue(r)) /\ UpdEF)
  /\ \A u \in Uploads : SF_vars((Tick(u)) /\ UpdEF) /\ WF_vars((ReapCheck(u)) /\ UpdEF) /\ WF_vars((ReapExhausted(u)) /\ UpdEF)
  /\ \A u \in Uploads : WF_vars((Expire(u) /\ HolderGone(u)) /\ UpdEF)
  /\ WF_vars((ReapCas) /\ UpdEF)
  /\ \A h \in Handlers, u \in Uploads : WF_vars((Claim(h, u)) /\ UpdEF)
  /\ \A h \in Handlers :
       WF_vars((HCheck(h) \/ HConvert(h) \/ HRecheck(h) \/ HInstallOpen(h)
               \/ HInstallReplace(h) \/ HFinish(h) \/ HDone(h)) /\ UpdEF)

Spec == Init /\ [][Next]_vars /\ Fairness

-----------------------------------------------------------------------------
(* Properties.                                                              *)

\* The per-user cap ("counts every pending row and reserves a slot atomically").
\* (A superseded upload's row, briefly re-pended by an in-flight turn, is
\* not counted: the worker finishes it as source_missing at once.)
CapRespected == Cardinality({u \in Pending : stored[u]}) <= MaxPending

\* A failed (incl. job_lost) row of a live upload is never brought back. (A
\* superseded upload's row may be re-created by a turn already in flight;
\* the worker then finishes it as source_missing -- a stray row, no harm.)
NoRevival == \A u \in Uploads : everFailed[u] /\ stored[u] => row[u] \in {"failed", "none"}

\* A ready row's PDF is never served half-written.
ReadyMeansCompletePdf == \A u \in Uploads : row[u] = "ready" /\ stored[u] => pdf[u] = "complete"

\* A turn never tells the agent "being converted" after it has itself seen
\* the row terminal (lost job_lost CAS, or try_start's ON CONFLICT on a
\* finished row) -- a row that finishes after the turn read it is fine.
HonestPendingNote == ~lied

\* A pending row is eventually finished (or its upload superseded).
PendingTerminates == \A u \in Uploads : row[u] = "pending" ~> row[u] # "pending"
=============================================================================
