### Added
- **Edit a waiting proposal's statement and check it again.** On a memory
  proposal in Review, a reviewer who can decide it can rewrite the statement
  from the proposal page ("Edit statement", and the next-step note's "Edit the
  statement"). The checks drafted for the old text are retired and run again
  on the new one. Also `PUT /api/memory/proposals/{proposal_id}/statement`
  and `agnes admin memory proposals edit`. Refused while the checks run, once
  the proposal is decided, and when someone else edited it first.
  Checks from before an edit stop counting, so an approval cannot rely on the
  old verdict.
