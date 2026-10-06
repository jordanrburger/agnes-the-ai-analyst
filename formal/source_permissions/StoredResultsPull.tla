--------------------------- MODULE StoredResultsPull ---------------------------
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

StoredSafe == Served => ~ptBase
HealthyServed == (built /\ ~ptBase /\ everRecorded) => Served
HealthyServedAlways == (built /\ ~ptBase) => Served
NoSpuriousLocalDelete == ~spuriousDelete
NoPurgeWithoutPassthrough == ~purgeWithoutPt
NoRepeatPurge == ~repeatPurge
===============================================================================
