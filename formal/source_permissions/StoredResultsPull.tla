--------------------------- MODULE StoredResultsPull ---------------------------
(***************************************************************************)
(* A materialized (service) BigQuery table M whose SQL reads base table b, *)
(* the read-time stored-result gate, the manifest and `agnes pull` on one  *)
(* analyst laptop.                                                         *)
(*                                                                         *)
(* Action -> code                                                          *)
(*   MatStart    app/api/sync.py _run_materialized_pass (no record is      *)
(*               cleared any more), then extractor.py materialize_query:   *)
(*               assert_service_statement refuses when b reads as          *)
(*               passthrough; a refused or failed run keeps the record    *)
(*   MatPublish  extractor.py: lineage.before_publish writes old U new     *)
(*               (stored_results.MaterializedLineage; a failed write       *)
(*               aborts), then atomic_publish_finalize, both under the     *)
(*               table's materialize lock. With no earlier record the      *)
(*               union is no record (_record_union(None, new) is None):    *)
(*               the old parquet's lineage is unknown, so it stays         *)
(*               withheld until MatRecord                                  *)
(*   MatRecord   lineage.after_publish narrows the record to new (a failed *)
(*               write keeps old U new: over-withholds)                    *)
(*   MatFail     BigQuery error, timeout, in-flight skip                   *)
(*   Served      stored_results.materialized_verdict: gate inactive ->     *)
(*               serve; else serve iff the record names no passthrough     *)
(*               base                                                      *)
(*   Pull        server: sync.py _bigquery_passthrough_marks and           *)
(*               _bigquery_stored_marks mark source_passthrough only for   *)
(*               a table whose copy holds passthrough data, a withheld one *)
(*               stored_withheld; an unreadable mode                       *)
(*               (EnforcementUnresolvable) or a failed table section       *)
(*               answers 503 and the client                                *)
(*               reconciles nothing. client: cli/lib/pull.py               *)
(*               _remove_passthrough_local_copies deletes marked copies,   *)
(*               moves unattributed snapshots aside on the first pull that *)
(*               sees a passthrough table (_quarantine_snapshots), and     *)
(*               latches bigquery_passthrough_seen                         *)
(*   CreateX     the analyst makes a --from-query snapshot of another      *)
(*               source (Snowflake, Databricks, Keboola): never BigQuery   *)
(*                                                                         *)
(* Fixed (the code now): ClearBeforeRun, FailClosedManifest,               *)
(* DeleteOnWithheld = FALSE; RecordBeforePublish, SeenLatch = TRUE.        *)
(* Before the fix: the opposite of each (the EXPECT configurations).       *)
(* UserSeesPassthrough is the analyst's view, not a code switch.           *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS ClearBeforeRun, RecordBeforePublish, FailClosedManifest,
          SeenLatch, DeleteOnWithheld, UserSeesPassthrough

VARIABLES ptBase, otherPt, built, record, everRecorded, matPc,
          localM, localX, seen, purgedOnce,
          spuriousDelete, purgeWithoutPt, repeatPurge

vars == <<ptBase, otherPt, built, record, everRecorded, matPc, localM, localX, seen, purgedOnce,
          spuriousDelete, purgeWithoutPt, repeatPurge>>

GateActive == ptBase \/ otherPt
Served == built /\ (~GateActive \/ (record = "b" /\ ~ptBase))

Init ==
  /\ ptBase = FALSE /\ otherPt = FALSE
  /\ built = FALSE /\ record = "none" /\ everRecorded = FALSE /\ matPc = "idle"
  /\ localM = FALSE /\ localX = TRUE /\ seen = FALSE /\ purgedOnce = FALSE
  /\ spuriousDelete = FALSE /\ purgeWithoutPt = FALSE /\ repeatPurge = FALSE

Flags == <<spuriousDelete, purgeWithoutPt, repeatPurge>>
Laptop == <<localM, localX, seen, purgedOnce>>

ToggleBase ==
  /\ ptBase' = ~ptBase
  /\ UNCHANGED <<otherPt, built, record, everRecorded, matPc>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

ToggleOther ==
  /\ otherPt' = ~otherPt
  /\ UNCHANGED <<ptBase, built, record, everRecorded, matPc>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

MatStart ==
  /\ matPc = "idle"
  /\ record' = IF ClearBeforeRun THEN "none" ELSE record
  /\ matPc' = IF GateActive /\ ptBase THEN "idle" ELSE "running"
  /\ UNCHANGED <<ptBase, otherPt, built, everRecorded>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

MatPublish ==
  /\ matPc = "running"
  /\ built' = TRUE
  /\ record' = IF RecordBeforePublish /\ record # "none" THEN "b" ELSE record
  /\ matPc' = "published"
  /\ UNCHANGED <<ptBase, otherPt, everRecorded>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

MatRecord ==
  /\ matPc = "published"
  /\ record' = "b"
  /\ everRecorded' = TRUE
  /\ matPc' = "idle"
  /\ UNCHANGED <<ptBase, otherPt, built>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

MatFail ==
  /\ matPc \in {"running", "published"}
  /\ matPc' = "idle"
  /\ UNCHANGED <<ptBase, otherPt, built, record, everRecorded>> /\ UNCHANGED Laptop /\ UNCHANGED Flags

Download ==
  /\ Served /\ ~localM
  /\ localM' = TRUE
  /\ UNCHANGED <<ptBase, otherPt, built, record, everRecorded, matPc, localX, seen, purgedOnce>> /\ UNCHANGED Flags

CreateX ==
  /\ ~localX
  /\ localX' = TRUE
  /\ UNCHANGED <<ptBase, otherPt, built, record, everRecorded, matPc, localM, seen, purgedOnce>> /\ UNCHANGED Flags

Pull ==
  \E err \in BOOLEAN :
    /\ err => FailClosedManifest
    /\ LET ptVisible == UserSeesPassthrough /\ GateActive
           mMarked   == err \/ ptBase \/ (DeleteOnWithheld /\ built /\ ~Served)
           keys      == err \/ ptVisible \/ mMarked
           first     == keys /\ ~seen
           legitPurge == ptVisible \/ ptBase
       IN /\ localM' = (localM /\ ~mMarked)
          /\ localX' = (localX /\ ~first)
          /\ seen' = IF SeenLatch THEN (seen \/ keys) ELSE keys
          /\ purgedOnce' = (purgedOnce \/ (first /\ localX))
          /\ spuriousDelete' = (spuriousDelete \/ (localM /\ mMarked /\ ~ptBase))
          /\ purgeWithoutPt' = (purgeWithoutPt \/ (first /\ localX /\ ~legitPurge))
          /\ repeatPurge' = (repeatPurge \/ (first /\ localX /\ purgedOnce))
    /\ UNCHANGED <<ptBase, otherPt, built, record, everRecorded, matPc>>

Next ==
  \/ ToggleBase \/ ToggleOther
  \/ MatStart \/ MatPublish \/ MatRecord \/ MatFail
  \/ Download \/ CreateX \/ Pull

Spec == Init /\ [][Next]_vars

\* Confidentiality: M is never served while its base reads as passthrough.
StoredSafe == Served => ~ptBase
\* Availability: once M has had a lineage record, a built M over a
\* service-only base is always served. Before the first record (the first
\* run after deploy, or one whose narrowing write failed) it is withheld.
HealthyServed == (built /\ ~ptBase /\ everRecorded) => Served
\* The unconditional form, which the code does not give (first-run window).
HealthyServedAlways == (built /\ ~ptBase) => Served
\* A pull never deletes the local copy of a table holding no passthrough data.
NoSpuriousLocalDelete == ~spuriousDelete
\* Unattributed snapshots are purged only when the user really sees passthrough.
NoPurgeWithoutPassthrough == ~purgeWithoutPt
\* The one-off purge of unattributed snapshots happens at most once.
NoRepeatPurge == ~repeatPurge
===============================================================================
