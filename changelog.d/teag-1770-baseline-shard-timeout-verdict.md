### Internal
- The release regression no longer ends with no verdict when only a qa-baseline shard did not finish and every
  candidate shard did: S4 re-runs the candidate's failures of that shard on qa-baseline, the run is coloured from
  those re-runs, names the unfinished shard and gives at most AMBER; a missing S4 result is still no verdict
  (TEAG-1770).
