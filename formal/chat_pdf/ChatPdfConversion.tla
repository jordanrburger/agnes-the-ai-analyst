------------------------- MODULE ChatPdfConversion -------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS Uploads, Handlers, Resolvers, MaxPending, MaxAttempts, MaxCrashes,
          AllowSofficeInstall, AllowEnqueueFailure, AllowLeaseLoss

NoH == "noH"

VARIABLES
  row,
  fresh,
  job,
  attempts,
  leaseLive,
  holder,
  pdf,
  stored,
  supStage,
  soffice,
  hpc, hup,
  rpc, rup, rsnap,
  epc, eup, esnap,
  crashes,
  lied,
  everFailed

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

ResBegin(r, u) ==
  /\ rpc[r] = "idle" /\ stored[u]
  /\ rpc' = [rpc EXCEPT ![r] = "read"]
  /\ rup' = [rup EXCEPT ![r] = u]
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rsnap, epc, eup, esnap, crashes, lied>>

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

ResRecCheck(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "rec_check"
  /\ IF fresh[u]
       THEN /\ rpc' = [rpc EXCEPT ![r] = "enqueue"] /\ UNCHANGED rsnap
       ELSE /\ rsnap' = [rsnap EXCEPT ![r] = Live(u)]
            /\ rpc' = [rpc EXCEPT ![r] = "rec_cas"]
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, epc, eup, esnap, crashes, lied>>

ResRecCas(r) ==
  LET u == rup[r] IN
  /\ rpc[r] = "rec_cas"
  /\ IF ~rsnap[r] /\ row[u] = "pending"
       THEN /\ CasFail(u) /\ rpc' = [rpc EXCEPT ![r] = "idle"]
       ELSE /\ UNCHANGED row /\ rpc' = [rpc EXCEPT ![r] = "enqueue"]
  /\ lied' = (lied \/ (~rsnap[r] /\ stored[u] /\ row[u] \in {"failed", "unavailable"}))
  /\ UNCHANGED <<fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rup, rsnap, epc, eup, esnap, crashes>>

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

Tick(u) ==
  /\ fresh[u]
  /\ ~\E r \in Resolvers : rup[r] = u /\ rpc[r] \in {"rec_check", "enqueue"}
  /\ fresh' = [fresh EXCEPT ![u] = FALSE]
  /\ UNCHANGED <<row, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hpc, hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

-----------------------------------------------------------------------------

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

Crash(h) ==
  /\ hpc[h] # "idle" /\ crashes < MaxCrashes
  /\ hpc' = [hpc EXCEPT ![h] = "idle"]
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<row, fresh, job, attempts, leaseLive, holder, pdf, stored, supStage,
                 soffice, hup, rpc, rup, rsnap, epc, eup, esnap, lied>>

Go(h, next) == hpc' = [hpc EXCEPT ![h] = next]
HUnchanged == UNCHANGED <<fresh, job, attempts, leaseLive, holder, stored, supStage, soffice,
                          hup, rpc, rup, rsnap, epc, eup, esnap, crashes, lied>>

HCheck(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "check"
  /\ CASE row[u] # "pending" -> Go(h, "done") /\ UNCHANGED row
       [] ~stored[u]         -> Go(h, "done") /\ CasFail(u)
       [] OTHER              -> Go(h, "convert") /\ UNCHANGED row
  /\ UNCHANGED <<pdf>> /\ HUnchanged

HConvert(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "convert"
  /\ \/ Go(h, "recheck") /\ UNCHANGED row
     \/ Go(h, "done") /\ CasFail(u)
  /\ UNCHANGED <<pdf>> /\ HUnchanged

HRecheck(h) ==
  LET u == hup[h] IN
  /\ hpc[h] = "recheck"
  /\ CASE row[u] # "pending" -> Go(h, "done") /\ UNCHANGED row
       [] ~stored[u]         -> Go(h, "done") /\ CasFail(u)
       [] OTHER              -> Go(h, "open") /\ UNCHANGED row
  /\ UNCHANGED <<pdf>> /\ HUnchanged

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

CapRespected == Cardinality({u \in Pending : stored[u]}) <= MaxPending

NoRevival == \A u \in Uploads : everFailed[u] /\ stored[u] => row[u] \in {"failed", "none"}

ReadyMeansCompletePdf == \A u \in Uploads : row[u] = "ready" /\ stored[u] => pdf[u] = "complete"

HonestPendingNote == ~lied

PendingTerminates == \A u \in Uploads : row[u] = "pending" ~> row[u] # "pending"
=============================================================================
