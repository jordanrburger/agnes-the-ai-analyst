--------------------------- MODULE StoredResultsPull ---------------------------
EXTENDS Naturals

CONSTANTS ClearBeforeRun, RecordBeforePublish, FailClosedManifest,
          Rearm, SweepFreshOnly, DeleteOnWithheld, UserSeesPassthrough

VARIABLES ptBase, otherPt, built, record, everRecorded, matPc,
          localM, localX, xFresh, quarantinedX, localB, seen, lastKeys,
          spuriousDelete, purgeWithoutPt, repeatPurge, bKept, bKeptAlways

vars == <<ptBase, otherPt, built, record, everRecorded, matPc,
          localM, localX, xFresh, quarantinedX, localB, seen, lastKeys,
          spuriousDelete, purgeWithoutPt, repeatPurge, bKept, bKeptAlways>>

GateActive == ptBase \/ otherPt
Served == built /\ (~GateActive \/ (record = "b" /\ ~ptBase))

Init ==
  /\ ptBase = FALSE /\ otherPt = FALSE
  /\ built = FALSE /\ record = "none" /\ everRecorded = FALSE /\ matPc = "idle"
  /\ localM = FALSE /\ localX = TRUE /\ xFresh = TRUE /\ quarantinedX = FALSE
  /\ localB = FALSE /\ seen = FALSE /\ lastKeys = FALSE
  /\ spuriousDelete = FALSE /\ purgeWithoutPt = FALSE /\ repeatPurge = FALSE
  /\ bKept = FALSE /\ bKeptAlways = FALSE

Flags == <<spuriousDelete, purgeWithoutPt, repeatPurge, bKept, bKeptAlways>>
Laptop == <<localM, localX, xFresh, quarantinedX, localB, seen, lastKeys>>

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

Server == <<ptBase, otherPt, built, record, everRecorded, matPc>>

Download ==
  /\ Served /\ ~localM
  /\ localM' = TRUE
  /\ UNCHANGED Server
  /\ UNCHANGED <<localX, xFresh, quarantinedX, localB, seen, lastKeys>> /\ UNCHANGED Flags

CreateX ==
  /\ ~localX
  /\ localX' = TRUE /\ xFresh' = TRUE
  /\ UNCHANGED Server
  /\ UNCHANGED <<localM, quarantinedX, localB, seen, lastKeys>> /\ UNCHANGED Flags

RestoreX ==
  /\ ~localX /\ quarantinedX
  /\ localX' = TRUE /\ xFresh' = FALSE /\ quarantinedX' = FALSE
  /\ UNCHANGED Server
  /\ UNCHANGED <<localM, localB, seen, lastKeys>> /\ UNCHANGED Flags

CreateB ==
  /\ ~localB /\ ~(UserSeesPassthrough /\ GateActive)
  /\ localB' = TRUE
  /\ UNCHANGED Server
  /\ UNCHANGED <<localM, localX, xFresh, quarantinedX, seen, lastKeys>> /\ UNCHANGED Flags

Pull ==
  \E err \in BOOLEAN :
    /\ err => FailClosedManifest
    /\ LET ptVisible  == UserSeesPassthrough /\ GateActive
           mMarked    == err \/ ptBase \/ (DeleteOnWithheld /\ built /\ ~Served)
           keys       == err \/ ptVisible \/ mMarked
           sweep      == keys /\ ~seen
           moveX      == sweep /\ localX /\ (xFresh \/ ~SweepFreshOnly)
           legitPurge == ptVisible \/ ptBase
       IN /\ localM' = (localM /\ ~mMarked)
          /\ localX' = (localX /\ ~moveX)
          /\ quarantinedX' = (quarantinedX \/ moveX)
          /\ xFresh' = (xFresh /\ ~sweep)
          /\ localB' = (localB /\ ~sweep)
          /\ seen' = IF Rearm THEN keys ELSE (seen \/ keys)
          /\ lastKeys' = keys
          /\ spuriousDelete' = (spuriousDelete \/ (localM /\ mMarked /\ ~ptBase))
          /\ purgeWithoutPt' = (purgeWithoutPt \/ (moveX /\ ~legitPurge))
          /\ repeatPurge' = (repeatPurge \/ (moveX /\ ~xFresh))
          /\ bKept' = (bKept \/ (keys /\ ~lastKeys /\ localB /\ ~sweep))
          /\ bKeptAlways' = (bKeptAlways \/ (keys /\ localB /\ ~sweep))
    /\ UNCHANGED Server

Next ==
  \/ ToggleBase \/ ToggleOther
  \/ MatStart \/ MatPublish \/ MatRecord \/ MatFail
  \/ Download \/ CreateX \/ RestoreX \/ CreateB \/ Pull

Spec == Init /\ [][Next]_vars

StoredSafe == Served => ~ptBase
HealthyServed == (built /\ ~ptBase /\ everRecorded) => Served
HealthyServedAlways == (built /\ ~ptBase) => Served
NoSpuriousLocalDelete == ~spuriousDelete
NoPurgeWithoutPassthrough == ~purgeWithoutPt
NoRepeatPurge == ~repeatPurge
NoServiceSnapshotKept == ~bKept
NoServiceSnapshotKeptAlways == ~bKeptAlways
===============================================================================
