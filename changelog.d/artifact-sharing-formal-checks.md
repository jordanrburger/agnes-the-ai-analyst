### Fixed
- **Giving "everyone" a Commenter or Editor role on an artifact is now a clear
  refusal instead of a server error.** `everyone` is a sharing scope, not a
  group, so it can only be a Reader; `PUT /api/sharing/artifact/{id}` with
  `levels: {"everyone": "commenter"}` (or `editor`) answers
  `422 invalid_level` and writes nothing.
- **Adding a group to a live-data artifact now checks every group it stays
  shared with.** A group an Admin shared (or a previous owner's) that the
  owner cannot share into is kept by the save, but it was left out of the
  service account's audience check, so an owner could add a group to an
  artifact whose existing sharing the account no longer covered. Such a save
  is now refused with `409 audience_exceeded`, as documented; removing groups
  or people is still never refused.
- **A former owner or Editor can no longer change who an artifact reaches in
  the moment after losing access.** Changing an artifact's visibility, its
  instance-wide audience or its live-data settings checked the caller's role
  when the request arrived and not again once it had waited its turn behind
  a concurrent ownership transfer or sharing change. A request that was
  already in flight when an admin transferred the artifact, or when the
  owner removed someone's Editor role, could still commit. These writes now
  re-check the caller's role against the artifact as it is at the moment of
  the write, as sharing already did; the late request is refused. Admins are
  unaffected.

### Internal
- A model-based test of artifact access control
  (`tests/db_pg/test_artifacts_access_model.py`): a reference model of the
  documented sharing, ownership, trash and live-data audience rules runs side
  by side with the real API over seeded random walks, compares every
  person's effective level, list membership and reader-host level after each
  step, and shrinks a divergence to a minimal sequence of operations.
- A TLA+ model of artifact sharing concurrency
  (`formal/artifact_sharing/`): the sharing PUT (two owners and an admin), the
  admin ownership transfer, the reach-changing settings writes, a reader's
  data token, the post-commit grant notification and an admin narrowing a
  backing account's audience, checked for unauthorised writes, token
  freshness, the live-data audience rule and lost updates, with dedicated
  configs pinning the pre-fix re-authorisation bug and the accepted
  concurrency limits.
